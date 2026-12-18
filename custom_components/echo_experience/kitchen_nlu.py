"""Opt-in kitchen handling at Echo Home's existing pre-model hook."""

import asyncio
import logging
import math
import re
import time

import voluptuous as vol
from homeassistant.auth.permissions.const import POLICY_CONTROL, POLICY_READ
from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.util import dt

from . import core, power

_LOGGER = logging.getLogger(__name__)
DOMAIN = "echo_experience"
SERVICE = "set_kitchen_nlu"
LIGHT = r"(?:kitchen lights|lights(?: here| in here| in the kitchen)?)"
UNITS = "|".join(
    re.escape(u)
    for u in sorted(
        set(core.UNITS) | set(core.ALIASES) | set(core.ASSUMED), key=len, reverse=True
    )
)
MEASURE = re.compile(
    rf"(?:convert |what(?:'s| is) )?(-?\d+(?:\.\d+)?|[a-z]+(?: [a-z]+)?)\s*"
    rf"(?:degrees? )?({UNITS}) (?:to|in|into) (?:degrees? )?({UNITS})"
)
HOW_MANY = re.compile(
    rf"how many ({UNITS}) (?:are there )?in (a|an|\d+(?:\.\d+)?) ({UNITS})"
)
PV = tuple(f"sensor.alphaess_pv{i}_power" for i in range(1, 5))


def amount(text):
    if text in ("a", "an"):
        return "1"
    if re.fullmatch(r"-?\d+(?:\.\d+)?", text):
        return text
    if not all(w in core.NUMBER_ONES or w in core.NUMBER_TENS for w in text.split()):
        raise ValueError
    tokens = core.timer_words(text)
    if len(tokens) != 1 or not tokens[0].isdigit():
        raise ValueError
    return tokens[0]


def recognize(text):
    """Only complete, unambiguous utterances from the shadow grammar."""
    if not text or len(text) > 180:
        return None
    words = " ".join(text.casefold().replace("\u2019", "'").strip(" .!?").split())
    words = re.sub(
        r"^(?:alexa[, ]+)?(?:(?:could|can|would) you )?(?:please )?", "", words
    )
    words = words.removesuffix(" please")
    if words in ("what time is it", "what's the time", "what is the time"):
        return "clock", None
    if words in ("what room am i in", "which room am i in"):
        return "room.identify", None
    if re.fullmatch(rf"are (?:the )?{LIGHT} (?:on|off)", words):
        return "device.status", None
    if re.fullmatch(
        r"(?:what's|what is) (?:the )?(?:kitchen temperature|temperature(?: in (?:here|the kitchen))?)|how (?:warm|cold|hot) is it (?:in here|in the kitchen)",
        words,
    ):
        return "temperature.room", None
    if words in (
        "how much solar power are we generating",
        "how much solar are we generating",
        "what's our solar production",
        "how much power are the solar panels producing",
    ):
        return "energy.solar", None
    if words in ("how much electricity are we using", "how much power are we using"):
        return "energy.load", None
    if m := MEASURE.fullmatch(words):
        value, source, target = m.groups()
        return "unit.convert", core.convert(amount(value), source, target, said=text)
    if m := HOW_MANY.fullmatch(words):
        target, value, source = m.groups()
        return "unit.convert", core.convert(amount(value), source, target, said=text)
    if re.fullmatch(
        rf"(?:turn|switch|put) (?:(?:on|off) (?:the )?{LIGHT}|(?:the )?{LIGHT} (?:on|off))",
        words,
    ):
        return "light.power", power.command(words)[0]
    if words in (
        "how long is left on the timer",
        "how much time is left on the timer",
        "how long left on the timer",
        "how long is left on my timer",
    ):
        return "timer.status", None
    m = re.fullmatch(
        r"(?:set|start) (?:a |an )?(?:timer for )?(\d{1,5}|[a-z]+(?: [a-z]+)?)[ -](seconds?|minutes?|hours?)( timer)?",
        words,
    )
    if m and ("timer for " in words) != bool(m[3]):
        seconds = int(amount(m[1])) * core.TIMER_UNITS[m[2]]
        if 1 <= seconds <= 86400:
            return "timer.start", seconds
    return None


def duration(seconds):
    hours, left = divmod(seconds, 3600)
    minutes, secs = divmod(left, 60)
    return " ".join(
        f"{n} {unit}" + ("s" if n != 1 else "")
        for n, unit in ((hours, "hour"), (minutes, "minute"), (secs, "second"))
        if n
    )


