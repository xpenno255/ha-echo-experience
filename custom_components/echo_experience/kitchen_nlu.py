"""Room-scoped local handling at Echo Home's existing pre-model hook."""

from contextlib import contextmanager
from contextvars import ContextVar
import asyncio
import logging
import math
import re
import time
from collections import Counter
from datetime import timedelta

import voluptuous as vol
from homeassistant.auth.permissions.const import POLICY_CONTROL, POLICY_READ
from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.storage import Store
from homeassistant.util import dt

from . import alarms, arithmetic, assist, core, heating, lighting, local_music, power, tv
from .kitchen_telemetry import KitchenTelemetry, MusicTiming
from .offline import Offline
from .radio import player_ready, radio_query, resolve_radio, start_radio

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
# The cylinder: its current_temperature attribute, never the target (temperature) or the mode (state). The only
# hot water entity exposed to Assist, and the one Echo Home's prompt answers from.
HOT_WATER = "water_heater.dhw_controller"
READINGS = frozenset((LOAD, GRID, BATTERY, CHARGE, KITCHEN, OUTSIDE, FEELS, HOT_WATER, *PV))
WHAT = r"(?:what is|what's|tell me) (?:the )?"
TIMER = r"(?:the |my )?timer"
REPEAT_WINDOW = 120
ROOMS = r"living room|bedroom(?: 2| two)?|study|hall|studio|utility"
ROOM_NAMES = ("kitchen", "living room", "bedroom", "bedroom 2", "study", "hall", "studio", "utility")
SKIP = re.compile(r"(?:ok(?:ay)?,? )?skip(?: (?:this |the )?(?:song|track))?|(?:play (?:the )?)?next (?:song|track)")
SWITCH = r"(?:turn|switch|put) (?:(?:on|off) {0}|{0} (?:on|off))"
OWN_TV = re.compile(SWITCH.format(r"(?:the )?(?:tv|telly|television)"))
TREE = re.compile(SWITCH.format(r"(?:the )?(?:christmas|xmas)(?: tree)? lights"))
ROOM_LIGHTS = SWITCH.format(rf"(?:the )?(?:kitchen|landing|spare room|{ROOMS}) lights?")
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
    if m := re.fullmatch(rf"(cancel|delete|stop|pause|resume|unpause) {TIMER}", words):
        op = {"stop": "cancel", "delete": "cancel", "unpause": "resume"}.get(m[1], m[1])
        return "timer." + op, None
    if m := re.fullmatch(
        rf"add (?:another )?(.+?) (?:to|on) {TIMER}|extend {TIMER} by (.+)", words
    ):
        return "timer.add", span_seconds(m[1] or m[2])
    # A start may follow a spoken "okay" (as stop_route.STOP_LEAD allows before a stop); nothing else does.
    if m := re.fullmatch(
        r"(?:ok(?:ay)?[,.]? )?(?:set|start) (?:a |an )?(?:timer for (.+)|(.+) timer(?: up)?)",
        words,
    ):
        return "timer.start", span_seconds(m[1] or m[2])
    return None


WEATHER = {
    "forecast": r"(?:(?:what's|what is|how's|how is) (?:the )?(?:weather|forecast|weather forecast)(?: like)?|tell me the forecast)",
    "rain": r"(?:is it going to rain|is it (?:forecast|forecasted|expected) to rain|will it rain|what(?:'s| is) the chance of rain)",
    "high": r"what(?:'s| is) the (?:high|highest temperature|maximum temperature)",
}
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
# Day parts in local time: (days ahead, first hour, end hour). An end past 24 runs into the next morning.
DAY_PARTS = {
    "this morning": (0, 6, 12),
    "this afternoon": (0, 12, 18),
    "this evening": (0, 18, 22),
    "tonight": (0, 18, 30),
    "tomorrow morning": (1, 6, 12),
    "tomorrow afternoon": (1, 12, 18),
    "tomorrow evening": (1, 18, 22),
    "tomorrow night": (1, 18, 30),
}
WHEN = (
    r"(?: (?:for )?(?P<day>today|tomorrow)"
    rf"| (?:on |for )?(?P<weekday>{'|'.join(WEEKDAYS)})"
    rf"| (?:for )?(?P<part>{'|'.join(DAY_PARTS)}|later(?: today)?))?"
)


def weather_period(m):
    """The requested period from a WHEN match: today, tomorrow, a weekday, a day part or later."""
    if m["part"]:
        return "later" if m["part"].startswith("later") else m["part"]
    return m["weekday"] or m["day"] or "today"


