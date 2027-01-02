"""The shared voice path: one owner per request, one reply, one order of rules, rooms, and the model client's safeguards."""
import asyncio
import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

import test_relay  # noqa: F401 - loads the integration as a package
from homeassistant.components import conversation
from homeassistant.exceptions import HomeAssistantError
from custom_components.echo_experience.core import said_seconds
from custom_components.echo_experience.voice import agent as agent_module, answers, llm, reply as reply_module, rooms, rules, setup
from custom_components.echo_experience.voice.reply import Replies, Reply, ReplyView
from custom_components.echo_experience.voice.turn import Owner, State, Superseded, Turn, saw_service


def house(**services):
    return NS(data={}, states=NS(get=lambda e: NS(state="idle", name=e, attributes={})), services=NS(async_call=AsyncMock(), has_service=Mock(return_value=True), **services),
              async_create_background_task=lambda coro, name: asyncio.ensure_future(coro), loop=NS(call_later=Mock()), http=NS(register_view=Mock()))


def a_turn(text="hello", **extra):
    return Turn(**{"profile": {"id": "study", "area_id": "study"}, "heard": "dev", "satellite": "assist_satellite.dot", "acts": "dev", "raw": text, "text": text, **extra})


class LengthTest(unittest.TestCase):
    """The length that was said, only where the words leave no doubt."""

    def test_lengths(self):
        for text, wanted in {
            "set a sprouts timer for a quarter of an hour": 900, "set a five-minute timer": 300, "timer for an hour and 20 minutes": 4800,
            "an hour and a half": 5400, "half an hour": 1800, "one minute thirty seconds": 90, "set a thirty five minute nap timer": 2100,
            "set two timers for 5 minutes": 300, "set a ten minute timer for the potatoes": 600,
            "set a 5 minute and a 10 minute timer": None, "add a minute to the ten minute timer": None, "two and a half minutes": None,
            "set a timer for one minute thirty": None, "start a timer": None, "a hundred seconds": None, "1.5 hours": None, "set a 7:30 timer": None, "": None,
        }.items():
            self.assertEqual(said_seconds(text), wanted, text)


def call(domain, service):
    return NS(data={"domain": domain, "service": service})


call_event = call


class OwnerTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.owner, self.turn = Owner(house()), a_turn()

    async def test_a_send_finishes_when_its_request_is_cancelled(self):
        sent, go = [], asyncio.Event()

        async def light():
            saw_service(call("light", "turn_on"))
            await go.wait()
            sent.append("on")

        task = asyncio.ensure_future(self.owner.send(self.turn, "light", light))
        await asyncio.sleep(0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        go.set()
        await self.owner.settled(self.turn)
        self.assertEqual((sent, self.turn.claims[0].state), (["on"], State.ACCEPTED))
        self.assertFalse(self.owner.tasks)

    async def test_what_is_still_looking_something_up_never_sends(self):
        for own in ("rules", "tool"):
            found, sent = asyncio.Event(), []

            async def radio():
                saw_service(call("music_assistant", "search"))
                await found.wait()
                saw_service(call("music_assistant", "play_media"))
                sent.append("radio")

            turn = a_turn()
            task = asyncio.ensure_future(self.owner.send_rules(turn, radio) if own == "rules" else self.owner.send(turn, "echo_music", radio))
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            task.cancel()
            await asyncio.sleep(0)
            found.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
            await self.owner.settled(turn)
            self.assertEqual((sent, turn.touched, [c.state for c in turn.claims]), ([], False, [] if own == "rules" else [State.ABANDONED]))

    async def test_nothing_is_sent_after_the_request_was_replaced(self):
        self.turn.cancelled = True
        work = AsyncMock()
        with self.assertRaises(Superseded):
            await self.owner.send(self.turn, "light", work)
        with self.assertRaises(Superseded):
            await self.owner.send_rules(self.turn, work)
        work.assert_not_called()
        self.assertEqual(self.turn.claims[0].state, State.ABANDONED)
        self.assertFalse(self.turn.touched, "certainly not sent, so it may still be said that nothing happened")

    async def test_an_error_that_is_returned_is_not_accepted(self):
        for sent, state in ((False, State.REJECTED), (True, State.UNKNOWN)):
            turn = Turn(profile={"id": "study"}, heard="d", satellite="s", acts="d", raw="x", text="x")

            async def work():
                if sent:
                    saw_service(call("light", "turn_on"))
                return {"error": "There is no such room."}

            await self.owner.send(turn, "echo_heating", work)
            self.assertEqual((turn.claims[0].state, turn.done, turn.touched), (state, False, sent))

    async def test_no_answer_is_unknown_and_an_error_is_rejected(self):
        with self.assertRaises(TimeoutError), self.assertLogs(level="WARNING"):
            async def slow():
                saw_service(call("light", "turn_on"))
                await asyncio.sleep(5)

            await self.owner.send(self.turn, "slow", slow, limit=0.01)
        with self.assertRaises(HomeAssistantError):
            await self.owner.send(self.turn, "bad", AsyncMock(side_effect=HomeAssistantError("no")))
        self.assertEqual([c.state for c in self.turn.claims], [State.UNKNOWN, State.REJECTED])
        self.assertTrue(self.turn.touched)


class Stream:
    def __init__(self, *chunks, before=None, error=None):
        self.chunks, self.before, self.error = chunks, before, error

    async def async_stream_result(self):
        if self.before:
            await self.before.wait()
        if self.error:
            raise self.error
        for chunk in self.chunks:
            yield chunk


class ReplyTest(unittest.IsolatedAsyncioTestCase):
    """The display and the listener can never both have a reply, and one of them always does."""

    def setUp(self):
        self.hass = house()
        self.replies = Replies(self.hass)
        self.view = ReplyView(self.replies)
        self.sent = []
        response = NS(prepare=AsyncMock(), write=AsyncMock(side_effect=self.sent.append), write_eof=AsyncMock(), status=200)
        for name, value in (("StreamResponse", Mock(return_value=response)),):
            p = patch.object(reply_module.web, name, value)
            p.start()
            self.addCleanup(p.stop)
        for name, value in (("FETCH_LIMIT", 0.05), ("SPEECH_LIMIT", 0.05), ("vs_service", lambda h, p, n: "show_" + n)):
            p = patch.object(reply_module, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.turn = a_turn(reply={"display": True, "satellite": "assist_satellite.show"})

    def device(self, fetch):
        async def call(domain, service, data, blocking=True):
            self.called = (domain, service, data)
            if service != "show_announce_stop":
                return await fetch(data.get("url") or data["media_id"])
        self.hass.services.async_call = call

    async def get(self, url):
        return await self.view.get(None, url.rsplit("/", 1)[1].removesuffix(".mp3"))

    async def test_the_display_takes_it(self):
        self.device(self.get)
        self.assertEqual("elsewhere", await self.replies.elsewhere(self.turn, "It is dry.", Stream(b"a", b"", b"b"), "http://ha"))
        await asyncio.sleep(0.01)
        self.assertEqual(self.sent, [b"a", b"b"])
        self.assertEqual(self.called[:2], ("esphome", "show_announce"))
        self.assertEqual((self.called[2]["message"], self.called[2]["audio_only"]), ("It is dry.", False), "its words are on the screen")

    async def test_a_speaker_takes_it(self):
        self.turn.reply = {"display": False, "satellite": "assist_satellite.other"}
        self.device(self.get)
        self.assertEqual("elsewhere", await self.replies.elsewhere(self.turn, "It is dry.", Stream(b"a"), "http://ha"))
        self.assertEqual(self.called[:2], ("assist_satellite", "announce"))
        self.assertEqual((self.called[2]["entity_id"], self.called[2]["preannounce"]), ("assist_satellite.other", False))

    async def test_the_listener_says_it_when_the_display_does_not(self):
        async def refuses(url):
            raise HomeAssistantError("away")

        for fetch in (refuses, lambda url: asyncio.sleep(0.3)):
            self.device(fetch)
            with self.assertLogs(level="WARNING"):
                self.assertEqual("listener", await self.replies.elsewhere(self.turn, "It is dry.", Stream(b"a"), "http://ha"))
        url = self.called[2]["url"]
        self.assertEqual((await self.get(url)).status, 410, "too late: it is the listener's now")
        self.assertEqual(self.sent, [])

    async def test_speech_that_fails_or_is_late_leaves_it_to_the_listener(self):
        for stream in (Stream(error=HomeAssistantError("no speech")), Stream(b"a", before=asyncio.Event())):
            self.device(self.get)
            with self.assertLogs(level="WARNING"):
                self.assertEqual("listener", await self.replies.elsewhere(self.turn, "It is dry.", stream, "http://ha"))
        self.assertEqual(self.sent, [])

    async def test_a_new_request_takes_the_old_reply_back(self):
        ready = asyncio.Event()
        self.device(self.get)
        task = asyncio.ensure_future(self.replies.elsewhere(self.turn, "It is dry.", Stream(b"old", before=ready), "http://ha"))
        await asyncio.sleep(0.01)
        self.assertFalse(self.replies.stop("study"), "it was not being spoken yet")
        ready.set()
        self.assertEqual(await task, "nobody", "the device that asked then must not say it now either")
        self.assertEqual(self.sent, [])

    async def test_a_new_request_ends_a_reply_being_spoken(self):
        self.device(self.get)
        await self.replies.elsewhere(self.turn, "It is dry. " * 9, Stream(b"a"), "http://ha")
        self.assertTrue(self.replies.stop("study"))
        await asyncio.sleep(0)
        self.assertEqual(self.called[1], "show_announce_stop")
        self.assertFalse(self.replies.stop("study"))

    async def test_a_cancelled_request_silences_the_display(self):
        self.device(self.get)
        task = asyncio.ensure_future(self.replies.elsewhere(self.turn, "It is dry.", Stream(b"old", before=asyncio.Event()), "http://ha"))
        await asyncio.sleep(0.01)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0)
        self.assertEqual(self.called[1], "show_announce_stop")

    async def test_every_order_of_events_has_one_owner(self):
        for first, second in (("claim", "withdraw"), ("withdraw", "claim"), ("cancel", "claim"), ("cancel", "withdraw")):
            reply = Reply(None)
            self.assertTrue(getattr(reply, first)())
            self.assertFalse(getattr(reply, second)(), (first, second))


class AnswerTest(unittest.TestCase):
    def test_sentences(self):
        say = answers.sentence
        done = {"status": "completed"}
        for name, args, result, wanted in (
            ("echo_timer", {"operation": "start", "seconds": 600, "name": "potatoes"}, done, "Potatoes timer set for 10 minutes."),
            ("echo_timer", {"operation": "start", "seconds": 600, "name": "ten minute"}, done, "Timer set for 10 minutes."),
            ("echo_timer", {"operation": "start", "seconds": 60, "name": None}, done, "Timer set for 1 minute."),
            ("echo_timer", {"operation": "cancel"}, {"status": "dismissed"}, "Timer stopped."),
            ("echo_timer", {"operation": "status"}, {"timers": []}, None),
            ("echo_music", {"action": "play"}, {"status": "request_accepted"}, "OK."),
            ("echo_music", {"action": "stop"}, {"status": "request_accepted"}, "Stopped."),
            ("echo_music", {"action": "play"}, {"status": "not_found"}, None),
            ("echo_weather", {}, {"summary": "x"}, None),
            ("execute_services", {}, {"success": True}, "OK."),
        ):
            self.assertEqual(say(name, args, result, False), wanted, (name, args))
        self.assertIsNone(say("echo_timer", {"operation": "start", "seconds": 1}, done, True), "a failed call is never said to have worked")
        self.assertIsNone(say("execute_services", {}, {"error": "no"}, False))
        self.assertEqual(answers.joined(["OK.", "Timer stopped.", "OK."]), "Timer stopped.")
        self.assertEqual(answers.joined(["OK.", "OK."]), "OK.")


SETTINGS = llm.Settings(url="http://x", key="k", model="m", prompt="You are {{ ha_name }}.", apis=["a"], extra={})


class Tool:
    description = "x"

    def __init__(self, name, schema):
        import voluptuous as vol
        self.name, self.parameters = name, vol.Schema(schema(vol))


class BrainTest(unittest.IsolatedAsyncioTestCase):
    """The model client: Home Assistant never runs a tool or speaks by itself, and there is always something to say."""

    def setUp(self):
        self.hass = house()
        self.hass.config = NS(location_name="Home")
        self.results = {}
        self.ran = []
        self.sends = set()

        async def call(tool_input):
            self.ran.append((tool_input.tool_name, dict(tool_input.tool_args)))
            result = self.results.get(tool_input.tool_name, {"status": "completed"})
            if tool_input.tool_name in self.sends:
                saw_service(call_event("light", "turn_on"))
            if isinstance(result, Exception):
                raise result
            return result

        self.api = NS(tools=[Tool("echo_timer", lambda v: {v.Required("operation"): str, v.Optional("name"): str, v.Optional("seconds"): int}),
                             Tool("echo_music", lambda v: {v.Optional("action"): str}), Tool("echo_weather", lambda v: {})],
                      custom_serializer=None, async_call_tool=call)
        for target, name, value in ((llm.llm, "async_get_api", AsyncMock(return_value=self.api)), (llm, "exposed", lambda hass: []),
                                    (llm.template, "Template", lambda text, hass: NS(async_render=lambda variables, parse_result: "PROMPT"))):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.brain = llm.Brain(self.hass, Owner(self.hass))
        self.asked = []

    def model(self, *messages):
        todo = list(messages)

        async def ask(settings, sent, specs, *, tools, heard=None, first=None):
            self.asked.append({"messages": [dict(m) for m in sent], "tools": tools, "streamed": heard is not None, "specs": specs})
            message = todo.pop(0)
            if isinstance(message, Exception):
                raise message
            if heard:
                for part in message.text.split(" "):
                    heard(part + " ")
            return message

        self.brain.client.ask = ask

    async def answer(self, text="hello", *, raw=None, stream=False):
        self.turn = a_turn(text, raw=raw or "Alexa, " + text)
        self.log = conversation.ChatLog(self.hass, "c")
        self.log.async_add_user_content(conversation.UserContent(content=self.turn.raw))
        request = NS(text=text, as_llm_context=lambda name: NS(context=None))
        return await self.brain.answer("conversation.echo", self.turn, request, self.log, SETTINGS, stream=stream)

    def add_guides(self):
        manual = Tool("echo_guide", lambda v: {v.Required("appliance_id"): str, v.Required("query"): str})
        manual.appliances = [{"id": "air_fryer", "name": "Air fryer", "aliases": ["airfryer", "Ninja"], "model": "AF500UK"},
                             {"id": "microwave", "name": "Microwave"}]
        self.api.tools.extend([manual, Tool("echo_recipe", lambda v: {v.Required("operation"): str})])
        self.results["echo_guide"] = {"status": "matched", "results": [{"page": 16, "excerpt": "Cooking chart"}]}

    async def test_appliance_questions_read_the_manual_before_speaking(self):
        self.add_guides()
        self.brain.cookbook = NS(note=lambda p: "Open recipe in this room.")
        for text in ("How do you cook burgers in the air fryer?", "How do you cook beef burgers in the air fryer?",
                     "How long to cook a beef burger for in the air fryer?",
                     "What temperature do you cook sweet potato fries at in the air fryer?",
                     "How do I cook chips in my airfryer?", "How long to cook chips in the AF500UK?"):
            with self.subTest(text=text):
                self.ran.clear()
                self.asked.clear()
                self.model(llm.Message("From the guide.", []))
                self.assertEqual(await self.answer(text), "From the guide.")
                self.assertEqual(self.ran, [("echo_guide", {"appliance_id": "air_fryer", "query": text})])
                answer, = self.asked
                self.assertFalse(answer["tools"])
                self.assertNotIn("echo_recipe", [s["name"] for s in answer["specs"]])
                self.assertNotIn("Open recipe", answer["messages"][0]["content"])
                self.assertIn("Cooking chart", answer["messages"][-1]["content"])

    async def test_cooking_without_a_named_appliance_does_not_open_a_recipe(self):
        self.add_guides()
        for text in ("How do I make chilli?", "Is the air fryer on?", "How long is left on the air fryer timer?",
                     "How do I cook chips in the air fryer or microwave?", "Search online for how to cook chips in the Ninja",
                     "How do I cook chips in the air fryer and turn off the lights?"):
            self.model(llm.Message("OK.", []))
            await self.answer(text)
            self.assertNotIn("echo_recipe", [s["name"] for s in self.asked[-1]["specs"]])
        self.assertFalse(self.ran)

    async def test_recipes_by_request_and_while_open(self):
        self.add_guides()
        self.model(llm.Message("Which one?", []))
        await self.answer("What air fryer recipes can I cook?")
        self.assertIn("echo_recipe", [s["name"] for s in self.asked[-1]["specs"]])
        self.assertFalse(self.ran)
        self.brain.cookbook = NS(note=lambda p: "Open recipe in this room.")
        self.model(llm.Message("", [("1", "echo_recipe", {"operation": "read"})]), llm.Message("Yes.", []))
        await self.answer("Can I use butter instead?")
        self.assertEqual(self.ran, [("echo_recipe", {"operation": "read"})])
        self.model(llm.Message("", [("2", "echo_recipe", {"operation": "open"})]), llm.Message("Which dish?", []))
        await self.answer("How do I make pancakes?")
        self.assertEqual(len(self.ran), 1)

    async def test_missing_chart_never_turns_into_a_recipe_or_a_guess(self):
        self.add_guides()
        self.results["echo_guide"] = {"status": "no_match", "results": []}
        self.assertIn("couldn't find", await self.answer("How long to cook chips in the air fryer?"))
        self.results["echo_guide"] = {"status": "unavailable", "results": []}
        self.assertIn("can't reach", await self.answer("How do I defrost chicken in the microwave?"))
        self.assertEqual(self.ran[-1][1]["appliance_id"], "microwave")
        self.assertFalse(self.asked)

    async def test_the_model_gets_the_cleaned_words(self):
        self.model(llm.Message("Hello.", []))
        self.assertEqual(await self.answer("add two minutes"), "Hello.")
        self.assertEqual([m["content"] for m in self.asked[0]["messages"]], ["PROMPT", "add two minutes"])
        self.assertEqual(self.log.content[1].content, "add two minutes", "tools read what was said from the chat log")

    async def test_a_long_conversation_is_sent_from_its_latest_requests(self):
        self.results["echo_weather"] = {"temperature": 3}
        for i in range(llm.REMEMBERED + 2):
            self.asked.clear()
            self.model(llm.Message("", [("1", "echo_weather", {})]), llm.Message(f"Answer {i}.", []))
            text = f"question {i}"
            if i:
                self.log.async_add_user_content(conversation.UserContent(content=text))
                self.turn = a_turn(text)
                request = NS(text=text, as_llm_context=lambda name: NS(context=None))
                with patch.object(llm.template, "Template", lambda *_: NS(async_render=lambda variables, parse_result: "Rules.")):
                    await self.brain.answer("conversation.echo", self.turn, request, self.log, SETTINGS, stream=False)
            else:
                await self.answer(text)
            first = max(0, i + 1 - llm.REMEMBERED)
            for asked in self.asked:  # also after a tool
                sent = asked["messages"]
                self.assertEqual(sent[0]["role"], "system")
                self.assertEqual([m["content"] for m in sent if m["role"] == "user"], [f"question {n}" for n in range(first, i + 1)])
                self.assertEqual(sent[1]["role"], "user", "never an answer without its request, or a result without its call")
        self.assertEqual(sum(c.role == "user" for c in self.log.content), llm.REMEMBERED + 2, "the conversation itself is left whole")

    async def test_a_command_is_said_by_code_after_one_call(self):
        self.model(llm.Message("", [("1", "echo_timer", {"operation": "start", "seconds": 300, "name": "egg"})]))
        self.assertEqual(await self.answer("set an egg timer"), "Egg timer set for 5 minutes.")
        self.assertEqual(len(self.asked), 1)
        call = next(c for c in self.log.content if c.role == "assistant").tool_calls[0]
        self.assertTrue(call.external, "Home Assistant must never run it itself")
        self.assertEqual(self.turn.claims[0].state, State.ACCEPTED)

    async def test_the_length_that_was_said_wins(self):
        self.model(llm.Message("", [("1", "echo_timer", {"operation": "start", "seconds": 450})]))
        self.assertEqual(await self.answer("set a timer for a quarter of an hour"), "Timer set for 15 minutes.")
        self.assertEqual(self.ran, [("echo_timer", {"operation": "start", "seconds": 900})])

    async def test_a_timer_name_must_be_asked_for(self):
        self.model(llm.Message("Hi.", []))
        await self.answer()
        schema = next(s for s in self.asked[0]["specs"] if s["name"] == "echo_timer")["parameters"]
        self.assertIn("name", schema["required"])
        self.assertNotIn("seconds", schema["required"])

    async def test_a_reading_is_put_into_words_and_only_that_is_streamed(self):
        self.results["echo_weather"] = {"temperature": 3}
        for stream in (True, False):
            self.asked.clear()
            self.model(llm.Message("", [("1", "echo_weather", {})]), llm.Message("It is three degrees.", []))
            self.assertEqual(await self.answer("weather", stream=stream), "It is three degrees.")
            self.assertEqual([(a["tools"], a["streamed"]) for a in self.asked], [(True, False), (False, stream)])
            self.assertFalse(self.turn.claims, "reading changes nothing")

    async def test_words_beside_a_tool_call_are_not_the_answer(self):
        self.model(llm.Message("Setting it now, one moment please.", [("1", "echo_timer", {"operation": "start", "seconds": 60})]))
        self.assertEqual(await self.answer("timer"), "Timer set for 1 minute.")

    async def test_an_empty_answer_is_asked_for_once_more(self):
        self.model(llm.Message("", [("1", "echo_weather", {})]), llm.Message("", []), llm.Message("Dry.", []))
        self.assertEqual(await self.answer("weather"), "Dry.")
        self.assertEqual([a["messages"][-1]["content"] == llm.NUDGE for a in self.asked], [False, False, True])

    async def test_still_empty_is_never_silence(self):
        self.model(llm.Message("", [("1", "echo_weather", {})]), llm.Message("", []), llm.Message("", []))
        self.assertEqual(await self.answer("weather"), llm.STUCK)

    async def test_a_refused_call_may_be_tried_once_more(self):
        self.results["echo_timer"] = HomeAssistantError("Name one of them.")
        self.model(llm.Message("", [("1", "echo_timer", {"operation": "cancel"})]), llm.Message("", [("2", "echo_timer", {"operation": "cancel", "name": "egg"})]), llm.Message("There is no such timer.", []))
        with self.assertLogs(level="WARNING"):
            self.assertEqual(await self.answer("cancel"), "There is no such timer.")
        self.assertEqual([a["tools"] for a in self.asked], [True, True, False])

    async def test_a_failed_command_is_never_said_to_be_done(self):
        self.results["echo_timer"] = HomeAssistantError("offline")
        for after in ([llm.Message("", [])], [llm.Message("", [("2", "echo_timer", {"operation": "cancel"})]), llm.Message("", []), llm.Message("", [])]):
            for stream in (False, True):
                self.model(llm.Message("", [("1", "echo_timer", {"operation": "cancel"})]), *after)
                with self.assertLogs(level="WARNING"):
                    self.assertEqual(await self.answer("cancel the timer", stream=stream), llm.FAILED)

    async def test_what_was_sent_is_not_tried_again(self):
        self.sends = {"echo_music"}
        self.results["echo_music"] = {"error": "one speaker is away"}
        self.model(llm.Message("", [("1", "echo_music", {"action": "volume_up"})]), llm.Message("One speaker is away.", []))
        self.assertEqual(await self.answer("louder"), "One speaker is away.")
        self.assertEqual((len(self.ran), [a["tools"] for a in self.asked]), (1, [True, False]))

    async def test_services_are_all_checked_before_any_is_sent(self):
        self.hass.services.async_call = AsyncMock()
        row = lambda entity: {"domain": "light", "service": "toggle", "service_data": {"entity_id": entity}}
        self.assertIn("error", await llm.run_services(self.hass, {"list": [row("light.a"), row("light.typo")]}, {"light.a"}, None))
        self.hass.services.async_call.assert_not_awaited()
        self.assertEqual(await llm.run_services(self.hass, {"list": [row("light.a")]}, {"light.a"}, None), {"success": True})

    async def test_an_answer_that_goes_in_circles_is_cut(self):
        self.model(llm.Message("", [("1", "echo_weather", {})]), llm.Message("It is raining and it is going to rain again. " * 200, []))
        with self.assertLogs(level="WARNING"):
            self.assertLess(len(await self.answer("weather", stream=True)), 300)

    async def test_what_is_already_being_said_is_the_answer(self):
        async def ask(settings, sent, specs, *, tools, heard=None, first=None):
            if tools:
                return llm.Message("", [("1", "echo_weather", {})])
            heard(self.begun)
            await asyncio.sleep(0)
            raise llm.Unreachable

        for self.begun, wanted in (("Rain is expected from the west this afternoon, turning to sleet later", None), ("Rain is", llm.UNREACHABLE)):
            self.brain.client.ask = ask
            with self.assertLogs(level="WARNING"):
                self.assertEqual(await self.answer("weather", stream=True), wanted or self.begun)

    async def test_any_other_fault_still_gets_a_sentence(self):
        with patch.object(llm.llm, "async_get_api", AsyncMock(side_effect=HomeAssistantError("API not found"))), self.assertLogs(level="ERROR"):
            self.assertEqual(await self.answer(), llm.FAILED)

    async def test_one_failure_does_not_stop_the_rest(self):
        self.results["echo_timer"] = HomeAssistantError("no")
        self.model(llm.Message("", [("1", "echo_timer", {"operation": "start"}), ("2", "echo_music", {"action": "stop"})]), llm.Message("That did not work.", []), llm.Message("That did not work.", []))
        with self.assertLogs(level="WARNING"):
            await self.answer("both")
        self.assertEqual([name for name, _ in self.ran], ["echo_timer", "echo_music"])

    async def test_a_tool_named_with_the_other_dash_is_found_and_an_unknown_one_is_not_run(self):
        self.model(llm.Message("", [("1", "echo-timer", {"operation": "start", "seconds": 60})]))
        self.assertEqual(await self.answer("timer"), "Timer set for 1 minute.")
        self.ran.clear()
        self.model(llm.Message("", [("1", "launch", {})]), llm.Message("I can't do that.", []))
        self.assertEqual(await self.answer("launch"), "I can't do that.")
        self.assertEqual(self.ran, [])

    async def test_when_the_model_is_down_or_stuck(self):
        self.model(llm.Unreachable())
        with self.assertLogs(level="WARNING"):
            self.assertEqual(await self.answer(), llm.UNREACHABLE)
        self.model(llm.Stuck("too long"))
        with self.assertLogs(level="WARNING"):
            self.assertEqual(await self.answer(), llm.STUCK)
        # Something was done before it went: it is not said that nothing could be.
        self.results["echo_music"] = {"status": "odd"}
        self.model(llm.Message("", [("1", "echo_music", {"action": "play"})]), llm.Unreachable())
        with self.assertLogs(level="WARNING"):
            self.assertEqual(await self.answer(), llm.FAILED)

    async def test_the_older_wording_of_a_failure_is_not_used(self):
        for stream in (False, True):
            self.model(llm.Message("", [("1", "echo_weather", {})]), llm.Message("The action failed. Try later.", []))
            self.assertEqual(await self.answer(stream=stream), "Something went wrong. Try later.")


class RulesTest(unittest.IsolatedAsyncioTestCase):
    """One order for every room."""

    def setUp(self):
        self.pilot = NS(respond=AsyncMock(return_value=None))
        self.runtime = NS(timers=lambda p: [], ringing_timers=lambda p: [], holds=None, hushed={}, ducking=None, pilot_for=lambda p: self.pilot,
                          stop_route=NS(answer=AsyncMock(return_value="Stopped.")))
        self.volume = AsyncMock(return_value=None)
        p = patch.object(rules.relay, "room_volume", self.volume)
        p.start()
        self.addCleanup(p.stop)

    async def decide(self, text):
        self.turn = a_turn(text, raw=text)
        self.turn.text = rules.clean(self.turn.profile, text)
        return await rules.decide(self.runtime, self.turn, NS(text=text, device_id="dev", satellite_id=None, context=None))

    async def test_only_the_wake_word(self):
        self.assertEqual((await self.decide("Alexa."), self.turn.route), ("", "wake_word_only"))

    async def test_a_list_of_hints_is_not_a_request(self):
        self.assertEqual(await self.decide(test_relay.HINT_LIST), rules.relay.REPLY_NOT_HEARD)

    async def test_stop_goes_before_volume_and_rules(self):
        self.assertEqual((await self.decide("Alexa, stop."), self.turn.route), ("Stopped.", "stop"))
        self.volume.assert_not_called()
        self.pilot.respond.assert_not_called()

    async def test_volume_goes_before_the_rules(self):
        self.volume.return_value = "OK."
        self.assertEqual((await self.decide("Alexa, turn it up."), self.turn.route), ("OK.", "volume"))
        self.pilot.respond.assert_not_called()

    async def test_what_no_rule_knows_goes_to_the_model_in_clean_words(self):
        self.assertIsNone(await self.decide("Alexa, who wrote Dune?"))
        self.assertEqual(self.turn.text.casefold(), "who wrote dune?")
        self.assertEqual(self.pilot.respond.await_args.args[0].text, self.turn.text)


class LevelTest(unittest.TestCase):
    """A light level is written in words by speech-to-text, in digits by some models of it."""

    def test_a_level_in_words(self):
        from custom_components.echo_experience.assist import target_words
        for text, wanted in {
            "Dim the lights to thirty percent.": "lights", "Set the study lights to twenty five percent": "study lights", "dim the lights to 30%": "lights",
            "Set the lights to a hundred percent": "lights", "Dim the lights to half": "lights", "Turn the bedroom two lights to forty": "bedroom two lights",
            "Dim the lights": "lights", "Set the lights at fifty percent in the study": "lights at fifty percent in the study", "Set the lamp to the left": "lamp to the left",
        }.items():
            self.assertEqual(target_words(text, 30), ("on", wanted), text)


class EveryRoomTest(unittest.TestCase):
    """The house's own readings are not the kitchen's: every room may ask."""

    def test_household_readings(self):
        from custom_components.echo_experience import kitchen_nlu as nlu
        values = {nlu.CHARGE: ("69", "%"), nlu.OUTSIDE: ("8.5", "\u00b0C")}
        hass = NS(states=NS(get=lambda e: NS(state=values[e][0], attributes={"unit_of_measurement": values[e][1]})))
        with patch.object(nlu, "async_should_expose", lambda *a: False), patch.object(nlu, "KitchenTelemetry", Mock()):
            for area in ("kitchen", "study", "studio"):
                pilot = nlu.RoomPilot(NS(hass=hass, assist_areas={area}), area)
                with self.assertRaises(nlu.Defer):
                    pilot.read({}, "battery.status", None, None)  # the older path, with its switches off
                with nlu.everywhere():
                    self.assertEqual(pilot.read({}, "battery.status", None, None), "The home battery is 69 percent charged.")
                    self.assertEqual(pilot.read({}, "temperature.outside", None, None), "It's 8.5 degrees Celsius outside.")


PROFILES = [
    {"id": "show", "area_id": "kitchen", "satellite": "assist_satellite.dash", "device_id": "d0", "native": {"satellite": "assist_satellite.show", "device_id": "d1"},
     "voice_output": "screen", "input_satellites": ["assist_satellite.k1", "assist_satellite.k2"], "music_player": "media_player.group", "speakers": [{"entity_id": "media_player.group", "name": "G"}],
     "native_players": ["media_player.a"], "ducking": {"players": ["media_player.a"], "volume_factor": 0.2}, "volume_step": 0.05, "volume_max": 0.7},
    {"id": "dot_1", "area_id": "study", "satellite": "assist_satellite.s1", "device_id": "d2", "screenless": True, "music_player": "media_player.study", "speakers": [], "volume_step": 0.05, "volume_max": 0.7},
    {"id": "dot_2", "area_id": "study", "satellite": "assist_satellite.s2", "device_id": "d3", "screenless": True, "music_player": "media_player.study", "speakers": [], "volume_step": 0.05, "volume_max": 0.7},
]


class RoomsTest(unittest.TestCase):
    def test_found(self):
        self.assertEqual(rooms.areas(PROFILES), ["kitchen", "study"])
        kitchen, study = rooms.found(PROFILES, "kitchen"), rooms.found(PROFILES, "study")
        self.assertEqual((kitchen["listeners"], kitchen["music_player"]), (["assist_satellite.k1", "assist_satellite.k2"], "media_player.group"))
        self.assertEqual((study["listeners"], study["music_player"]), (["assist_satellite.s1", "assist_satellite.s2"], "media_player.study"))
        self.assertEqual(rooms.found(PROFILES, "loft")["listeners"], [])

    def test_setting_rooms_up_as_found_changes_nothing(self):
        made = {a: rooms.found(PROFILES, a) for a in rooms.areas(PROFILES)}
        self.assertEqual(rooms.lay_over(None, PROFILES, made), PROFILES)
        self.assertIsNone(next((rooms.problem(r, {b: s for b, s in made.items() if b != a}, PROFILES) for a, r in made.items() if rooms.problem(r, {}, PROFILES)), None))

    def test_devices_with_speakers_of_their_own_keep_them(self):
        profiles = [PROFILES[1], {**PROFILES[2], "music_player": "media_player.other", "volume_max": 0.5}]
        room = rooms.found(profiles, "study")
        self.assertIsNone(room["music_player"])
        self.assertEqual(rooms.lay_over(None, profiles, {"study": room}), profiles)
        self.assertEqual([p["volume_max"] for p in rooms.lay_over(None, profiles, {"study": {**room, "volume_max": 0.3}})], [0.3, 0.3])

    def test_changes(self):
        made = {"kitchen": {**rooms.found(PROFILES, "kitchen"), "volume_max": 0.5, "music_player": None}}
        out = rooms.lay_over(None, PROFILES, made)
        self.assertEqual((out[0]["volume_max"], out[0]["music_player"], out[0]["speakers"], out[0]["native_players"], "ducking" in out[0]), (0.5, None, [], [], False))
        self.assertEqual(out[1:], PROFILES[1:])
        self.assertEqual(PROFILES[0]["volume_max"], 0.7, "the profiles found are not changed")

    def test_a_player_in_use_brings_its_speakers(self):
        made = {"study": {**rooms.found(PROFILES, "study"), "music_player": "media_player.group"}}
        out = rooms.lay_over(None, PROFILES, made)
        self.assertEqual((out[1]["music_player"], out[1]["ducking"]["players"]), ("media_player.group", ["media_player.a"]))

    def test_problems(self):
        study = rooms.found(PROFILES, "study")
        self.assertIsNone(rooms.problem(study, {}, PROFILES))
        for change, wanted in (({"listeners": []}, "no_listener"), ({"listeners": ["assist_satellite.s1"] * 2}, "listener_twice"), ({"listeners": ["assist_satellite.show"]}, "listener_is_display"),
                               ({"listeners": ["assist_satellite.k1"]}, "listener_elsewhere"), ({"reply": "assist_satellite.k1"}, "reply_elsewhere"), ({"timers": "assist_satellite.show"}, "timers_elsewhere"), ({"volume_step": 0}, "volume")):
            self.assertEqual(rooms.problem({**study, **change}, {"kitchen": rooms.found(PROFILES, "kitchen")}, PROFILES), wanted)


class PutTest(unittest.TestCase):
    """Export and import give the same rooms, all or nothing."""

    def setUp(self):
        self.entry = NS(subentries={}, options={})
        self.hass = NS(config_entries=NS(_async_update_entry=lambda entry, subentries: setattr(entry, "subentries", subentries)))
        self.gone = set()
        for target, name, value in ((rooms, "name_of", lambda hass, area: area.title()), (setup, "known_entity", lambda hass, entity: entity not in self.gone)):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_a_device_that_is_gone_is_refused(self):
        self.gone = {"assist_satellite.s2"}
        with self.assertRaises(HomeAssistantError):
            setup.put(self.hass, self.entry, [{"area_id": "study"}], PROFILES)
        self.assertEqual(self.entry.subentries, {})

    def test_round_trip(self):
        wanted = [rooms.found(PROFILES, a) for a in rooms.areas(PROFILES)]
        wanted[1] |= {"reply": "assist_satellite.s2", "timers": "assist_satellite.s1", "volume_max": 0.4}
        setup.put(self.hass, self.entry, wanted, PROFILES)
        out = json.loads(json.dumps(rooms.exported(rooms.stored(self.entry))))
        ids = set(self.entry.subentries)
        self.assertEqual(out, sorted(wanted, key=lambda r: r["area_id"]))
        setup.put(self.hass, self.entry, out, PROFILES)
        self.assertEqual(rooms.exported(rooms.stored(self.entry)), out)
        self.assertEqual(set(self.entry.subentries), ids, "the same rooms keep their identity")
        setup.put(self.hass, self.entry, out[:1], PROFILES)
        told = rooms.exported(rooms.stored(self.entry), PROFILES)
        self.assertEqual([(r["area_id"], r.get("set_up", True)) for r in told], [("kitchen", True), ("study", False)])
        setup.put(self.hass, self.entry, told, PROFILES)
        self.assertEqual(list(rooms.stored(self.entry)), ["kitchen"])

    def test_one_bad_room_changes_nothing(self):
        for bad in ({"area_id": "study", "listeners": ["assist_satellite.k1"]}, {"area_id": "study", "colour": "red"}, {"area_id": "kitchen"}, {}):
            with self.assertRaises(HomeAssistantError):
                setup.put(self.hass, self.entry, [{"area_id": "kitchen"}, bad], PROFILES)
            self.assertEqual(self.entry.subentries, {})


class WhereTest(unittest.TestCase):
    """Which device listens, keeps the timers and answers."""

    def setUp(self):
        self.down = set()
        devices = {"assist_satellite.k1": "k1", "assist_satellite.k2": "k2", "assist_satellite.s1": "d2", "assist_satellite.s2": "d3", "assist_satellite.show": "d1"}
        runtime = test_relay.Experience(NS(data={}, states=NS(get=lambda e: NS(state="unavailable" if e in self.down else "idle"))), {"devices": PROFILES})
        runtime.device_of = devices.get
        self.agent = agent_module.EchoAssistant.__new__(agent_module.EchoAssistant)
        self.agent.runtime, self.agent.hass = runtime, runtime.hass
        self.runtime = runtime

    def turn(self, device):
        t = self.agent.turn(NS(device_id=device, satellite_id=None, text="Alexa, hello"))
        return t and (t.profile["id"], t.heard, t.acts, t.reply and (t.reply["display"], t.reply["satellite"]))

    def test_without_rooms_set_up(self):
        self.assertEqual(self.turn("k1"), ("show", "k1", "d1", (True, "assist_satellite.show")))
        self.assertEqual(self.turn("d3"), ("dot_2", "d3", "d3", None))
        self.assertIsNone(self.turn("unknown"), "never a guess")
        self.down.add("assist_satellite.show")
        self.assertEqual(self.turn("k1")[3], None, "the display is down, so the listener answers")

    def test_a_display_answers_its_own_request(self):
        self.assertEqual(self.turn("d1"), ("show", "d1", "d1", None), "not sent to itself a second time")
        self.runtime.rooms = {"kitchen": {"reply": "assist_satellite.show", "timers": "auto"}}
        self.assertEqual(self.turn("d1"), ("show", "d1", "d1", None))
        self.assertEqual(self.turn("k1")[3], (True, "assist_satellite.show"))
        self.runtime.rooms = {"kitchen": {"reply": "assist_satellite.k2", "timers": "auto"}}
        self.assertEqual(self.turn("d1")[3], (False, "assist_satellite.k2"))

    def test_chosen_devices(self):
        self.runtime.rooms = {"kitchen": {"reply": "heard", "timers": "auto"}, "study": {"reply": "assist_satellite.s2", "timers": "assist_satellite.s1"}}
        self.assertEqual(self.turn("k1"), ("show", "k1", "d1", None))
        self.assertEqual(self.turn("d3"), ("dot_1", "d3", "d2", None), "it heard and is the one to answer")
        self.assertEqual(self.turn("d2"), ("dot_1", "d2", "d2", (False, "assist_satellite.s2")))
        self.down.add("assist_satellite.s2")
        self.assertEqual(self.turn("d2")[3], None)
        self.down = {"assist_satellite.s1"}
        self.assertEqual(self.turn("d3"), ("dot_2", "d3", "d3", None), "the device for timers is off")


if __name__ == "__main__":
    unittest.main()
