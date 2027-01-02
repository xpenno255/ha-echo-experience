"""The language model, for what the rules do not decide.

A tool call is made by the turn's owner, never by Home Assistant: everything added to the chat log is added whole and
marked external. Text is only streamed there for the answer call, and only when the device that listened is the one to
speak, because Home Assistant starts speaking on it by itself once 60 characters have come in.
"""

import asyncio
from dataclasses import dataclass, field, replace
import json
import logging
import re

try:
    from probatio import to_openapi as convert
except ImportError:
    from voluptuous_openapi import convert

from homeassistant.components import conversation
from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er, llm, template
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .. import offline, recipes
from ..core import said_seconds
from . import answers, guide, twofold

_LOGGER = logging.getLogger(__name__)
FORK = "extended_openai_conversation"
TURN_LIMIT = 10
FIRST_LIMIT = 6
# The model reads what was said before again with every request, so only this many requests are sent, the new one included.
REMEMBERED = 8
# Home Assistant starts speaking a streamed answer after this many characters, and then says only what is streamed.
SPOKEN_FROM = 60
LONGEST = 2000
# At most this many requests at once: more overflow the server's prefix cache and every one becomes slow.
TOGETHER = 2
STUCK = "Sorry, I got stuck on that. Could you say it another way?"
UNREACHABLE = "Sorry, I can't reach the language model just now."
FAILED = "Something went wrong."
FAILED_OPENINGS = ("The action failed.", "That action failed.")
# With no tool allowed, a model that wants one more can return an empty message. It is then asked once more, with
# this. It is not said every time: it makes the model read out a poor search result when it knows the answer.
NUDGE = ("Do not call any more tools. Answer now, in one or two short sentences, from the results "
         "above; if they do not settle it, say what they show.")
# "I've updated your alarm to skip this Tuesday." with no tool called (26 December 2026): nothing had been done.
CLAIM = re.compile(
    r"\bI(?:['\u2019]ve| have|['\u2019]ll| will)(?: now| just| also)? (?:set|updated?|changed?|moved?|skip(?:ped)?|cancel(?:l?ed)?|add(?:ed)?|"
    r"turn(?:ed)?|switch(?:ed)?|start(?:ed)?|stop(?:ped)?|paused?|resumed?|boost(?:ed)?|put|adjust(?:ed)?|removed?|deleted?|scheduled?|"
    r"open(?:ed)?|play(?:ed)?|dim(?:med)?|increased?|decreased?|raised?|lower(?:ed)?|call|noted?|made a note|remember(?:ed)?|closed?|scaled?|doubled?|halved?)\b|"
    r"\bI (?:won['\u2019]t|will not) (?:set|ring)\b|"
    r"\bI(?: just| now| also)? (?:set|updated|changed|moved|skipped|cancell?ed|added|turned|switched|started|stopped|paused|resumed|boosted|adjusted|removed|snoozed|opened|dimmed|closed|scaled|doubled|halved) (?!.*\b(?:earlier|ago|yesterday|last)\b)|"
    r"\bI(?:['\u2019]ve| have) snoozed\b|^\W*(?:all )?done\b\W*$|"
    r"\byour (?:\w+ ){0,2}(?:alarm|timer|reminder)s? (?:is|are|has been|have been) (?:now )?(?:set|moved|changed|cancell?ed|snoozed|updated|skipped)\b|"
    r"\b(?:the|your) (?:[\w']+ ){0,3}(?:alarm|timer|lights?|heating|tv|television|music|volume|boost) (?:has|have) been (?:now )?(?:turned|switched|set|moved|changed|cancell?ed|updated|skipped|snoozed|paused|stopped|started|resumed|adjusted|dimmed|boosted|muted)\b", re.I)
# Tools that only work something out on the way to doing it: "no alarm on Tuesday" needs the date first.
STEPS = {"calculate", "unit_convert", "calendar_day_info"}
NOTHING_DONE = ("Nothing has been done: you did not call a tool. If a tool can do what was asked, call it now. If none can, "
                "say in one short sentence that you cannot do it. Never say that something was done.")