class KitchenPilot:
    def __init__(self, runtime):
        self.runtime = runtime
        self.enabled = False
        self.counts = {"direct": 0, "fallback": 0, "failed": 0}
        self.last = None
        self.timer_lock = asyncio.Lock()

    @staticmethod
    def owns(profile):
        return (
            profile.get("id") == "echo_show_8" and profile.get("area_id") == "kitchen"
        )

    def register(self, entry):
        hass = self.runtime.hass

        async def toggle(call):
            self.enabled = call.data["enabled"] is True

        async_register_admin_service(
            hass,
            DOMAIN,
            SERVICE,
            toggle,
            schema=vol.Schema({vol.Required("enabled"): bool}),
        )
        entry.async_on_unload(lambda: hass.services.async_remove(DOMAIN, SERVICE))

    def status(self):
        return {
            "enabled": self.enabled,
            "counts": self.counts.copy(),
            "last": self.last,
        }

    def record(self, route, intent, start):
        self.counts[route] += 1
        self.last = {
            "route": route,
            "intent": intent,
            "ms": round((time.monotonic() - start) * 1000, 2),
        }

    async def respond(self, request):
        """None continues the same Echo Home turn. Never delegate an attempted write."""
        runtime = self.runtime
        origin = request.device_id
        if not self.enabled or not origin:
            return None
        start = time.monotonic()
        kind = "unrecognized"
        try:
            p = runtime.profile_for_device(origin)
            if not p or not self.owns(p) or runtime.voice_area(p, origin) != "kitchen":
                return None
            ident = core.match_identity(p, device_id=origin)
            satellite = (
                ident["satellite"] if ident else runtime.relay_control(p, origin)
            )
            if not satellite:
                return None
        except Exception:
            return None

        attempted = False
        try:
            proposal = recognize(request.text)
            if proposal:
                kind, value = proposal
                user_id = request.context.user_id
                user = (
                    await runtime.hass.auth.async_get_user(user_id) if user_id else None
                )
                if user_id and (
                    not user
                    or not user.permissions.check_entity(satellite, POLICY_CONTROL)
                ):
                    raise ValueError
                if not self.enabled or runtime.voice_area(p, origin) != "kitchen":
                    raise ValueError
                if kind == "light.power":
                    route = runtime.assist_route(
                        p, origin, request.text, requested="kitchen"
                    )
                    if (
                        route.area != "kitchen"
                        or route.action != value
                        or not route.override
                        or route.entity != p.get("room_light")
                    ):
                        raise ValueError
                    attempted = True
                    result = await runtime.assist_power(
                        p,
                        {"room": "kitchen"},
                        request.context,
                        origin,
                        pilot_route=route,
                        utterance=request.text,
                    )
                    if result.get("status") != "request_accepted":
                        raise ValueError
                    answer = "OK."
                elif kind == "timer.start":
                    async with self.timer_lock:
                        target = runtime.timer_identity(p, origin)
                        manager = runtime.timer_manager()
                        if (
                            not self.enabled
                            or runtime.voice_area(p, origin) != "kitchen"
                            or not manager
                            or not manager.is_timer_device(origin)
                            or runtime.timers(p)
                            or runtime.ringing_timers(p)
                            or not target
                            or target["device_id"] != origin
                            or (
                                user
                                and not user.permissions.check_entity(
                                    target["satellite"], POLICY_CONTROL
                                )
                            )
                        ):
                            raise ValueError
                        attempted = True
                        result = await runtime.execute(
                            p,
                            "timer",
                            {"operation": "start", "seconds": value},
                            request.context,
                            origin,
                        )
                        if result.get("status") != "completed":
                            raise ValueError
                        answer = f"Timer set for {duration(value)}."
                else:
                    answer = self.read(p, kind, value, user)
                if answer:
                    self.record("direct", kind, start)
                    return answer
        except Exception as err:
            if attempted:
                self.record("failed", kind, start)
                _LOGGER.warning(
                    "Kitchen NLU could not confirm %s (%s)", kind, type(err).__name__
                )
                return "I couldn't confirm that. Please check before trying again."
            _LOGGER.debug("Kitchen NLU deferred %s (%s)", kind, type(err).__name__)
        self.record("fallback", kind, start)
        return None

    def read(self, profile, kind, value, user):
        runtime = self.runtime
        hass = runtime.hass

        def state(entity):
            if not async_should_expose(hass, "conversation", entity) or (
                user and not user.permissions.check_entity(entity, POLICY_READ)
            ):
                raise ValueError
            item = hass.states.get(entity)
            if not item or item.state in ("unknown", "unavailable", ""):
                raise ValueError
            return item

        if kind == "clock":
            return dt.now().strftime("It's %I:%M %p.").replace("It's 0", "It's ")
        if kind == "room.identify":
            return "You're in the kitchen."
        if kind == "unit.convert":
            note = value.get("note", "").removesuffix(" Say which one in the answer.")
            return (value["equation"] + ". " + note).strip()
        if kind == "device.status":
            light = runtime.resolve_light("kitchen", profile["room_light"])
            status = state(light).state
            if status in ("on", "off"):
                return f"The kitchen lights are {status}."
        if kind == "temperature.room":
            attrs = state("climate.kitchen").attributes
            temp = float(attrs["current_temperature"])
            if attrs["temperature_unit"] == "\u00b0C" and math.isfinite(temp):
                return f"The kitchen is {temp:g} degrees Celsius."
        if kind in ("energy.solar", "energy.load"):
            solar = kind == "energy.solar"
            total = 0
            for entity in PV if solar else ("sensor.alphaess_house_load_local",):
                item = state(entity)
                watts = float(item.state)
                if (
                    item.attributes.get("unit_of_measurement") != "W"
                    or not math.isfinite(watts)
                    or watts < 0
                ):
                    return None
                total += watts
            subject = "Solar panels are generating" if solar else "The house is using"
            return f"{subject} {total:.0f} watts."
        if (
            kind == "timer.status"
            and runtime.timer_manager()
            and not runtime.ringing_timers(profile)
        ):
            timers = runtime.timers(profile)
            if (
                len(timers) == 1
                and timers[0]["is_active"]
                and timers[0]["seconds_left"] >= 1
            ):
                return f"There's {duration(int(timers[0]['seconds_left']))} left."
        return None