def condition_text(value, hourly=False):
    condition = value.replace("-", " ").replace("partlycloudy", "partly cloudy")
    if hourly and condition == "clear night":
        condition = "clear"
    if not re.fullmatch(r"[a-z ]{1,32}", condition) or condition in (
        "unknown",
        "unavailable",
    ):
        raise Defer("unavailable")
    return condition


def daily_answer(forecast, focus, day):
    """Use only a dated row for the requested local calendar day."""
    if day in WEEKDAYS:
        today = dt.now().date()
        # A weekday names its next occurrence, today included.
        wanted = today + timedelta(days=(WEEKDAYS.index(day) - today.weekday()) % 7)
        when, subject = "on " + day.capitalize(), day.capitalize()
    else:
        wanted = dt.now().date() + timedelta(days=int(day == "tomorrow"))
        when, subject = day, day.capitalize()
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
        return f"There's a {chance:g} percent chance of precipitation {when}."
    high = float(row["temperature"])
    if forecast["temperature_unit"] != "\u00b0C" or not math.isfinite(high):
        raise Defer("invalid_reading")
    if focus == "high":
        return f"The forecast high {when} is {high:g} degrees Celsius."
    condition = condition_text(row["condition"])
    return f"{subject} looks {condition}, with a high of {high:g} degrees Celsius."


def period_window(period, now):
    """Local start and end of a day part, or of "later" (now to midnight). Only the part still to come counts."""
    midnight = dt.start_of_local_day(now)
    if period == "later":
        start, end = now, dt.start_of_local_day(now.date() + timedelta(days=1))
    else:
        days, first, last = DAY_PARTS[period]
        if period == "tonight" and now.hour < 6:
            raise Defer("ambiguous_period")  # Last night's or this coming one.
        day = dt.start_of_local_day(midnight.date() + timedelta(days=days))
        start, end = day + timedelta(hours=first), day + timedelta(hours=last)
    if end <= now:
        raise Defer("period_over")
    return max(start, now.replace(minute=0, second=0, microsecond=0)), end


# Hourly rows must start within this of both ends of the window: a forecast that stops part-way is not the period.
HOURLY_REACH = timedelta(hours=3)


def hourly_answer(forecast, focus, period):
    """Answer from the hourly rows that start inside the requested window, never from another day's row."""
    start, end = period_window(period, dt.now())
    found = {}
    for row in forecast.get("hourly") or ():
        stamp = dt.parse_datetime(row.get("datetime") or "")
        # A time without an offset could be local or UTC, and is not guessed at.
        if not stamp or stamp.utcoffset() is None:
            raise Defer("invalid_reading")
        if start <= stamp < end:
            if stamp in found:
                raise Defer("invalid_reading")
            found[stamp] = row
    times = sorted(found)
    if len(times) < 2 or times[0] - start > HOURLY_REACH or end - times[-1] > HOURLY_REACH:
        raise Defer("unavailable")
    rows = [found[stamp] for stamp in times]
    label = "later today" if period == "later" else period
    try:
        if focus == "rain":
            chances = [float(row["precipitation_probability"]) for row in rows]
            if not all(0 <= c <= 100 for c in chances):
                raise Defer("invalid_reading")
            return f"There's up to a {max(chances):g} percent chance of precipitation {label}."
        temps = [float(row["temperature"]) for row in rows]
        conditions = [condition_text(row["condition"], hourly=True) for row in rows]
    except (KeyError, TypeError, ValueError, AttributeError) as err:
        if isinstance(err, Defer):
            raise
        raise Defer("invalid_reading") from err
    if forecast["temperature_unit"] != "\u00b0C" or not all(map(math.isfinite, temps)):
        raise Defer("invalid_reading")
    high = max(temps)
    if focus == "high":
        return f"The forecast high {label} is {high:g} degrees Celsius."
    # Most frequent hourly condition; a tie goes to the earliest hour.
    condition = Counter(conditions).most_common(1)[0][0]
    return f"{label.capitalize()} looks {condition}, with a high of {high:g} degrees Celsius."


def weather_answer(forecast, focus, period):
    if period in DAY_PARTS or period == "later":
        return hourly_answer(forecast, focus, period)
    return daily_answer(forecast, focus, period)