# "Turn off the lights and add milk to the shopping list" ended after the lights, with "OK.".
MORE = ("That did one part of the request. Another part has not been done or answered. Do not repeat what is done. If a tool can do "
        "the other part, call it now; otherwise answer that part in one or two short sentences, or say that you cannot do it. "
        "Never say that something was done without a tool.")
NOT_DONE = "Sorry, I haven't done that. Could you say it another way?"
# Tools that only look. Everything else may change the house and is sent once, by the owner.
READS = {"echo_weather", "echo_convert", "echo_guide", "search_web", "calculate", "unit_convert", "calendar_day_info",
         "get_weather_forecast", "search_wikipedia"}

LOOKS = {("echo_timer", "status"), ("echo_recipe", "read"), ("echo_recipe", "amount"), ("echo_recipe", "ingredients"), ("echo_recipe", "times"), ("echo_recipe", "heat"), ("echo_recipe", "notes"), ("echo_recipe", "overview"), ("echo_recipe", "method")}


class Unreachable(Exception):
    pass


class Stuck(Exception):
    pass


@dataclass
class Settings:
    url: str
    key: str
    model: str
    prompt: str
    apis: list
    extra: dict
    max_tokens: int = 2048
    temperature: float = 0.0
    top_p: float = 1.0
    services: bool = True
    tools: list = field(default_factory=list)  # tools of our own, beside those of the APIs


def settings_from_fork(hass, title="Echo Home"):
    """The model, prompt and tools Echo Home uses, read where they are kept today, so both paths stay the same."""
    for entry in hass.config_entries.async_entries(FORK):
        for sub in entry.subentries.values():
            if sub.subentry_type == "conversation" and sub.title == title:
                data = sub.data
                try:
                    extra = json.loads(data.get("extra_body") or "{}")
                except ValueError:
                    extra = {}
                return Settings(
                    url=str(entry.data["base_url"]).rstrip("/"), key=entry.data.get("api_key") or "none",
                    model=data["chat_model"], prompt=data["prompt"], apis=list(data.get("llm_hass_api") or []),
                    extra=extra, max_tokens=data.get("max_tokens", 2048), temperature=data.get("temperature", 0),
                    top_p=data.get("top_p", 1), services="execute_services" in (data.get("functions") or ""),
                )
    return None


# ---- tools -------------------------------------------------------------------------------------

SERVICES_TOOL = {
    "name": "execute_services",
    "description": "Use this function to execute service of devices in Home Assistant.",
    "parameters": {"type": "object", "properties": {"list": {"type": "array", "items": {"type": "object", "properties": {
        "domain": {"type": "string", "description": "The domain of the service"},
        "service": {"type": "string", "description": "The service to be called"},
        "service_data": {"type": "object", "description": "The service data object to indicate what to control.",
                         "properties": {"entity_id": {"type": "string", "description": "The entity_id retrieved from available devices. It must start with domain, followed by dot character."}},
                         "required": ["entity_id"]},
    }, "required": ["domain", "service", "service_data"]}}}},
}


def _strict(schema):
    if not isinstance(schema, dict):
        return
    if schema.get("type") == "object":
        schema.setdefault("strict", True)
        schema.setdefault("additionalProperties", False)
        if "properties" not in schema:
            return
        schema.setdefault("required", [])
        for name, prop in schema["properties"].items():
            if not isinstance(prop, dict):
                continue
            _strict(prop)
            if name not in schema["required"]:
                kind = prop.setdefault("type", "string")
                prop["type"] = [*kind, "null"] if isinstance(kind, list) and "null" not in kind else kind if isinstance(kind, list) else [kind, "null"]
                # Left out of "required", the model drops the name of a timer it was given one for.
                if name == "name":
                    schema["required"].append(name)
    elif schema.get("type") == "array" and "items" in schema:
        _strict(schema["items"])


