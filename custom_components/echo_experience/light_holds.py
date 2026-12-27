"""Room lighting holds. Persist deadlines separately from vacancy and voice timers."""

import asyncio
import copy
from datetime import datetime, timedelta
import logging
import math
import re
import time

from homeassistant.auth.permissions.const import POLICY_CONTROL, POLICY_READ
from homeassistant.core import callback
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt

from . import brief
from .core import satellites, spoken_seconds, timer_words
from .relay import REPLY_NOT_HEARD, room_volume, strip_wake_word, unsure_power

_LOGGER = logging.getLogger(__name__)
WAKE_WORDS = ('alexa',)
ALIASES = {
    "kitchen diner": "kitchen",
    "dining room": "kitchen",
    "lounge": "living_room",
    "bedroom two": "bedroom_2",
    "spare room": "bedroom_2",
    "utility room": "utility",
    "hallway": "hall",
    "front yard": "front_garden",
    "office": "study",
}


# "Set the lights to normal" is not one: a room can have a mode of that name. "Turn the lights back" may have lost its "on".
NORMAL = r"(?:to )?(?:the |their )?(?:(?:current|usual) )?(?:normal|default|usual|automatic|auto)(?: (?:scene|setting|settings|level|brightness|lights?))?"
RESET = (
    r"(?:reset|restore) {lights}(?: (?:back )?" + NORMAL + r")?",
    r"revert {lights}(?: back)?(?: " + NORMAL + r")?",
    r"(?:set|put|turn|switch|change|bring|take|return|get|go) {lights} back " + NORMAL,
    r"(?:set|put|turn|switch|change|return) {lights} to (?:the |their )?(?:current |usual )?(?:default|automatic|auto)(?: (?:scene|setting|settings|level|brightness))?",
    r"(?:put|set|bring|change) {lights} back",
    r"{lights} back " + NORMAL,
)


def reset_room(words, names):
    """What follows "reset": the room that was named, "" for the one the request came from, None for another request."""
    lights = rf"(?:the )?(?:(?P<room>{names}) )?lights?(?: (?:override|hold))?(?: in (?:here|this room|(?:the )?(?P<where>{names})))?"
    for form in RESET:
        # Not str.format: the forms are patterns.
        if match := re.fullmatch(form.replace("{lights}", lights), words):
            return None if match["room"] and match["where"] else match["room"] or match["where"] or ""
    return None


def duration(text):
    if re.search(r"[-+]\s*\d", text):
        raise ValueError("Use a positive duration.")
    text = text.replace("half an hour", "30 minutes").replace(
        "a quarter of an hour", "15 minutes"
    )
    text = re.sub(r"\bhours? and a half$", "hours 30 minutes", text)
    decimal = re.fullmatch(r"(\d+\.\d+) (hours?|minutes?)", text)
    if decimal:
        seconds = round(
            float(decimal[1]) * (3600 if decimal[2].startswith("hour") else 60)
        )
    else:
        seconds = spoken_seconds(timer_words(text))
    if not seconds or not 1 <= seconds <= 31536000:
        raise ValueError("Say how long, for example two hours or thirty minutes.")
    return seconds


def until(text, now):
    """Next local occurrence, rejecting nonexistent wall times at spring forward."""
    text = (
        text.replace("a.m.", "am")
        .replace("p.m.", "pm")
        .replace("noon", "12pm")
        .replace("midnight", "12am")
    )
    if ":" not in text:
        clock = re.fullmatch(r"(.+?)\s*(am|pm)?", text)
        if clock:
            parts = timer_words(clock[1])
            if len(parts) == 2 and all(x.isdigit() for x in parts):
                text = parts[0] + ":" + parts[1].zfill(2) + (clock[2] or "")
            elif len(parts) == 1:
                text = parts[0] + (clock[2] or "")
    m = re.fullmatch(r"(\d{1,2})(?::(\d\d))?\s*(am|pm)?", text)
    if not m:
        raise ValueError("Say a time like nine am or sixteen thirty.")
    hour, minute = int(m[1]), int(m[2] or 0)
    if m[3]:
        if not 1 <= hour <= 12:
            raise ValueError("Use a valid time.")
        hour = hour % 12 + (12 if m[3] == "pm" else 0)
    elif not m[2] and 1 <= hour <= 12:
        raise ValueError("Please include AM or PM.")
    if hour > 23 or minute > 59:
        raise ValueError("Use a valid time.")
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    for day in (0, 1):
        wall = target + timedelta(days=day)
        for fold in (0, 1):
            stamp = wall.replace(fold=fold).timestamp()
            if stamp > now.timestamp():
                if datetime.fromtimestamp(stamp, now.tzinfo) != wall:
                    raise ValueError("That time is skipped by the clock change.")
                return stamp
    raise ValueError("Please repeat the end time.")


