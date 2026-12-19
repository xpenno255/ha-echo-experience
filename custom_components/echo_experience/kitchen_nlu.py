"""Room-scoped local handling at Echo Home's existing pre-model hook."""

import asyncio
import logging
import math
import re
import time
from datetime import timedelta

import voluptuous as vol
from homeassistant.auth.permissions.const import POLICY_CONTROL, POLICY_READ
from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.storage import Store
from homeassistant.util import dt

from . import arithmetic, core, power
from .kitchen_telemetry import KitchenTelemetry, MusicTiming
from .radio import radio_query, resolve_radio, start_radio

_LOGGER = logging.getLogger(__name__)
DOMAIN = "echo_experience"
SERVICE = "set_kitchen_nlu"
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
LOAD = "sensor.alphaess_house_load_local"
GRID = "sensor.alphaess_power_grid"
BATTERY = "sensor.alphaess_power_battery"
CHARGE = "sensor.alphaess_soc_battery"
KITCHEN = "sensor.kitchen_current_temperature"
OUTSIDE = "sensor.met_office_weoley_castle_temperature"
FEELS = "sensor.accuweather_home_realfeel_temperature"
READINGS = frozenset((LOAD, GRID, BATTERY, CHARGE, KITCHEN, OUTSIDE, FEELS, *PV))
WHAT = r"(?:what is|what's|tell me) (?:the )?"
TIMER = r"(?:the |my )?timer"
REPEAT_WINDOW = 120
ROOMS = r"living room|bedroom(?: 2| two)?|study|hall|studio|utility"
SPAN = re.compile(r"(\d{1,5}|[a-z]+(?:[ -][a-z]+)?)[ -](hours?|minutes?|seconds?)\b")


class Defer(ValueError):
    """A fixed reason safe for telemetry."""


def span_seconds(text):
    total, previous = 0, 86400
    while text:
        m = SPAN.match(text)
        if not m:
            raise Defer("invalid_duration")
        unit = core.TIMER_UNITS[m[2]]
        if unit >= previous:
            raise Defer("invalid_duration")
        try:
            count = int(amount(m[1].replace("-", " ")))
        except ValueError as err:
            raise Defer("invalid_duration") from err
        total += count * unit
        previous = unit
        text = text[m.end() :]
        if text:
            if not text.startswith(" ") or text == " and":
                raise Defer("invalid_duration")
            text = text[1:].removeprefix("and ")
    if not 1 <= total <= 86400:
        raise Defer("invalid_duration")
    return total


def timer_request(words):
    if re.fullmatch(rf"restart {TIMER}|set (?:it|{TIMER}) again", words):
        return "timer.repeat", None
    if "timer" not in words and (
        m := re.fullmatch(r"(?:add|give me) another (.+)", words)
    ):
        return "timer.more", span_seconds(m[1])
    if re.fullmatch(
        rf"how (?:long|much time) (?:is )?(?:left|remaining) (?:on|for) {TIMER}|how long until {TIMER} (?:ends|finishes)",
        words,
    ):
        return "timer.status", None
    if m := re.fullmatch(rf"(cancel|stop|pause|resume|unpause) {TIMER}", words):
        op = {"stop": "cancel", "unpause": "resume"}.get(m[1], m[1])
        return "timer." + op, None
    if m := re.fullmatch(
        rf"add (?:another )?(.+?) (?:to|on) {TIMER}|extend {TIMER} by (.+)", words
    ):
        return "timer.add", span_seconds(m[1] or m[2])
    if m := re.fullmatch(
        r"(?:set|start) (?:a |an )?(?:timer for (.+)|(.+) timer(?: up)?)", words
    ):
        return "timer.start", span_seconds(m[1] or m[2])
    return None


WEATHER = {
    "forecast": r"(?:(?:what's|what is|how's|how is) (?:the )?(?:weather|forecast|weather forecast)(?: like)?|tell me the forecast)",
    "rain": r"(?:is it going to rain|will it rain|what(?:'s| is) the chance of rain)",
    "high": r"what(?:'s| is) the (?:high|highest temperature|maximum temperature)",
}