def tool_specs(tools, serializer=None):
    specs = []
    for tool in tools:
        schema = convert(tool.parameters, custom_serializer=serializer or llm.selector_serializer)
        if not isinstance(schema, dict):
            schema = {"type": "object", "properties": {}, "required": []}
        _strict(schema)
        specs.append({"name": tool.name, "description": tool.description or "", "parameters": schema})
    return specs


def find(specs, name):
    """The tool the model named: exactly, else the only one that differs just in - against _."""
    if any(s["name"] == name for s in specs):
        return name
    alike = [s["name"] for s in specs if s["name"].replace("-", "_") == name.replace("-", "_")]
    return alike[0] if len(alike) == 1 else None


def exposed(hass):
    registry = er.async_get(hass)
    rows = []
    for state in hass.states.async_all():
        if async_should_expose(hass, conversation.DOMAIN, state.entity_id):
            entry = registry.async_get(state.entity_id)
            rows.append({"entity_id": state.entity_id, "name": state.name, "state": state.state,
                         "aliases": [str(a) for a in entry.aliases] if entry and entry.aliases else []})
    return rows


async def run_services(hass, args, names, context):
    """The plain service tool: exposed entities only, stopping at the first that is refused."""
    calls = []
    for item in args.get("list") or []:  # all are checked before any is sent
        data = dict(item.get("service_data") or {})
        ids = data.get("entity_id")
        ids = [i.strip() for i in ids.split(",")] if isinstance(ids, str) else ids
        if not ids or any(i not in names or hass.states.get(i) is None for i in ids):
            return {"error": "Name one of the available devices."}
        if not hass.services.has_service(item.get("domain", ""), item.get("service", "")):
            return {"error": "That action does not exist."}
        calls.append((item["domain"], item["service"], {**data, "entity_id": ids}))
    missing = []
    for domain, service, data in calls:
        # Home Assistant skips a device that is offline and reports success.
        off = [i for i in data["entity_id"] if offline.is_offline(hass, i)]
        missing += off
        if len(off) == len(data["entity_id"]):
            continue
        try:
            await hass.services.async_call(domain, service, data, blocking=True, context=context)
        except HomeAssistantError as err:
            return {"error": str(err)}
    if missing:
        said = offline.sentence(hass, missing)
        return {"error": said, "say": said}
    return {"success": True} if calls else {"error": "Nothing was asked for."}


# ---- the server --------------------------------------------------------------------------------

@dataclass
class Message:
    text: str
    calls: list


class Client:
    def __init__(self, hass):
        self.hass = hass
        self.slots = asyncio.Semaphore(TOGETHER)

    async def ask(self, settings, messages, specs, *, tools, heard=None, first=None):
        """One request. heard is given the text as it arrives; without it the message is only returned whole."""
        body = {**settings.extra, "model": settings.model, "messages": messages, "stream": True,
                "max_tokens": settings.max_tokens, "temperature": settings.temperature, "top_p": settings.top_p}
        if specs:
            body["tools"] = [{"type": "function", "function": s} for s in specs]
            body["tool_choice"] = "auto" if tools else "none"
        text, calls, finish = [], {}, None
        async with self.slots:
            try:
                async with asyncio.timeout(FIRST_LIMIT) as limit:
                    async with async_get_clientsession(self.hass).post(
                        f"{settings.url}/chat/completions", json=body, headers={"Authorization": f"Bearer {settings.key}"}
                    ) as response:
                        if response.status != 200:
                            _LOGGER.error("The language model answered %s: %.300s", response.status, await response.text())
                            raise Unreachable
                        async for line in response.content:
                            if not line.startswith(b"data:"):
                                continue
                            line = line[5:].strip()
                            if line == b"[DONE]":
                                break
                            choices = json.loads(line).get("choices")
                            if not choices:
                                continue
                            limit.reschedule(None)  # it is talking: the turn's own limit applies from here
                            delta = choices[0].get("delta") or {}
                            if delta.get("content"):
                                if first:
                                    first()
                                text.append(delta["content"])
                                if heard:
                                    heard(delta["content"])
                            for part in delta.get("tool_calls") or ():
                                if first:
                                    first()
                                call = calls.setdefault(part.get("index", 0), {"id": "", "name": "", "arguments": ""})
                                call["id"] = part.get("id") or call["id"]
                                function = part.get("function") or {}
                                call["name"] += function.get("name") or ""
                                call["arguments"] += function.get("arguments") or ""
                            finish = choices[0].get("finish_reason") or finish
            except (OSError, TimeoutError, ValueError) as err:  # aiohttp's connection errors are OSErrors or below
                raise Unreachable from err
            except Exception as err:
                if type(err).__module__.startswith("aiohttp"):
                    raise Unreachable from err
                raise
        if finish == "length":
            raise Stuck("too long")
        parsed = []
        for key in sorted(calls):
            try:
                args = json.loads(calls[key]["arguments"] or "{}")
            except ValueError as err:
                raise Stuck("arguments") from err
            parsed.append((calls[key]["id"], calls[key]["name"], args if isinstance(args, dict) else {}))
        return Message("".join(text), parsed)