def parse(text, local, rooms, now):
    """Recognise whole requests only. Never send malformed holds to ordinary power tools."""
    words = " ".join(
        text.lower()
        .replace(",", " ")
        .replace("a.m.", "am")
        .replace("p.m.", "pm")
        .strip(" .!?")
        .split()
    )
    words = re.sub(
        r"^(?:alexa )?(?:(?:can|would|could) you )?(?:please )?", "", words
    ).removesuffix(" please")
    words = re.sub(r"\blighting\b", "lights", words)
    words = re.sub(r"^extend (?:the )?override ", "extend the light override ", words)
    if not re.search(r"\blights?\b", words):
        return None
    targets = {key.replace("_", " "): key for key in rooms}
    targets.update(ALIASES)
    names = "|".join(map(re.escape, sorted(targets, key=len, reverse=True)))
    if (named := reset_room(words, names)) is not None:
        room = targets[named] if named else local
        if room not in rooms:
            raise ValueError("Name a room with automatic lights.")
        return room, "reset", None
    match = re.match(
        r"^(keep|leave|hold|turn|switch|put|extend|cancel|clear|resume|how long (?:are|will)|how much time is left on|when (?:do|will)) ",
        words,
    )
    if not match:
        return None
    verb = match[1]
    rest = words[match.end() :]
    special = (
        verb in ("extend", "cancel", "clear", "resume")
        or "override" in rest
        or "hold" in rest
    )
    timing = re.fullmatch(r"(.+?) (for|until|till|by) (.+)", rest)
    if timing and not special and verb in ("turn", "switch", "put") and re.search(r" (?:set|start|play|add|boost|wake|remind|cancel|skip|move|pause|open|tell|what|how|snooze) ", timing[1]):
        return None  # "turn off the lights and set a timer for ten minutes": the length is not about the lights
    ordinary = not special and not timing and verb in ("turn", "switch", "put")
    if ordinary and not re.search(r"\b(?:on|off)\b", rest):
        return None
    if timing:
        rest = timing[1]
    prefix = re.match(r"^(on|off) ", rest)
    if prefix:
        rest = rest[prefix.end() :]
    rest = rest.removeprefix("the ").removeprefix("automatic ")
    rest = re.sub(r" (?:staying|stay|be|held|being held) (on|off)$", r" \1", rest)
    rest = rest.removesuffix(" go back to automatic")
    target = re.fullmatch(
        rf"(?:(?P<room>{names}) )?lights?(?: (?:override|hold))?(?: (?P<state>on|off))?(?: in (?:the )?(?P<where>{names}))?(?: (?P<end>on|off))?",
        rest,
    )
    if not target or (target["room"] and target["where"]):
        if special or timing or verb in ("keep", "leave", "hold"):
            raise ValueError(
                "Name one room and say how long to keep the lights on or off."
            )
        return None
    room = targets.get(target["room"] or target["where"], local)
    if room not in rooms:
        raise ValueError("Name a room with automatic lights.")
    if verb.startswith(("how", "when")):
        return room, "status", None
    if verb in ("cancel", "clear", "resume") and not timing:
        return room, "auto", None
    if verb == "extend" and timing and timing[2] in ("by", "for"):
        return room, "extend", duration(timing[3])
    states = [s for s in (prefix and prefix[1], target["state"], target["end"]) if s]
    if len(states) != 1 or special:
        if ordinary:
            return None
        raise ValueError("Say keep the lights on or off and a duration.")
    deadline = None
    if timing and timing[3] not in ("cancelled", "canceled", "i cancel"):
        if timing[2] == "for":
            deadline = now.timestamp() + duration(timing[3])
        elif timing[2] in ("until", "till"):
            deadline = until(timing[3], now)
        else:
            raise ValueError("Say for a duration or until a time.")
    return room, ("power_" if ordinary else "") + states[0], deadline