def daily_answer(forecast, focus, day):
    """Use only a dated row for the requested local calendar day."""
    wanted = dt.now().date() + timedelta(days=int(day == "tomorrow"))
    for row in forecast["daily"]:
        stamp = dt.parse_datetime(row.get("datetime", ""))
        if stamp and dt.as_local(stamp).date() == wanted:
            break
    else:
        raise Defer("unavailable")
    if focus == "rain":
        chance = float(row["precipitation_probability"])
        if not 0 <= chance <= 100:
            raise Defer("invalid_reading")
        return f"There's a {chance:g} percent chance of precipitation {day}."
    high = float(row["temperature"])
    if forecast["temperature_unit"] != "\u00b0C" or not math.isfinite(high):
        raise Defer("invalid_reading")
    if focus == "high":
        return f"The forecast high {day} is {high:g} degrees Celsius."
    condition = (
        row["condition"].replace("-", " ").replace("partlycloudy", "partly cloudy")
    )
    if not re.fullmatch(r"[a-z ]{1,32}", condition) or condition in (
        "unknown",
        "unavailable",
    ):
        raise Defer("unavailable")
    return f"{day.capitalize()} looks {condition}, with a high of {high:g} degrees Celsius."


HOUSEHOLD = {
    "temperature.outside": rf"{WHAT}(?:current )?(?:outside temperature|outdoor temperature|temperature outside)|how (?:warm|cold|hot) is it outside",
    "temperature.feels_like": rf"{WHAT}(?:real ?feel|real field|feels? like|apparent) temperature(?: outside)?|what does it feel like outside|what's it feel like outside",
    "battery.status": (
        rf"{WHAT}(?:current )?(?:home |house )?battery (?:charge|level|percentage|state of charge)"
        rf"|{WHAT}(?:current )?(?:charge|level) of the home battery"
        r"|how (?:full|charged) is (?:the |our )(?:home |house )?battery"
        r"|how much charge is (?:left )?in the (?:home )?battery|how much (?:home )?battery is left"
    ),
    "energy.battery": r"is (?:the |our )(?:home |house )?battery (?:charging|discharging)|are we running off the battery|how much power is the (?:home )?battery supplying",
    "energy.grid": r"are we (?:importing or exporting|importing|exporting)(?: electricity| power)?|how much (?:power|electricity) are we (?:importing|exporting)(?: (?:from|to) the grid)?|what(?:'s| is) the grid power",
    "energy.solar": r"(?:what's|what is) (?:the |our )?(?:solar output|solar production|solar generation)|how much (?:solar|solar power|electricity|power) are (?:we|the solar panels) (?:producing|generating)",
    "energy.load": r"how much (?:power|electricity|energy) (?:is the house|are we) using(?: right now)?|what(?:'s| is) (?:the house load|our power usage)",
}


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