HOUSEHOLD = {
    "temperature.outside": rf"{WHAT}(?:current )?(?:outside temperature|outdoor temperature|temperature outside)|how (?:warm|cold|hot) is it outside",
    "temperature.feels_like": rf"{WHAT}(?:real ?feel|real field|feels? like|apparent) temperature(?: outside)?|what does it feel like outside|what's it feel like outside",
    # How hot the water is now. Whether it is on, the boost and what it is set to stay with the model.
    "temperature.hot_water": rf"{WHAT}(?:current )?(?:hot water temperature|temperature of the hot water)|what temperature is the hot water|how (?:hot|warm) is the hot water",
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


def recognize(text, room="kitchen", music=False):
    """Only complete, unambiguous utterances from the shadow grammar."""
    if not text or len(text) > 180:
        return None
    words = " ".join(text.casefold().replace("\u2019", "'").rstrip(" .!?").split())
    words = re.sub(
        r"^(?:alexa[, ]+)?(?:(?:could|can|would) you )?(?:please )?", "", words
    )
    words = words.removesuffix(" please")
    if asked := tv.request(words):
        return "tv.control", asked
    if action := tv.HOLD_IT.get(words):
        return "tv.hold", action
    if asked := heating.request(words):
        return ("heating.boost" if isinstance(asked, heating.Boost) else "heating.set"), asked
    if station := radio_query(words):
        return "radio.play", station
    if music and (request := local_music.music_request(words)):
        return "music.play", request
    if words in ("what time is it", "what's the time", "what is the time"):
        return "clock", None
    if words in ("what room am i in", "which room am i in"):
        return "room.identify", None
    local = re.escape(room)
    # "The room lights" counts as this room only where the room is called "... room" (see assist.resolve).
    own = "|room lights" if room.endswith(" room") else ""
    light = rf"(?:{local} lights|lights(?: here| in here| in this room| in (?:the )?{local})?{own})"
    if re.fullmatch(rf"are (?:the )?{light} (?:on|off)", words):
        return "device.status", None
    # "What's today's forecast?": the day named in the possessive, nothing after it.
    if m := re.fullmatch(
        r"(?:what's|what is|tell me) (today|tomorrow|tonight)'s (?:weather|forecast|weather forecast)(?: like)?",
        words,
    ):
        return "weather.forecast", m[1]
    for focus, pattern in WEATHER.items():
        if m := re.fullmatch(pattern + WHEN, words):
            return "weather." + focus, weather_period(m)
    if m := re.fullmatch(
        rf"{WHAT}(?:current )?(kitchen|{ROOMS}) temperature|(?:{WHAT}(?:current )?temperature|how (?:warm|hot|cold) is it) in (?:the )?(kitchen|{ROOMS})",
        words,
    ):
        target = (m[1] or m[2]).replace(" two", " 2")
        if target == room:
            return "temperature.room", None
        return "temperature.other", target
    # "What's the temperature?" names no place: the room's reading, then the outdoor one (the owner's choice,
    # 20 December 2026). "In here" and "in this room" stay the room alone.
    if re.fullmatch(rf"{WHAT}(?:current )?temperature", words):
        return "temperature.room", "with_outside"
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
    if SKIP.fullmatch(words):
        return "music.next", None
    if OWN_TV.fullmatch(words):
        return "tv.power", power.command(words)
    if TREE.fullmatch(words):
        return "tree.power", power.command(words)
    # Another room's lights, by the room's own name. Its on or off only: a level goes to Echo Home.
    if re.fullmatch(ROOM_LIGHTS, words):
        return "light.other", power.command(words)
    try:
        told, place = alarms.place(words, ROOM_NAMES)
        if alarm := alarms.request(told):
            return "alarm." + alarm[0], (
                alarms.Elsewhere(alarm[1], place) if place and place != room else alarm[1]
            )
    except ValueError as err:
        # "Set an alarm for 7 every day and set one for 8 every Monday" is read again in two parts.
        if not re.search(r"\band (?:then )?(?:set|wake|turn|switch|play|stop|cancel|put|pause|skip|move)\b", words):
            return "alarm.refused", str(err)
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
                pilot.local_music = (
                    area == "kitchen" and settings.get("kitchen_local_music") is True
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
                vol.Optional("kitchen_local_music", default=False): bool,
            }
        ),
    )
    entry.async_on_unload(lambda: runtime.hass.services.async_remove(DOMAIN, "set_nlu"))
    for pilot in runtime.pilots.values():
        if pilot is not runtime.pilot:
            entry.async_on_unload(pilot.disable)


_EVERYWHERE = ContextVar("echo_experience_everywhere", default=False)