def reworded(text):
    for opening in FAILED_OPENINGS:
        if text.startswith(opening):
            return FAILED + text[len(opening):]
    return text


def recent(messages):
    """The instructions and the latest requests, each with all that came of it."""
    said = [i for i, m in enumerate(messages) if m["role"] == "user"]
    return messages if len(said) <= REMEMBERED else [messages[0], *messages[said[-REMEMBERED]:]]


def as_messages(contents):
    out = []
    for c in contents:
        if c.role in ("system", "user"):
            out.append({"role": c.role, "content": c.content})
        elif c.role == "assistant":
            row = {"role": "assistant"}
            if c.content:
                row["content"] = c.content
            if c.tool_calls:
                row["tool_calls"] = [{"id": t.id, "type": "function", "function": {"name": t.tool_name, "arguments": json.dumps(t.tool_args)}} for t in c.tool_calls]
            out.append(row)
        elif c.role == "tool_result":
            out.append({"role": "tool", "tool_call_id": c.tool_call_id, "content": json.dumps(c.result.data, default=str)})
    return out


def rambling(text):
    """The model going round in circles, or on and on: what comes next is not worth hearing."""
    tail = text[-40:]
    return len(text) > LONGEST or (len(tail) == 40 and text.count(tail) >= 3)


def bare(args):
    """The arguments that make a call another one: not what was left empty, or where it is when it was not said before."""
    return {k: v for k, v in args.items() if v not in (None, "") and k not in ("room", "tv", "speaker")}


def _outcome(turn):
    """What to say when the model says nothing. A command is only said to be done when all of it was accepted."""
    return answers.DONE if turn.done and not turn.failed else FAILED if turn.claims or turn.failed else STUCK