def recognize(text, room="kitchen"):
    """Only complete, unambiguous utterances from the shadow grammar."""
    if not text or len(text) > 180:
        return None
    words = " ".join(text.casefold().replace("\u2019", "'").rstrip(" .!?").split())
    words = re.sub(
        r"^(?:alexa[, ]+)?(?:(?:could|can|would) you )?(?:please )?", "", words
    )
    words = words.removesuffix(" please")
    if station := radio_query(words):
        return "radio.play", station
    if words in ("what time is it", "what's the time", "what is the time"):
        return "clock", None
    if words in ("what room am i in", "which room am i in"):
        return "room.identify", None
    local = re.escape(room)
    light = rf"(?:{local} lights|lights(?: here| in here| in this room| in (?:the )?{local})?)"
    if re.fullmatch(rf"are (?:the )?{light} (?:on|off)", words):
        return "device.status", None
    for focus, pattern in WEATHER.items():
        if m := re.fullmatch(rf"{pattern}(?: (?:for )?(today|tomorrow))?", words):
            return "weather." + focus, m[1] or "today"
    if m := re.fullmatch(
        rf"{WHAT}(?:current )?(kitchen|{ROOMS}) temperature|(?:{WHAT}(?:current )?temperature|how (?:warm|hot|cold) is it) in (?:the )?(kitchen|{ROOMS})",
        words,
    ):
        target = (m[1] or m[2]).replace(" two", " 2")
        if target == room:
            return "temperature.room", None
        return "temperature.other", target
    if re.fullmatch(
        rf"{WHAT}(?:current )?temperature(?: in (?:here|this room))?|how (?:warm|cold|hot) is it (?:in here|in this room)",
        words,
    ):
        return "temperature.room", None
    for kind, pattern in HOUSEHOLD.items():
        if re.fullmatch(pattern, words):
            return kind, None
    if result := arithmetic.answer(words):
        return "arithmetic", result
    if m := MEASURE.fullmatch(words):
        value, source, target = m.groups()
        return "unit.convert", core.convert(amount(value), source, target, said=text)
    if m := HOW_MANY.fullmatch(words):
        target, value, source = m.groups()
        return "unit.convert", core.convert(amount(value), source, target, said=text)
    if re.fullmatch(
        rf"(?:turn|switch|put) (?:(?:on|off) (?:the )?{light}|(?:the )?{light} (?:on|off))",
        words,
    ):
        return "light.power", power.command(words)[0]
    return timer_request(words)


def duration(seconds):
    hours, left = divmod(seconds, 3600)
    minutes, secs = divmod(left, 60)
    return " ".join(
        f"{n} {unit}" + ("s" if n != 1 else "")
        for n, unit in ((hours, "hour"), (minutes, "minute"), (secs, "second"))
        if n
    )


async def setup_rooms(runtime, entry):
    """Persist only the administrator's routing preferences, never voice history."""
    store = Store(runtime.hass, 1, "echo_experience.nlu")
    lock = asyncio.Lock()

    def apply(settings):
        for area, pilot in runtime.pilots.items():
            if settings.get("enabled") is True:
                if not pilot.enabled:
                    pilot.archive_after = dt.utcnow()
                pilot.enabled = True
                pilot.household_readings = (
                    area == "kitchen"
                    and settings.get("kitchen_household_readings") is True
                )
            else:
                pilot.disable()

    async def toggle(call):
        async with lock:
            settings = dict(call.data)
            await store.async_save(settings)
            apply(settings)

    try:
        settings = await store.async_load()
    except Exception as err:  # Leave Echo Home available if storage cannot load.
        _LOGGER.warning("Leaving room NLU disabled (%s)", type(err).__name__)
        settings = None
    if isinstance(settings, dict):
        apply(settings)
    async_register_admin_service(
        runtime.hass,
        DOMAIN,
        "set_nlu",
        toggle,
        schema=vol.Schema(
            {
                vol.Required("enabled"): bool,
                vol.Optional("kitchen_household_readings", default=False): bool,
            }
        ),
    )
    entry.async_on_unload(lambda: runtime.hass.services.async_remove(DOMAIN, "set_nlu"))
    for pilot in runtime.pilots.values():
        if pilot is not runtime.pilot:
            entry.async_on_unload(pilot.disable)