class LightHolds:
    def __init__(self, runtime, rooms):
        for room, cfg in rooms.items():
            if not re.fullmatch(r"[a-z0-9_]+", room) or any(
                not re.fullmatch(domain + r"\.[a-z0-9_]+", cfg.get(key, ""))
                for key, domain in [
                    ("light", "light"),
                    ("automation", "automation"),
                    ("occupancy", "binary_sensor"),
                    ("helper", "input_(?:boolean|select)"),
                ]
            ):
                raise ValueError("Invalid lighting hold configuration")
        self.runtime = runtime
        self.hass = runtime.hass
        self.rooms = rooms
        self.store = Store(self.hass, 1, "echo_experience.light_holds")
        self.active = {}
        self.pending = {}
        self.lock = asyncio.Lock()
        self.closed = False

    async def start(self, entry):
        self.active = {
            k: v
            for k, v in (await self.store.async_load() or {}).items()
            if k in self.rooms
        }
        for room in self.rooms:
            self.publish(room)
        entry.async_on_unload(self.close)
        entry.async_on_unload(async_at_started(self.hass, self.restore))

    @callback
    def close(self):
        self.closed = True
        for cancel in self.pending.values():
            cancel.cancel()
        for room in self.rooms:
            self.hass.states.async_remove("sensor.echo_hold_" + room)

    async def restore(self, hass):
        for room in list(self.active):
            await self.reconcile(room)

    def schedule(self, room, delay):
        if old := self.pending.pop(room, None):
            old.cancel()
        if delay is not None and not self.closed:
            self.pending[room] = self.hass.loop.call_later(
                max(0, delay), lambda: self.hass.async_create_task(self.reconcile(room))
            )

    def publish(self, room):
        item = self.active.get(room, {})
        self.hass.states.async_set(
            "sensor.echo_hold_" + room,
            item.get("mode", "auto"),
            {
                "until": item.get("until"),
                "friendly_name": room.replace("_", " ").title() + " lighting hold",
            },
        )

    async def call(self, entity, service, context=None, *, blocking=True, **kwargs):
        await self.hass.services.async_call(
            entity.split(".")[0],
            service,
            dict(entity_id=entity, **kwargs),
            blocking=blocking,
            context=context,
        )

    def state(self, entity):
        state = self.hass.states.get(entity)
        return state.state if state else "unavailable"

    async def reconcile(self, room):
        async with self.lock:
            item = self.active.get(room)
            if self.closed or not item:
                return
            try:
                end = item["until"]
                if end and end <= time.time():
                    await self.resume(room, None)
                else:
                    light = self.rooms[room]["light"]
                    if self.state(light) not in ("on", "off"):
                        raise ValueError("Light unavailable")
                    if self.state(light) != item["mode"]:
                        await self.call(light, "turn_" + item["mode"])
                    self.schedule(room, end - time.time() if end else None)
            except Exception:
                _LOGGER.exception("Retrying lighting hold for %s", room)
                self.schedule(room, 15)

    async def save(self, room, item):
        updated = dict(self.active)
        if item:
            updated[room] = item
        else:
            updated.pop(room, None)
        await self.store.async_save(updated)
        self.active = updated
        self.publish(room)
        self.schedule(
            room, item["until"] - time.time() if item and item["until"] else None
        )

    async def resume(self, room, context, *, here=False):
        """Hand the room back to its automation. here: somebody in it asked, whatever its occupancy sensor says, so it
        gets its scene as it does for "turn on the lights" and is not found empty and switched off."""
        cfg = self.rooms[room]
        if self.state(cfg["automation"]) != "on" or self.state(
            cfg["occupancy"]
        ) not in ("on", "off"):
            raise ValueError("Room automation or occupancy is unavailable.")
        helper = cfg["helper"]
        if self.state(helper) in ("unknown", "unavailable") or self.state(
            cfg["light"]
        ) not in ("on", "off"):
            raise ValueError("Room lighting controls are unavailable.")
        if helper.startswith("input_boolean.") and self.state(helper) == "on":
            await self.call(helper, "turn_off", context)
        if helper.startswith("input_select.") and self.state(helper) != "on":
            await self.call(helper, "select_option", context, option="on")
        if room == "kitchen" and self.state("timer.kitchen_lights_vacancy") == "active":
            await self.call("timer.kitchen_lights_vacancy", "cancel", context)
        previous = self.active.get(room)
        await self.save(room, None)
        try:
            await self.call(
                cfg["automation"],
                "trigger",
                context,
                skip_condition=False,
                # Asked for in the room, an automation can go on into its vacancy delay: not waited for.
                blocking=not here,
                variables={"echo_resume": True}
                | ({"echo_lights": {"entity_id": cfg["light"], "action": "on"}} if here else {}),
            )
        except Exception:
            await self.save(room, previous)
            raise
        if room == "kitchen" and previous and previous["mode"] == "on":
            stamp = self.kitchen_snapshot()
            if stamp:
                self.pending[room] = self.hass.loop.call_later(
                    4, lambda: self.hass.async_create_task(self.check_vacancy(stamp))
                )

    def kitchen_snapshot(self):
        cfg = self.rooms["kitchen"]
        expected = {
            cfg["automation"]: "on",
            cfg["occupancy"]: "off",
            cfg["helper"]: "off",
            "timer.kitchen_lights_vacancy": "idle",
            "input_boolean.holiday_mode": "off",
        }
        if any(self.state(k) != v for k, v in expected.items()):
            return None
        return tuple(
            self.hass.states.get(k).last_updated
            for k in (*expected, "input_select.kitchen_diner_lights_mode")
            if self.hass.states.get(k)
        )

    async def check_vacancy(self, stamp):
        # A late Zigbee group report can reverse the initial off acknowledgement.
        async with self.lock:
            if (
                self.closed
                or "kitchen" in self.active
                or stamp != self.kitchen_snapshot()
            ):
                return
            cfg = self.rooms["kitchen"]
            if self.state(cfg["light"]) == "on":
                await self.call(cfg["automation"], "trigger", skip_condition=False)

    def describe(self, room):
        name = room.replace("_", " ").title()
        item = self.active.get(room)
        if not item:
            helper = self.rooms[room]["helper"]
            blocked = self.state(helper) == (
                "off" if helper.startswith("input_select.") else "on"
            )
            if (
                room == "kitchen"
                and self.state("input_select.kitchen_diner_lights_mode") == "off"
            ):
                blocked = True
            return (
                f"{name} lights are held off until turned on."
                if blocked
                else f"{name} lights are automatic."
            )
        mode = item["mode"]
        if not item["until"]:
            return f"{name} lights are staying {mode} until cancelled."
        end = datetime.fromtimestamp(item["until"], dt.DEFAULT_TIME_ZONE)
        stamp = end.strftime(
            "%H:%M" if end.date() == dt.now().date() else "%A at %H:%M"
        )
        remaining = math.ceil(item["until"] - time.time())
        if remaining <= 0:
            return f"{name} lighting is waiting to resume automatic control."
        if remaining < 60:
            return f"{name} lights are staying {mode} for {remaining} more second{'s' if remaining != 1 else ''}."
        mins = math.ceil(remaining / 60)
        return f"{name} lights are staying {mode} until {stamp}, {mins} minute{'s' if mins != 1 else ''} remaining."

    async def run(self, room, op, end, context, *, here=False):
        if room not in self.rooms or op not in (
            "status",
            "auto",
            "reset",
            "on",
            "off",
            "extend",
            "power_on",
            "power_off",
        ):
            raise ValueError("Choose a room and a lighting action.")
        cfg = self.rooms[room]
        if context and context.user_id:
            user = await self.hass.auth.async_get_user(context.user_id)
            policy = POLICY_READ if op == "status" else POLICY_CONTROL
            if not user or any(
                not user.permissions.check_entity(cfg[k], policy)
                for k in ("light", "automation", "helper")
            ):
                raise ValueError("No permission for this room.")
        async with self.lock:
            if self.closed:
                raise ValueError("Lighting controls are reloading.")
            current = self.active.get(room)
            if op == "status":
                return self.describe(room)
            if op == "auto":
                await self.resume(room, context)
                return self.describe(room)
            if op == "reset":
                await self.resume(room, context, here=here)
                name = "Lights" if here else f"{room.replace('_', ' ').capitalize()} lights"
                return f"{name} back to normal."
            if op == "power_on":
                await self.resume(room, context)
                await self.call(cfg["light"], "turn_on", context)
                return room.replace("_", " ").title() + " lights on."
            if op == "power_off":
                op = "off"
                end = None
            extend = op == "extend"
            if extend:
                if (
                    not current
                    or not current["until"]
                    or current["until"] <= time.time()
                ):
                    raise ValueError("There is no timed lighting override to extend.")
                if not end or end <= 0:
                    raise ValueError("Say how long to extend the override.")
                end += current["until"]
                op = current["mode"]
            if end is not None and not 0 < end - time.time() <= 31536000:
                raise ValueError("Choose a future time within a year.")
            light = cfg["light"]
            if (
                self.state(light) not in ("on", "off")
                or self.state(cfg["automation"]) != "on"
            ):
                raise ValueError("The room lights or automation are unavailable.")
            await self.save(room, {"mode": op, "until": end})
            try:
                if not extend and self.state(light) != op:
                    await self.call(light, "turn_" + op, context)
            except Exception:
                await self.save(room, current)
                raise
            return self.describe(room)

    async def replace_for_power(self, entity):
        async with self.lock:
            for room in list(self.active):
                if self.rooms[room]["light"] == entity:
                    await self.save(room, None)

    async def voice(self, user_input):
        """Echo Home's pre-model hook. Existing lighting holds have priority."""
        answer = await self._hold_voice(user_input)
        if answer is None and hasattr(self.runtime, "pilot_for") and user_input.device_id:
            try:
                profile = self.runtime.profile_for_device(user_input.device_id)
                pilot = self.runtime.pilot_for(profile)
            except Exception:
                return None
            if profile and unsure_power(user_input.text):
                # The model's tools refuse these words; it could only say "The action failed."
                return REPLY_NOT_HEARD
            if profile and profile.get("music_player"):
                speech = await self._volume(profile, user_input)
                if speech is not None:
                    return speech
            if pilot and pilot.enabled:
                # A room that answers for itself has had no relay to take a misheard wake word off a question.
                text = strip_wake_word(user_input.text, WAKE_WORDS)
                if text != user_input.text:
                    user_input = copy.copy(user_input)
                    user_input.text = text
                return brief.reply(await pilot.respond(user_input))
        return answer

    async def _volume(self, profile, user_input):
        """Louder, quieter or a level, done here as the relay does it for its rooms."""
        runtime = self.runtime
        try:
            runtime.voice_area(profile, user_input.device_id, require_area=False)
        except ValueError:
            return None
        speech = await room_volume(
            runtime,
            profile,
            strip_wake_word(user_input.text, WAKE_WORDS),
            user_input.context,
        )
        if speech == "":
            if ducking := getattr(runtime, "ducking", None):
                ducking.turn_over(satellites(profile))
            return brief.Silent()
        return speech

    async def _hold_voice(self, user_input):
        runtime = self.runtime
        origin = user_input.device_id
        if not origin:
            return None
        try:
            p = runtime.profile_for_device(origin)
            if not p:
                return None
            parsed = parse(user_input.text, p.get("area_id"), self.rooms, dt.now())
            if parsed:
                room, op, _ = parsed
                if op.startswith("power_") and (
                    room in runtime.lighting_rules or room not in self.active
                ):
                    return None
                runtime.voice_area(p, origin, require_area=False)
                return await self.run(*parsed, user_input.context, here=room == p.get("area_id"))
        except ValueError as err:
            return str(err)
        except Exception:
            _LOGGER.exception("Could not apply lighting hold")
            return "I could not change the lighting override."
        return None