class Brain:
    def __init__(self, hass, owner, cookbook=None):
        self.hass, self.owner, self.client, self.cookbook = hass, owner, Client(hass), cookbook

    async def answer(self, agent_id, turn, request, log, settings, *, stream):
        """What to say. Everything done on the way is in the chat log and in the turn's claims."""
        try:
            async with asyncio.timeout(TURN_LIMIT):
                return await self._answer(agent_id, turn, request, log, settings, stream)
        except (Unreachable, TimeoutError, Stuck) as err:
            _LOGGER.warning("Turn %s: no usable answer (%s)", turn.number, err or type(err).__name__)
            sorry = UNREACHABLE if isinstance(err, Unreachable) else STUCK
        except Exception:
            _LOGGER.exception("Turn %s: the answer failed", turn.number)
            sorry = FAILED
        if len(turn.spoken) > SPOKEN_FROM:
            return turn.spoken.strip()  # it is being said already, and nothing can be put in its place
        return FAILED if turn.touched else sorry

    async def _answer(self, agent_id, turn, request, log, settings, stream):
        context = request.as_llm_context("echo_experience")
        api = await llm.async_get_api(self.hass, settings.apis, llm_context=context) if settings.apis else None
        log.llm_api = api
        rows = exposed(self.hass)
        specs = [SERVICES_TOOL] if settings.services else []
        specs += tool_specs(settings.tools)
        specs += tool_specs(api.tools, api.custom_serializer) if api else []
        own = {t.name: t for t in settings.tools}
        prompt = template.Template(settings.prompt, self.hass).async_render(
            {"ha_name": self.hass.config.location_name, "exposed_entities": rows, "current_device_id": turn.acts,
             "user_input": request, "skills": []}, parse_result=False)
        # At the very end, so that the model has the rest of the prompt ready whether or not someone is cooking.
        manual = guide.lookup(request.text, api.tools) if api else None
        note = self.cookbook.note(turn.profile) if self.cookbook and not manual else ""
        if not note and not recipes.RECIPE.search(request.text):
            specs = [s for s in specs if s["name"].split("__")[-1] != "echo_recipe"]
        if manual:
            prompt = (f"{str(prompt).rstrip()}\nAnswer this cooking question from the relevant HomeGuide excerpts. "
                      "Cite the guide and page. If the food or preparation is ambiguous, ask a short question. "
                      "If the excerpts do not answer it, say so. Never guess a time or temperature.")
        elif note:
            prompt = f"{str(prompt).rstrip()}\n{note}"
        log.content[0] = conversation.SystemContent(content=str(prompt))
        # The words as the rules left them (no wake word, a mishearing put right), for the model and for the tools,
        # which read what was said from here.
        last = next(i for i in reversed(range(len(log.content))) if log.content[i].role == "user")
        log.content[last] = replace(log.content[last], content=request.text)
        names = {r["entity_id"] for r in rows}
        asked = 0

        async def ask(*, tools, nudge=None):
            nonlocal asked
            asked += 1
            step = f"model_{asked}"
            messages = recent(as_messages(log.content)) + ([{"role": "user", "content": nudge}] if nudge else [])
            turn.mark(step)
            first = lambda: turn.mark(step + "_first")
            try:
                # After a tool that refused, the answer is looked at before any of it is spoken.
                if stream and not tools and (turn.touched or not turn.failed):
                    return Message(await self._streamed(agent_id, turn, log, settings, messages, specs, first), [])
                return await self.client.ask(settings, messages, specs, tools=tools, first=first)
            finally:
                turn.mark(step + "_done")

        # With the tools. Once more only when a call was refused and nothing at all has been changed.
        for _ in range(2):
            message = Message("", [(None, *manual)]) if manual else await ask(tools=True)
            if not message.calls and not turn.touched and CLAIM.search(message.text or ""):
                _LOGGER.warning("Turn %s: the model said it did something and had not", turn.number)
                message = await ask(tools=True, nudge=NOTHING_DONE)
                if not message.calls and CLAIM.search(message.text or ""):
                    return NOT_DONE
            if not message.calls:
                return reworded(message.text).strip() or _outcome(turn)
            results = await self._run(agent_id, turn, log, context, specs, names, own, message)
            if manual:
                _, _, data, failed = results[0]
                if failed or not isinstance(data, dict) or data.get("status") == "unavailable":
                    return recipes.UNREACHABLE
                if not data.get("results"):
                    return "I couldn't find that in the appliance guide."
                break
            said = [answers.sentence(*r) for r in results]
            if all(s is not None for s in said):
                if not twofold.more(request.text, len(results)):
                    return answers.joined(said)
                message = await ask(tools=True, nudge=MORE)
                message.calls = [c for c in message.calls if (c[1], bare(c[2])) not in [(n, bare(a)) for n, a, *_ in results]]
                if not message.calls:
                    rest = reworded(message.text or "").strip()
                    return answers.joined([*said, twofold.REST if not rest or CLAIM.search(rest) else rest])
                said += [answers.sentence(*r) for r in await self._run(agent_id, turn, log, context, specs, names, own, message)]
                if all(s is not None for s in said):
                    return answers.joined(said)
                break
            # Something was only looked up, and the request also switches something: that is still to do.
            if turn.touched or not any(failed or name in STEPS for name, *_, failed in results) and not twofold.power_parts(request.text):
                break
        # The answer in words, asked for once more if it comes back empty.
        for nudge in (None, NUDGE):
            message = await ask(tools=False, nudge=nudge)
            if text := reworded(message.text).strip():
                if not turn.touched and not turn.spoken and CLAIM.search(text):
                    _LOGGER.warning("Turn %s: the model said it did something and had not", turn.number)
                    return NOT_DONE
                return text
        return _outcome(turn)

    async def _streamed(self, agent_id, turn, log, settings, messages, specs, first):
        """The answer call: its text goes to the chat log as it comes, so a long one is spoken from its first words."""
        parts = asyncio.Queue()
        task = asyncio.ensure_future(self.client.ask(settings, messages, specs, tools=False, heard=parts.put_nowait, first=first))
        task.add_done_callback(lambda _t: parts.put_nowait(None))

        async def deltas():
            yield {"role": "assistant"}
            held = ""
            opening = True
            while (part := await parts.get()) is not None:
                if opening:
                    held += part
                    if any(o.startswith(held) for o in FAILED_OPENINGS):
                        continue
                    part, opening = reworded(held), False
                turn.spoken += part
                yield {"content": part}
                if rambling(turn.spoken):
                    _LOGGER.warning("Turn %s: the answer was cut off at %s characters", turn.number, len(turn.spoken))
                    task.cancel()
                    return
            if opening and held:
                turn.spoken = reworded(held)
                yield {"content": turn.spoken}

        try:
            async for _content in log.async_add_delta_content_stream(agent_id, deltas()):
                pass
            if not task.cancelling():
                await task
        finally:
            task.cancel()
        return turn.spoken.strip()

    async def _run(self, agent_id, turn, log, context, specs, names, own, message):
        calls = []
        for number, (key, name, args) in enumerate(message.calls):
            known = find(specs, name)
            if name == "echo_timer" and args.get("operation") in ("start", "add") and len(message.calls) == 1:
                # The model has turned "a quarter of an hour" into 450 seconds. A length that was said is the length.
                if (said := said_seconds(turn.text)) and args.get("seconds") != said:
                    args = {**args, "seconds": said}
            calls.append(llm.ToolInput(id=key or f"call_{turn.number}_{number}", tool_name=known or name, tool_args=args, external=True))
        log.async_add_assistant_content_without_tools(
            conversation.AssistantContent(agent_id=agent_id, content=message.text or None, tool_calls=calls))
        out = []
        for call in calls:
            name = call.tool_name
            turn.tools.append(name)
            if find(specs, name) is None:
                data, failed = {"error": "There is no such tool."}, True
            elif (name.split("__")[-1] == "echo_recipe" and call.tool_args.get("operation") in ("open", "list")
                  and not recipes.RECIPE.search(turn.text)):
                data, failed = {"error": "Only open or list recipes on explicit request."}, True
            else:
                data, failed = await self._one(turn, log, context, names, own, call)
            log.async_add_assistant_content_without_tools(conversation.ToolResultContent(
                agent_id=agent_id, tool_call_id=call.id, tool_name=name, result=llm.ToolResult(data=data, error=failed)))
            turn.failed = turn.failed or failed
            out.append((name, call.tool_args, data, failed))
        return out

    async def _one(self, turn, log, context, names, own, call):
        name = call.tool_name

        async def work():
            if name == "execute_services":
                return await run_services(self.hass, call.tool_args, names, context.context)
            if name in own:
                return await own[name].call(own[name].parameters(dict(call.tool_args)))
            result = await log.llm_api.async_call_tool(call)
            return result

        try:
            if name.split("__")[-1] in READS or (name, call.tool_args.get("operation")) in LOOKS:
                result = await work()
            else:
                result = await self.owner.send(turn, name, work)
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 - the model is told, and says so
            _LOGGER.warning("Turn %s: %s failed (%s)", turn.number, name, err)
            return {"error": str(err) or type(err).__name__}, True
        data = getattr(result, "data", result)
        return data, bool(getattr(result, "error", False)) or (isinstance(data, dict) and "error" in data)