class RoomPilot:
    def __init__(self, runtime, area="kitchen"):
        self.runtime = runtime
        self.area = area
        self.room = area.replace("_", " ")
        self.enabled = False
        self.counts = {"direct": 0, "fallback": 0, "failed": 0}
        self.last = None
        self.timer_lock = asyncio.Lock()
        self.archive_after = dt.utcnow()
        self.finished = None
        self.household_readings = False
        self.telemetry = KitchenTelemetry()
        self.radio_task = None

    def owns(self, profile):
        if not profile or profile.get("area_id") != self.area:
            return False
        if self.area == "kitchen":
            return profile.get("id") == "echo_show_8"
        return (
            self.area in self.runtime.assist_areas
            and profile.get("id") != "echo_show_8"
        )

    def room_light(self, profile):
        rule = self.runtime.lighting_rules.get(self.area, {})
        pinned = profile.get("room_light")
        if pinned and rule.get("light") and pinned != rule["light"]:
            raise Defer("conflicting_lights")
        return pinned or rule.get("light")

    def register(self, entry):
        hass = self.runtime.hass

        async def toggle(call):
            if call.data["enabled"] is True:
                self.enabled = True
                self.household_readings = call.data.get("household_readings") is True
            else:
                self.disable()

        async_register_admin_service(
            hass,
            DOMAIN,
            SERVICE,
            toggle,
            schema=vol.Schema(
                {
                    vol.Required("enabled"): bool,
                    vol.Optional("household_readings"): bool,
                }
            ),
        )
        entry.async_on_unload(lambda: hass.services.async_remove(DOMAIN, SERVICE))
        entry.async_on_unload(self.disable)

    def disable(self):
        self.enabled = self.household_readings = False
        if self.radio_task:
            self.radio_task.cancel()
            self.radio_task = None
        self.finished = None
        self.telemetry.close()

    def status(self):
        return {
            "area": self.area,
            "enabled": self.enabled,
            "household_readings": self.household_readings,
            "counts": self.counts.copy(),
            "last": dict(self.last) if self.last else None,
        }

    def record(self, route, intent, start, reason, dispatch=None):
        self.counts[route] += 1
        row = self.telemetry.record(
            self.runtime.hass, route, intent, start, reason, dispatch
        )
        self.last = {field: row[field] for field in ("route", "intent", "ms")}
        return row

    def timer_event(self, profile, owner, event):
        if not self.enabled or not self.owns(profile):
            return
        kind = event.get("event_type")
        if kind in ("started", "cancelled", "canceled"):
            self.finished = None
        if kind != "finished":
            return
        self.finished = None
        if not event.get("timer_id") or len(self.runtime.ringing_timers(profile)) != 1:
            return
        if any(t["id"] != event["timer_id"] for t in self.runtime.timers(profile)):
            return
        try:
            seconds = int(event.get("total_seconds"))
        except (ValueError, TypeError, OverflowError):
            return
        if 1 <= seconds <= 86400:
            self.finished = (owner, seconds, time.monotonic())

    def recent_seconds(self, origin):
        if self.finished:
            owner, seconds, when = self.finished
            if owner == origin and 0 <= time.monotonic() - when <= REPEAT_WINDOW:
                return seconds
        return None

    def consume_repeat(self, profile, origin, seconds):
        if (
            not self.enabled
            or not self.owns(profile)
            or not self.timer_lock.locked()
            or self.recent_seconds(origin) != seconds
            or self.runtime.timers(profile)
            or self.runtime.ringing_timers(profile)
        ):
            return False
        self.finished = None
        return True

    def check_dot_alarm(self, origin):
        hass = self.runtime.hass
        alarms = [
            e.entity_id
            for e in er.async_entries_for_device(er.async_get(hass), origin)
            if e.domain == "binary_sensor"
            and not e.disabled_by
            and e.entity_id.endswith("_timer_ringing")
        ]
        if len(alarms) != 1 or not hass.states.is_state(alarms[0], "off"):
            raise Defer("alarm_unconfirmed")

    def dot_finish(self, manager, origin):
        """Dots have no Kiosk dismissal events. Require a single recent finish."""
        self.finished = None
        entity = manager.list_for(origin)
        if entity is None:
            return
        now = dt.utcnow()
        recent = []
        for item in entity.timers:
            if item.status not in ("finished", "cancelled") or not item.ended_at:
                return
            age = (now - item.ended_at).total_seconds()
            if age < 0:
                return
            if item.ended_at > self.archive_after and age <= REPEAT_WINDOW:
                recent.append((item, age))
        if len(recent) == 1:
            item, age = recent[0]
            seconds = item.total_duration.total_seconds()
            if (
                item.status == "finished"
                and seconds.is_integer()
                and 1 <= seconds <= 86400
            ):
                self.finished = (origin, int(seconds), time.monotonic() - age)

    def prepare_timer(self, p, origin, op, seconds, user):
        runtime = self.runtime
        manager = runtime.timer_manager()
        target = runtime.timer_identity(p, origin)
        if (
            not self.enabled
            or not self.owns(p)
            or runtime.voice_area(p, origin) != self.area
            or not manager
            or not manager.is_timer_device(origin)
            or not target
            or target["device_id"] != origin
        ):
            raise Defer("timer_owner")
        if user and not user.permissions.check_entity(
            target["satellite"], POLICY_CONTROL
        ):
            raise Defer("permission")
        if runtime.ringing_timers(p):
            raise Defer("ringing")
        if p.get("screenless"):
            self.check_dot_alarm(origin)
        timers = runtime.timers(p)
        if timers:
            self.finished = None
        if op == "repeat" or (op in ("add", "more") and not timers):
            if p.get("screenless") and not timers:
                self.dot_finish(manager, origin)
            previous = self.recent_seconds(origin)
            if previous is None:
                raise Defer("no_recent_timer")
            if op == "repeat":
                seconds = previous
            op = "start"
        elif op == "more":
            raise Defer("ambiguous_timer")
        if op == "start":
            if timers:
                raise Defer("existing_timer")
            return {
                "operation": "start",
                "seconds": seconds,
            }, f"Timer set for {duration(seconds)}."
        if len(timers) != 1:
            raise Defer("multiple_timers" if timers else "no_timer")
        timer = timers[0]
        owner = manager.timers.get(timer["id"])
        if not timer["id"] or not owner or owner.device_id != origin:
            raise Defer("timer_owner")
        if (
            timer["seconds_left"] <= 0
            or (op in ("pause", "add") and not timer["is_active"])
            or (op == "resume" and timer["is_active"])
        ):
            raise Defer("timer_state")
        if op == "status":
            remaining = duration(int(timer["seconds_left"]))
            if not timer["is_active"]:
                return None, f"The timer is paused with {remaining} left."
            return None, f"There's {remaining} left."
        args = {"operation": op, "timer_id": timer["id"]}
        if op == "add":
            if max(timer["total_seconds"], timer["seconds_left"]) + seconds > 86400:
                raise Defer("invalid_duration")
            args["seconds"] = seconds
            return args, f"Added {duration(seconds)}."
        return args, {
            "cancel": "Timer cancelled.",
            "pause": "Timer paused.",
            "resume": "Timer resumed.",
        }[op]

    @staticmethod
    def confirm_timer(args, result):
        """Check the returned timer snapshot before speaking a confirmation."""
        if result.get("status") != "completed":
            raise ValueError
        op = args["operation"]
        if op == "start":
            # The runtime already verifies creation against the owning device.
            return
        timer_id = args["timer_id"]
        timer = next((t for t in result["timers"] if t["id"] == timer_id), None)
        if any(t["id"] == timer_id for t in result["ringing"]):
            raise ValueError
        if op == "cancel":
            if timer is not None:
                raise ValueError
        elif (
            not timer
            or timer["is_active"] != (op != "pause")
            or op == "add"
            and result.get("added_seconds") != args["seconds"]
        ):
            raise ValueError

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
            if not self.owns(p) or runtime.voice_area(p, origin) != self.area:
                return None
            ident = core.match_identity(p, device_id=origin)
            satellite = (
                ident["satellite"] if ident else runtime.relay_control(p, origin)
            )
            if not satellite:
                return None
        except Exception:  # noqa: BLE001 - leave unresolved devices to Echo Home
            return None

        dispatch = None
        reason = "unrecognized"
        try:
            proposal = recognize(request.text, self.room)
            if proposal:
                kind, value = proposal
                reason = "missing_evidence"
                user_id = request.context.user_id
                user = (
                    await runtime.hass.auth.async_get_user(user_id) if user_id else None
                )
                if user_id and (
                    not user
                    or not user.permissions.check_entity(satellite, POLICY_CONTROL)
                ):
                    raise Defer("permission")
                if not self.enabled or runtime.voice_area(p, origin) != self.area:
                    raise ValueError
                if kind == "radio.play":
                    timing = MusicTiming(start, self.telemetry)
                    with timing.stage("total"):
                        data = await resolve_radio(self, p, request, user, value, timing)
                        if data is None:
                            raise Defer("no_unique_station")
                        if self.radio_task and not self.radio_task.done():
                            self.record("failed", kind, start, "busy")
                            return "A station is already starting."
                        dispatch = time.monotonic()
                        ok = await start_radio(self, p, request, satellite, data, timing)
                    row = self.record(
                        "direct" if ok else "failed", kind, start,
                        "action" if ok else "unconfirmed", dispatch,
                    )
                    row["music"] = [timing.fields]
                    return "OK." if ok else "I couldn't confirm that station."
                elif kind.startswith("weather."):
                    if user and not user.permissions.check_entity(
                        p["weather"], POLICY_READ
                    ):
                        raise Defer("permission")
                    weather = runtime.hass.states.get(p["weather"])
                    if not weather or weather.state in ("unknown", "unavailable"):
                        raise Defer("unavailable")
                    forecast = await runtime.forecast(p)
                    if not self.enabled or runtime.voice_area(p, origin) != self.area:
                        raise Defer("validation")
                    answer = daily_answer(forecast, kind.split(".")[1], value)
                elif kind == "light.power":
                    route = runtime.assist_route(
                        p, origin, request.text, requested=self.area
                    )
                    if (
                        route.area != self.area
                        or route.action != value
                        or not route.override
                        or route.entity != self.room_light(p)
                    ):
                        raise ValueError
                    dispatch = time.monotonic()
                    result = await runtime.assist_power(
                        p,
                        {"room": self.area},
                        request.context,
                        origin,
                        pilot_route=route,
                        utterance=request.text,
                    )
                    if result.get("status") != "request_accepted":
                        raise ValueError
                    answer = "OK."
                elif kind.startswith("timer."):
                    async with self.timer_lock:
                        args, answer = self.prepare_timer(
                            p, origin, kind.split(".")[1], value, user
                        )
                        if args is not None:
                            if p.get("screenless") and args["operation"] == "start":
                                self.archive_after = dt.utcnow()
                            repeat = kind == "timer.repeat"
                            if not repeat:
                                self.finished = None
                            if (
                                kind in ("timer.add", "timer.more")
                                and args["operation"] == "start"
                            ):
                                kind = "timer.followup"
                            dispatch = time.monotonic()
                            result = await runtime.execute(
                                p,
                                "timer",
                                args,
                                request.context,
                                origin,
                                pilot_repeat=repeat,
                            )
                            self.confirm_timer(args, result)
                else:
                    answer = self.read(p, kind, value, user)
                if answer:
                    self.record(
                        "direct",
                        kind,
                        start,
                        "action" if dispatch is not None else "answer",
                        dispatch,
                    )
                    return answer
        except Exception as err:  # noqa: BLE001 - never retry a dispatched action
            if dispatch is not None:
                self.record("failed", kind, start, "unconfirmed", dispatch)
                _LOGGER.warning(
                    "Echo NLU could not confirm %s (%s)", kind, type(err).__name__
                )
                return "I couldn't confirm that. Please check before trying again."
            _LOGGER.debug("Echo NLU deferred %s (%s)", kind, type(err).__name__)
            reason = str(err) if isinstance(err, Defer) else "validation"
        if self.enabled:
            self.record("fallback", kind, start, reason)
        return None

    def read(self, profile, kind, value, user):
        runtime = self.runtime
        hass = runtime.hass

        def state(entity):
            if user and not user.permissions.check_entity(entity, POLICY_READ):
                raise Defer("permission")
            if not (
                self.area == "kitchen"
                and self.household_readings
                and entity in READINGS
            ) and not async_should_expose(hass, "conversation", entity):
                raise Defer("not_exposed")
            item = hass.states.get(entity)
            if not item or item.state in ("unknown", "unavailable", ""):
                raise Defer("unavailable")
            return item

        def number(entity, unit):
            item = state(entity)
            if item.attributes.get("unit_of_measurement") != unit:
                raise Defer("unit")
            value = float(item.state)
            if not math.isfinite(value):
                raise Defer("invalid_reading")
            return value

        if kind == "clock":
            return dt.now().strftime("It's %I:%M %p.").replace("It's 0", "It's ")
        if kind == "room.identify":
            return f"You're in the {self.room}."
        if kind == "arithmetic":
            return value
        if kind == "unit.convert":
            note = value.get("note", "").removesuffix(" Say which one in the answer.")
            return (value["equation"] + ". " + note).strip()
        if kind == "device.status":
            light = runtime.resolve_light(self.area, self.room_light(profile))
            status = state(light).state
            if status in ("on", "off"):
                return f"The {self.room} lights are {status}."
        if kind == "temperature.room" and self.area != "kitchen":
            kind, value = "temperature.other", self.room
        if kind == "temperature.room" and self.household_readings:
            return f"The kitchen is {number(KITCHEN, '\u00b0C'):g} degrees Celsius."
        if kind == "temperature.other":
            matches = [
                item.entity_id
                for item in hass.states.async_all("climate")
                if item.attributes.get("friendly_name", "").casefold() == value
                and async_should_expose(hass, "conversation", item.entity_id)
            ]
            if len(matches) != 1:
                raise Defer("ambiguous_room" if matches else "not_exposed")
            attrs = state(matches[0]).attributes
            temp = float(attrs["current_temperature"])
            if attrs.get("temperature_unit") != "\u00b0C" or not math.isfinite(temp):
                raise Defer("invalid_reading")
            return f"The {value} is {temp:g} degrees Celsius."
        if kind == "temperature.outside":
            return f"It's {number(OUTSIDE, '\u00b0C'):g} degrees Celsius outside."
        if kind == "temperature.feels_like":
            return (
                f"It feels like {number(FEELS, '\u00b0C'):g} degrees Celsius outside."
            )
        if kind == "battery.status":
            charge = number(CHARGE, "%")
            if 0 <= charge <= 100:
                return f"The home battery is {charge:g} percent charged."
            raise Defer("invalid_reading")
        if kind == "energy.grid":
            watts = number(GRID, "W")
            if not watts:
                return "The grid flow is zero watts."
            return f"We're {'importing' if watts > 0 else 'exporting'} {abs(watts):.0f} watts."
        if kind == "energy.battery":
            watts = number(BATTERY, "W")
            if abs(watts) <= 100:
                return "The home battery is idle."
            return f"The battery is {'charging' if watts < 0 else 'discharging'} at {abs(watts):.0f} watts."
        if kind == "temperature.room":
            attrs = state("climate.kitchen").attributes
            temp = float(attrs["current_temperature"])
            if attrs["temperature_unit"] == "\u00b0C" and math.isfinite(temp):
                return f"The kitchen is {temp:g} degrees Celsius."
        if kind in ("energy.solar", "energy.load"):
            solar = kind == "energy.solar"
            total = 0
            for entity in PV if solar else (LOAD,):
                watts = number(entity, "W")
                if watts < 0:
                    raise Defer("invalid_reading")
                total += watts
            subject = "Solar panels are generating" if solar else "The house is using"
            return f"{subject} {total:.0f} watts."
        return None