@contextmanager
def everywhere():
    """Within this, every room has every rule on, whatever the older path's switches say."""
    token = _EVERYWHERE.set(True)
    try:
        yield
    finally:
        _EVERYWHERE.reset(token)


def _switch(name):
    """One of a room's switches: its stored value, or on for a request that came by the shared path."""
    def get(self):
        return _EVERYWHERE.get() or self.__dict__.get(name, False)

    def put(self, value):
        self.__dict__[name] = value

    return property(get, put)


class RoomPilot:
    enabled = _switch("enabled")
    household_readings = _switch("household_readings")
    local_music = _switch("local_music")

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
        # Music by a named artist, album or track: off until an audible test with the owner present.
        self.local_music = False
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

    def named(self, kind, value, route):
        """The resolved device is the one these words name, and nothing that merely shares its name."""
        action, target = value
        if route.action != action:
            return False
        if kind == "tv.power":
            return route.entity.startswith("media_player.") and route.area == self.area
        if kind == "tree.power":
            return route.entity == self.runtime.christmas_light
        room = re.sub(r" lights?$", "", target)
        areas = {area for area, label in assist.area_names(self.runtime.hass) if label == room}
        return route.entity.startswith("light.") and areas == {route.area}

    def reachable(self, p, origin, kind, value, text):
        """Whether what this request names is there. Looks only; for a request that is one part of a longer one."""
        runtime = self.runtime
        try:
            if kind == "light.power":
                return runtime.assist_route(p, origin, text, requested=self.area).entity == self.room_light(p)
            if kind in ("tv.power", "tree.power", "light.other"):
                return self.named(kind, value, runtime.assist_route(p, origin, text))
            if kind == "tv.control":
                return bool(runtime.televisions and runtime.tv.find(value, self.area))
            if kind.startswith("heating."):
                return bool(runtime.heating_target(p, value, origin))
            if kind.startswith("timer."):  # A second timer, or "pause" with two running, is for the model.
                return bool(self.prepare_timer(p, origin, kind.split(".")[1], value, None))
            if kind == "music.next":
                return runtime.music_playing(p)
            if kind.startswith("weather."):
                return getattr(runtime.hass.states.get(p["weather"]), "state", "unknown") not in ("unknown", "unavailable")
            if not kind.startswith(("music.", "radio.", "alarm.")):
                return bool(self.read(p, kind, value, None))
        except (ValueError, KeyError, TypeError):
            return False
        return True

    @staticmethod
    def switched(room, action, already):
        """What to say once lights were sent on or off. The request is sent either way.

        "Off" was heard as "on" on 22 December 2026 with the lights on: "OK." and nothing to see. Saying what was
        heard shows the mistake at once.
        """
        return f"The {room} lights are already {action}." if already else "OK."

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
                self.local_music = call.data.get("local_music") is True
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
                    vol.Optional("local_music"): bool,
                }
            ),
        )
        entry.async_on_unload(lambda: hass.services.async_remove(DOMAIN, SERVICE))
        entry.async_on_unload(self.disable)

    def disable(self):
        self.enabled = self.household_readings = self.local_music = False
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
            # The existing privacy check keeps the word "music" out of status; the setting is local_music.
            "local_playback": self.local_music,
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
        if alarms.is_alarm(event.get("name")):
            return  # "set the timer again" is not about an alarm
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
            if item.status == "finished" and alarms.is_alarm(item.name):
                continue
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
            proposal = recognize(request.text, self.room, music=self.local_music)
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
                elif kind == "music.play":
                    if not self.local_music:
                        raise ValueError
                    timing = MusicTiming(start, self.telemetry)
                    with timing.stage("total"):
                        if self.radio_task and not self.radio_task.done():
                            self.record("failed", kind, start, "busy")
                            return "Music is already starting."
                        dispatch, task = await local_music.dispatch(
                            self, p, request, user, satellite, value, timing
                        )
                        ok = await local_music.acknowledge(task, timing)
                    row = self.record(
                        "direct" if ok else "failed", kind, start,
                        "action" if ok else "unconfirmed", dispatch,
                    )
                    row["music"] = [timing.fields]
                    return "OK." if ok else "I couldn't confirm that. Please check before trying again."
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
                    answer = weather_answer(forecast, kind.split(".")[1], value)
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
                    already = lighting.already(runtime.hass, route.entity, value)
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
                    answer = self.switched(self.room, value, already)
                elif kind in ("tv.power", "tree.power", "light.other"):
                    route = runtime.assist_route(p, origin, request.text)
                    if not self.named(kind, value, route):
                        raise ValueError
                    already = kind == "light.other" and lighting.already(
                        runtime.hass, route.entity, value[0]
                    )
                    dispatch = time.monotonic()
                    result = await runtime.assist_power(
                        p,
                        {},
                        request.context,
                        origin,
                        pilot_route=route,
                        utterance=request.text,
                    )
                    if result.get("status") != "request_accepted":
                        raise ValueError
                    answer = self.switched(re.sub(r" lights?$", "", value[1]), value[0], already)
                elif kind == "tv.hold":
                    # "Pause" is about the TV only when it is on in this room and no music plays or waits there.
                    if not runtime.tv.meant(p, self.area, value):
                        raise Defer("not_the_tv")
                    asked = tv.Ask(value)
                    await runtime.tv_target(p, asked, request.context, origin)
                    dispatch = time.monotonic()
                    await runtime.tv_control(p, asked, request.context, origin)
                    answer = "OK."
                elif kind.startswith("heating."):
                    send, answer = await runtime.heating_plan(p, value, request.context, origin)
                    dispatch = time.monotonic()
                    await send()
                elif kind == "tv.control":
                    if not runtime.televisions:
                        raise ValueError
                    await runtime.tv_target(p, value, request.context, origin)
                    dispatch = time.monotonic()
                    result = await runtime.tv_control(p, value, request.context, origin)
                    if result.get("status") != "request_accepted":
                        raise ValueError
                    answer = "OK."
                elif kind == "music.next":
                    player = p.get("music_player") and runtime.speaker(p, {})
                    if (
                        not player
                        or not runtime.music_playing(p)
                        or not player_ready(self, p, request, user, player)
                    ):
                        raise Defer("not_playing")
                    dispatch = time.monotonic()
                    result = await runtime.execute(
                        p, "music", {"action": "next"}, request.context, origin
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
                elif kind == "alarm.refused":
                    answer = value
                elif kind.startswith("alarm."):
                    if not runtime.alarms or not runtime.alarms.ready:
                        raise Defer("unavailable")
                    if kind != "alarm.list":
                        dispatch = time.monotonic()
                    try:
                        there, device, place = p, origin, None
                        if isinstance(value, alarms.Elsewhere):
                            there, device, place = runtime.alarm_room(p, origin, value.room)
                            value = value.said
                        result = await runtime.alarms.run(there, kind.split(".")[1], value, device, place)
                        answer = result["message"]
                    except ValueError as err:
                        # Nothing was changed, and the reason is written to be spoken.
                        answer, dispatch = str(err), None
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
        except Offline as err:  # found before anything is sent
            self.record("failed", kind, start, "unavailable")
            return err.spoken
        except Exception as err:  # noqa: BLE001 - never retry a dispatched action
            if dispatch is not None:
                self.record("failed", kind, start, "unconfirmed", dispatch)
                _LOGGER.warning(
                    "Echo NLU could not confirm %s (%s)", kind, type(err).__name__
                )
                return "I couldn't confirm that. Please check before trying again."
            _LOGGER.debug("Echo NLU deferred %s (%s)", kind, type(err).__name__)
            reason = (
                str(err) if isinstance(err, (Defer, local_music.NotSent)) else "validation"
            )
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
                (self.area == "kitchen" or _EVERYWHERE.get())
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
        if kind == "temperature.room" and value == "with_outside":
            # The room's answer decides: if it cannot be given, Echo Home answers the whole question. A missing
            # or bad outdoor reading only leaves the outdoor half out.
            here = self.read(profile, kind, None, user)
            if not here:
                return None
            try:
                outside = number(OUTSIDE, "\u00b0C")
            except (Defer, ValueError):
                return here
            return f"{here.removesuffix('.')}, and it's {outside:g} degrees Celsius outside."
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
        if kind == "temperature.hot_water":
            attrs = state(HOT_WATER).attributes
            raw = attrs["current_temperature"]
            # True would read as 1 degree, and a sensor's error value as a temperature: only a number a
            # cylinder of water can be at is spoken.
            if isinstance(raw, bool) or attrs.get("temperature_unit") != "\u00b0C":
                raise Defer("invalid_reading")
            temp = float(raw)
            if not 0 <= temp <= 100:
                raise Defer("invalid_reading")
            return f"The hot water is {temp:g} degrees Celsius."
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
