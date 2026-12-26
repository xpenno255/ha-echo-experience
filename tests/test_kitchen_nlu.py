"""Exercise the Echo Home hook with no lights, timers or models on the network."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.components.conversation import chat_log
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import llm
from test_timer_bridge import ListBase

from custom_components.echo_experience import kitchen_nlu as nlu
from custom_components.echo_experience import ws_kitchen_nlu
from custom_components.echo_experience.light_holds import LightHolds
from kitchen_nlu_report import report


class PilotTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.p = {
            "id": "echo_show_8",
            "area_id": "kitchen",
            "device_id": "show",
            "satellite": "assist_satellite.show",
            "room_light": "light.group",
            "native": {"device_id": "native", "satellite": "assist_satellite.native"},
        }
        self.states = {
            "light.group": NS(state="off"),
            "climate.kitchen": NS(
                state="heat",
                attributes={"temperature_unit": "\u00b0C", "current_temperature": 19.5},
            ),
        }
        self.hass = NS(
            data={}, states=NS(get=self.states.get), auth=NS(async_get_user=AsyncMock())
        )
        self.r = NS(
            hass=self.hass,
            lighting_rules={"kitchen": {}},
            profile_for_device=Mock(return_value=self.p),
            voice_area=Mock(return_value="kitchen"),
            relay_control=Mock(return_value=None),
            resolve_light=Mock(return_value="light.group"),
            assist_route=Mock(
                return_value=NS(
                    action="on", entity="light.group", area="kitchen", override=True
                )
            ),
            assist_power=AsyncMock(return_value={"status": "request_accepted"}),
            timer_manager=lambda: NS(
                is_timer_device=lambda device: device == "native",
                timers={"t": NS(device_id="native")},
            ),
            timers=lambda p: [],
            ringing_timers=lambda p: [],
            timer_identity=lambda p, origin: p["native"],
            execute=AsyncMock(return_value={"status": "completed"}),
        )
        self.pilot = self.r.pilot = nlu.RoomPilot(self.r)
        self.r.pilot_for = lambda p: self.r.pilot if self.r.pilot.owns(p) else None
        self.hook = object.__new__(LightHolds)
        self.hook.runtime = self.r
        self.hook.rooms = {"kitchen": {}}
        self.pilot.enabled = True
        self.expose = self.enterContext(
            patch.object(nlu, "async_should_expose", return_value=True)
        )

    async def say(self, text, device="native", user=None):
        return await self.hook.voice(
            NS(device_id=device, text=text, context=NS(user_id=user))
        )

    async def test_opt_in_and_admin_disable(self):
        pilot = self.r.pilot = nlu.RoomPilot(self.r)
        with patch.object(nlu, "async_register_admin_service") as register:
            pilot.register(Mock())
        callback = register.call_args.args[3]
        for enabled in (False, True, False):
            self.assertEqual(bool(await self.say("What time is it?")), enabled)
            await callback(NS(data={"enabled": not enabled}))

    async def test_isolation(self):
        for device in (None, "other"):
            self.assertIsNone(await self.say("What time is it?", device))
        self.r.relay_control.return_value = "assist_satellite.dot"
        self.assertIn("kitchen", await self.say("Which room am I in?", "dot"))
        self.r.voice_area.return_value = "study"
        self.assertIsNone(await self.say("What time is it?"))
        self.r.voice_area.return_value = "kitchen"
        for profile in (dict(self.p, area_id="study"), dict(self.p, id="other"), None):
            self.r.profile_for_device.return_value = profile
            self.assertIsNone(await self.say("What time is it?"))
        self.assertEqual(self.pilot.counts["direct"], 1)

    async def test_live_read_permissions_and_missing_data(self):
        self.assertIn("off", await self.say("Alexa, are the kitchen lights on?"))
        self.assertIn(
            "19.5", await self.say("What's the temperature in the kitchen?", "show")
        )
        self.states["climate.kitchen"].attributes["current_temperature"] = float("nan")
        self.assertIsNone(await self.say("What's the kitchen temperature?"))
        self.assertIsNone(await self.say("How much solar power are we generating?"))
        for k in nlu.PV:
            self.states[k] = NS(state="25", attributes={"unit_of_measurement": "W"})
        self.assertIn(
            "100 watts", await self.say("How much solar power are we generating?")
        )
        self.states[nlu.PV[0]].state = "unavailable"
        self.assertIsNone(await self.say("How much solar power are we generating?"))
        self.expose.return_value = False
        self.assertIsNone(await self.say("Are the lights on?"))
        self.expose.return_value = True
        self.hass.auth.async_get_user.return_value = NS(
            permissions=NS(
                check_entity=lambda e, policy: e.startswith("assist_satellite.")
            )
        )
        self.assertIsNone(await self.say("Are the lights on?", user="user"))
        self.r.assist_power.assert_not_awaited()

    async def test_arithmetic_in_the_hook(self):
        for phrase, expected in (
            ("Alexa, what's five plus six?", "11."),
            ("What's one hundred and twenty-three minus 43?", "80."),
            ("Can you add twelve and twenty one please?", "33."),
            ("Subtract five from three", "-2."),
            ("How much is negative three times minus four?", "12."),
            ("What does 10 multiplied by eight equal?", "80."),
            ("Divide 7 by 2", "3.5."),
            ("Calculate 0.1+0.2", "0.3."),
            (".5 plus .5", "1."),
            ("multiply zero point five by 6", "3."),
            ("What's 7x8?", "56."),
            ("What's 50-12?", "38."),
            ("2 \u00d7 8", "16."),
            ("Calculate 7 / 3", "About 2.333333."),
            ("Three divided by eight", "0.375."),
            ("What is 12.5% of 240?", "30."),
            ("What's twenty-five per cent of eighty?", "20."),
            ("Ten percent of 150", "15."),
            ("What is -6 plus 6?", "0."),
        ):
            self.assertEqual(await self.say(phrase), expected, phrase)
            self.assertEqual(self.pilot.last["intent"], "arithmetic")
        self.assertNotIn("2.333333", str(self.pilot.telemetry.recent(100)))
        self.r.execute.assert_not_awaited()
        self.r.assist_power.assert_not_awaited()

    async def test_ambiguous_and_unsupported_calculations_defer(self):
        for phrase in (
            "1 / 0",
            "divide one by zero",
            "0 divided by 0",
            "12/04",
            "15-20",
            "calculate twenty-five",
            "what is five plus seven times two",
            "what's two plus three degrees",
            "what is 5 percent of the battery",
            "add five minutes to twenty",
            "add 3 and 4 and turn on the lights",
            "five plus",
            "calculate 1e12 + 1",
            "calculate 1000000000000 + 1",
            "0.000001 divided by 1000",
            "calculate 1**2",
            "calculate (1+2)",
            "one two plus three",
            "what's 1 + 1 tomorrow",
        ):
            self.assertIsNone(await self.say(phrase), phrase)
            self.assertEqual(self.pilot.last["route"], "fallback")
        self.r.execute.assert_not_awaited()

    async def test_conversion_and_fallback(self):
        self.assertIn("8.0467", await self.say("What is five miles in kilometres?"))
        self.assertIn("68", await self.say("Convert 20 degrees Celsius to Fahrenheit"))
        for phrase in (
            "why is the sky blue",
            "turn on the bedroom lights",
            "turn on the lights and start a timer",
            "turn it off",
            "don't turn on the kitchen lights",
            "if it's dark turn on the lights",
            "set a timer",
            "set a timer for 0 minutes",
            "set a 25 hour timer",
            "set a timer for 1.5 minutes",
            "convert 2 litres to grams",
            "turn on the lights in five minutes",
            "play some music",
        ):
            self.assertIsNone(await self.say(phrase), phrase)
            self.assertEqual(self.pilot.last["route"], "fallback")
        self.r.assist_power.assert_not_awaited()
        self.r.execute.assert_not_awaited()
        self.assertNotIn("music", str(self.pilot.status()))

    async def test_lights_and_hold_priority(self):
        self.assertEqual(await self.say("Alexa, turn on the kitchen lights."), "OK.")
        self.r.assist_power.assert_awaited_once()
        self.assertEqual(
            self.r.assist_power.call_args.kwargs["pilot_route"].entity, "light.group"
        )
        self.r.assist_route.return_value.entity = "light.other"
        self.assertIsNone(await self.say("Turn on the lights"))
        self.r.assist_power.assert_awaited_once()
        self.hook.run = AsyncMock(return_value="Hold applied")
        self.assertEqual(
            await self.say("Keep the lights on for 10 minutes"), "Hold applied"
        )
        self.hook.run.assert_awaited_once()
        self.r.assist_power.assert_awaited_once()

    async def test_timers(self):
        self.assertEqual(
            nlu.recognize("set a twenty-five-minute timer"), ("timer.start", 1500)
        )
        self.assertIn("5 minutes", await self.say("Start a five-minute timer"))
        self.assertEqual(
            self.r.execute.call_args.args[2], {"operation": "start", "seconds": 300}
        )
        self.r.timers = lambda p: [{"id": "t", "seconds_left": 92, "is_active": True}]
        self.assertIn(
            "1 minute 32 seconds", await self.say("How long is left on the timer?")
        )
        self.assertIsNone(await self.say("Set a timer for 30 seconds"))
        self.r.execute.assert_awaited_once()

    async def test_no_model_retry_after_attempt(self):
        for action, phrase in (
            (self.r.assist_power, "Turn on the lights"),
            (self.r.execute, "Set a timer for 30 seconds"),
        ):
            action.side_effect = TimeoutError
            self.assertIn("couldn't confirm", await self.say(phrase))
            action.assert_awaited_once()
            self.assertEqual(self.pilot.last["route"], "failed")

    async def test_invalid_and_ambiguous_timer_commands(self):
        for phrase in (
            "set a timer for 24 hours and 1 second",
            "set a timer for a few minutes",
            "set a timer for five minutes and",
            "set a timer for 1 hour 2 hours",
            "set an egg timer for 5 minutes",
            "cancel all timers",
            "cancel my pasta timer",
            "cancel the timer and play music",
            "don't pause my timer",
            "add 30 seconds to the timer and stop",
            "add 30 seconds to my shopping list",
            "pause the timer",
            "cancel the timer",
            "resume the timer",
            "extend the timer by a minute",
        ):
            self.assertIsNone(await self.say(phrase), phrase)
        # The earlier hold handler can ask for clarification on mixed commands.
        self.assertIsNone(nlu.recognize("cancel the timer and turn on the lights"))
        await self.say("cancel the timer and turn on the lights")
        self.r.execute.assert_not_awaited()
        self.r.assist_power.assert_not_awaited()

    async def test_only_one_local_timer(self):
        timer = {
            "id": "t",
            "seconds_left": 80,
            "total_seconds": 86400,
            "is_active": True,
        }
        self.r.timers = lambda p: [timer]
        for phrase in ("resume the timer", "add one second to the timer"):
            self.assertIsNone(await self.say(phrase))
        self.r.ringing_timers = lambda p: [{"id": "ringing"}]
        self.assertIsNone(await self.say("cancel the timer"))
        self.r.ringing_timers = lambda p: []
        self.r.timers = lambda p: [timer, dict(timer, id="other")]
        self.assertIsNone(await self.say("pause the timer"))
        self.r.timers = lambda p: [dict(timer, id="other")]
        self.assertIsNone(await self.say("pause the timer"))
        self.assertIsNone(await self.say("How long is left on the timer?"))
        self.r.timers = lambda p: [timer]
        self.r.execute.return_value = {"status": "not_confirmed"}
        self.assertIn("couldn't confirm", await self.say("cancel the timer"))
        self.r.execute.assert_awaited_once()
        self.assertEqual(
            self.r.execute.call_args.args[2], {"operation": "cancel", "timer_id": "t"}
        )
        self.assertIn("dispatch_ms", self.pilot.telemetry.recent(1)[0])

    def sensor(self, entity, value, unit):
        self.states[entity] = NS(
            state=str(value), attributes={"unit_of_measurement": unit}
        )

    async def test_household_opt_in_and_read_permission(self):
        self.expose.return_value = False
        self.sensor(nlu.KITCHEN, 19, "\u00b0C")
        phrase = "What's the temperature in here?"
        self.assertIsNone(await self.say(phrase))
        self.assertEqual(self.pilot.telemetry.recent(1)[0]["reason"], "not_exposed")
        with patch.object(nlu, "async_register_admin_service") as register:
            self.pilot.register(Mock())
        toggle = register.call_args.args[3]
        await toggle(NS(data={"enabled": True, "household_readings": True}))
        self.assertIn("19 degrees", await self.say(phrase))
        self.assertIsNone(await self.say("Are the lights on?"))
        self.hass.auth.async_get_user.return_value = NS(
            permissions=NS(check_entity=lambda e, policy: e != nlu.KITCHEN)
        )
        self.assertIsNone(await self.say(phrase, user="restricted"))
        self.assertEqual(self.pilot.telemetry.recent(1)[0]["reason"], "permission")
        await toggle(NS(data={"enabled": True}))
        self.assertFalse(self.pilot.household_readings)
        self.assertIsNone(await self.say(phrase))

    async def test_household_answers_and_bad_readings(self):
        for entity, value, unit, question, answer in (
            (
                nlu.OUTSIDE,
                -3,
                "\u00b0C",
                "What's the outside temperature?",
                "-3 degrees",
            ),
            (nlu.FEELS, -6, "\u00b0C", "What does it feel like outside?", "-6 degrees"),
            (
                nlu.LOAD,
                1210,
                "W",
                "How much power is the house using right now?",
                "1210 watts",
            ),
            (
                nlu.GRID,
                -300,
                "W",
                "Are we importing or exporting?",
                "exporting 300 watts",
            ),
            (
                nlu.GRID,
                100,
                "W",
                "How much electricity are we importing?",
                "importing 100 watts",
            ),
            (nlu.GRID, 0, "W", "Are we importing?", "zero watts"),
            (nlu.CHARGE, 73, "%", "How full is the home battery?", "73 percent"),
            (
                nlu.BATTERY,
                -230,
                "W",
                "Is the battery charging?",
                "charging at 230 watts",
            ),
            (
                nlu.BATTERY,
                280,
                "W",
                "Is the home battery discharging?",
                "discharging at 280 watts",
            ),
            (nlu.BATTERY, 100, "W", "Is the battery charging?", "idle"),
        ):
            self.sensor(entity, value, unit)
            self.assertIn(answer, await self.say(question))
            self.sensor(entity, value, "bad")
            self.assertIsNone(await self.say(question))
            for bad in ("nan", "inf", "unknown", "unavailable", "bad"):
                self.sensor(entity, bad, unit)
                self.assertIsNone(await self.say(question))
        self.sensor(nlu.CHARGE, 101, "%")
        self.assertIsNone(await self.say("How much battery is left?"))
        self.sensor(nlu.LOAD, -5, "W")
        self.assertIsNone(await self.say("How much electricity are we using?"))
        self.assertIsNone(await self.say("What's the temperature in the bedroom?"))
        self.assertNotIn("1210 watts", str(self.pilot.telemetry.recent(256)))
        self.r.execute.assert_not_awaited()

    async def test_temperature_with_no_place_adds_outdoors(self):
        self.sensor(nlu.OUTSIDE, 2.5, "\u00b0C")
        both = "The kitchen is 19.5 degrees Celsius, and it's 2.5 degrees Celsius outside."
        for phrase in (
            "What's the temperature?",
            "What is the temperature",
            "Alexa, what's the current temperature?",
            "Tell me the temperature.",
        ):
            self.assertEqual(await self.say(phrase), both, phrase)
            self.assertEqual(self.pilot.last["intent"], "temperature.room")
        for phrase in ("What's the temperature in here?", "What's the temperature in this room?"):
            self.assertEqual(await self.say(phrase), "The kitchen is 19.5 degrees Celsius.", phrase)
        # A bad or hidden outdoor reading leaves only the outdoor half out.
        for bad in ("nan", "inf", "unknown", "unavailable", "warm"):
            self.sensor(nlu.OUTSIDE, bad, "\u00b0C")
            self.assertEqual(await self.say("What's the temperature?"), "The kitchen is 19.5 degrees Celsius.")
        self.sensor(nlu.OUTSIDE, 2.5, "\u00b0F")
        self.assertEqual(await self.say("What's the temperature?"), "The kitchen is 19.5 degrees Celsius.")
        self.sensor(nlu.OUTSIDE, 2.5, "\u00b0C")
        self.expose.side_effect = lambda hass, assistant, entity: entity != nlu.OUTSIDE
        self.assertEqual(await self.say("What's the temperature?"), "The kitchen is 19.5 degrees Celsius.")
        self.expose.side_effect = None
        self.hass.auth.async_get_user.return_value = NS(
            permissions=NS(check_entity=lambda e, policy: e != nlu.OUTSIDE)
        )
        self.assertEqual(
            await self.say("What's the temperature?", user="restricted"), "The kitchen is 19.5 degrees Celsius."
        )
        self.hass.auth.async_get_user.return_value = None
        # No room reading: Echo Home answers the whole question, never the outdoor half alone.
        self.states["climate.kitchen"].attributes["current_temperature"] = float("nan")
        self.assertIsNone(await self.say("What's the temperature?"))
        self.assertEqual(self.pilot.counts["fallback"], 1)
        self.r.execute.assert_not_awaited()

    def water(self, current, unit="°C", state="auto"):
        self.states[nlu.HOT_WATER] = NS(
            state=state,
            attributes={
                "current_temperature": current,
                "temperature": 55.0,
                "temperature_unit": unit,
                "friendly_name": "Domestic Hot Water",
            },
        )

    async def test_hot_water_temperature_is_the_cylinder_reading(self):
        self.water(47.5)
        for question in (
            "What's the hot water temperature?",
            "What is the hot water temperature",
            "Alexa, what's the current hot water temperature?",
            "How hot is the hot water?",
            "How warm is the hot water?",
            "What temperature is the hot water?",
        ):
            self.assertEqual(
                await self.say(question), "The hot water is 47.5 degrees Celsius.", question
            )
            self.assertEqual(self.pilot.last["intent"], "temperature.hot_water")
        # The target, the boost, whether it is on, and any other water go to the model unread.
        for question in (
            "What's the hot water set to?",
            "What's the hot water target temperature?",
            "Is the hot water on?",
            "Is the hot water boost on?",
            "Boost the hot water",
            "Turn on the hot water",
            "What's the water temperature?",
            "How hot is the water?",
            "How warm is the water?",
            "How hot is the water outside?",
            "What's the hot water temperature in the bathroom?",
        ):
            self.assertIsNone(nlu.recognize(question), question)
        self.assertNotIn("47.5", str(self.pilot.telemetry.recent(256)))
        self.r.execute.assert_not_awaited()

    async def test_hot_water_bad_readings_and_access_defer(self):
        question = "What's the hot water temperature?"
        for current, unit, state in (
            (None, "°C", "auto"),
            ("nan", "°C", "auto"),
            (float("inf"), "°C", "auto"),
            ("warm", "°C", "auto"),
            (True, "°C", "auto"),
            (False, "°C", "auto"),
            (-127, "°C", "auto"),
            (150, "°C", "auto"),
            (47.5, "°F", "auto"),
            (47.5, None, "auto"),
            (47.5, "°C", "unavailable"),
            (47.5, "°C", "unknown"),
        ):
            self.water(current, unit, state)
            self.assertIsNone(await self.say(question), (current, unit, state))
            self.assertEqual(self.pilot.last["route"], "fallback")
        del self.states[nlu.HOT_WATER]
        self.assertIsNone(await self.say(question))
        self.water(47.5)
        del self.states[nlu.HOT_WATER].attributes["current_temperature"]
        self.assertIsNone(await self.say(question))
        # Hidden from Assist: only the kitchen's household readings switch may read it.
        self.water(47.5)
        self.expose.return_value = False
        self.assertIsNone(await self.say(question))
        self.assertEqual(self.pilot.telemetry.recent(1)[0]["reason"], "not_exposed")
        self.pilot.household_readings = True
        self.assertIn("47.5 degrees", await self.say(question))
        self.hass.auth.async_get_user.return_value = NS(
            permissions=NS(check_entity=lambda e, policy: e != nlu.HOT_WATER)
        )
        self.assertIsNone(await self.say(question, user="restricted"))
        self.assertEqual(self.pilot.telemetry.recent(1)[0]["reason"], "permission")

    async def test_delete_cancels_like_cancel(self):
        for phrase in ("delete the timer", "Delete my timer.", "Alexa, delete timer"):
            self.assertEqual(nlu.recognize(phrase), ("timer.cancel", None), phrase)
        for phrase in ("delete all timers", "delete my pasta timer", "delete the timer and turn on the lights"):
            self.assertIsNone(nlu.recognize(phrase), phrase)
        timer = {"id": "t", "seconds_left": 80, "total_seconds": 120, "is_active": True}
        self.r.timers = lambda p: [timer]
        # The same checks as cancel: a ringing alarm or a second timer go to the existing handlers.
        self.r.ringing_timers = lambda p: [{"id": "ringing"}]
        self.assertIsNone(await self.say("Delete the timer"))
        self.r.ringing_timers = lambda p: []
        self.r.timers = lambda p: [timer, dict(timer, id="other")]
        self.assertIsNone(await self.say("Delete the timer"))
        self.r.execute.assert_not_awaited()
        self.r.timers = lambda p: [timer]
        self.r.execute.return_value = {"status": "completed", "timers": [], "ringing": []}
        self.assertEqual(await self.say("Delete the timer"), "Timer cancelled.")
        self.assertEqual(
            self.r.execute.call_args.args[2], {"operation": "cancel", "timer_id": "t"}
        )

    async def test_okay_before_a_timer_start_only(self):
        for phrase, seconds in (
            ("Okay, set a timer for five minutes.", 300),
            ("OK set a 10 minute timer", 600),
            ("okay. start a timer for 1 minute", 60),
        ):
            self.assertEqual(nlu.recognize(phrase), ("timer.start", seconds), phrase)
        for phrase in (
            "okay",
            "okay cancel the timer",
            "okay delete the timer",
            "okay what time is it",
            "okay okay set a timer for five minutes",
            "okay turn on the lights",
        ):
            self.assertIsNone(nlu.recognize(phrase), phrase)
        self.assertIsNone(await self.say("Okay, set a timer."))
        self.r.execute.assert_not_awaited()
        self.assertEqual(await self.say("Okay, set a timer for five minutes."), "Timer set for 5 minutes.")
        self.assertEqual(
            self.r.execute.call_args.args[2], {"operation": "start", "seconds": 300}
        )

    async def test_cross_room_requires_one_exposed_readable_thermostat(self):
        self.pilot.household_readings = True
        thermostat = NS(
            entity_id="climate.living_room_2",
            state="heat",
            attributes={
                "friendly_name": "Living Room",
                "current_temperature": 20.5,
                "temperature_unit": "\u00b0C",
            },
        )
        self.states[thermostat.entity_id] = thermostat
        self.hass.states.async_all = Mock(return_value=[thermostat])
        question = "What's the living room temperature?"
        self.assertIn("20.5", await self.say(question))
        self.assertIn("20.5", await self.say("How warm is it in the living room?"))
        self.assertIsNone(await self.say("What's the study temperature?"))
        self.expose.return_value = False
        self.assertIsNone(await self.say(question))
        self.expose.return_value = True
        self.hass.auth.async_get_user.return_value = NS(
            permissions=NS(check_entity=lambda e, policy: e != thermostat.entity_id)
        )
        self.assertIsNone(await self.say(question, user="restricted"))
        self.hass.states.async_all.return_value = [thermostat, thermostat]
        self.assertIsNone(await self.say(question))
        self.sensor(nlu.CHARGE, 75, "%")
        self.assertIn(
            "75 percent", await self.say("What's the current home battery charge?")
        )

    async def test_weather_dates_units_and_permissions(self):
        self.p["weather"] = "weather.home"
        self.states["weather.home"] = NS(state="cloudy")
        today = nlu.dt.now()
        rows = [
            {
                "datetime": (today + timedelta(days=d)).isoformat(),
                "temperature": 10 + d,
                "condition": "partlycloudy",
                "precipitation_probability": 25 + d,
            }
            for d in (1, 0)
        ]
        self.r.forecast = AsyncMock(
            return_value={"temperature_unit": "\u00b0C", "daily": rows}
        )
        self.assertIn("10 degrees", await self.say("What's the weather today?"))
        self.assertIn("11 degrees", await self.say("What's the forecast for tomorrow?"))
        self.assertIn(
            "11 degrees", await self.say("What's the highest temperature tomorrow?")
        )
        self.assertIn("25 percent", await self.say("Is it going to rain today?"))
        rows[1]["precipitation_probability"] = None
        self.assertIsNone(await self.say("Will it rain today?"))
        self.r.forecast.return_value["temperature_unit"] = "F"
        self.assertIsNone(await self.say("What's the weather today?"))
        self.r.forecast.return_value["temperature_unit"] = "\u00b0C"
        rows.pop()
        self.assertIsNone(await self.say("What's the weather today?"))
        self.r.forecast.reset_mock()
        self.hass.auth.async_get_user.return_value = NS(
            permissions=NS(check_entity=lambda e, policy: e != "weather.home")
        )
        self.assertIsNone(
            await self.say("What's the weather tomorrow?", user="restricted")
        )
        self.assertIsNone(await self.say("What's the weather in New York?"))
        self.r.forecast.assert_not_awaited()

    def test_weather_period_grammar(self):
        cases = {
            "What's the weather this afternoon?": ("weather.forecast", "this afternoon"),
            "What's the forecast for this morning": ("weather.forecast", "this morning"),
            "How's the weather this evening": ("weather.forecast", "this evening"),
            "Will it rain tonight?": ("weather.rain", "tonight"),
            "Is it going to rain later": ("weather.rain", "later"),
            "Is it going to rain later today?": ("weather.rain", "later"),
            "What's the chance of rain tomorrow afternoon": ("weather.rain", "tomorrow afternoon"),
            "What's the high tomorrow morning": ("weather.high", "tomorrow morning"),
            "What's the weather like tomorrow evening": ("weather.forecast", "tomorrow evening"),
            "Will it rain tomorrow night": ("weather.rain", "tomorrow night"),
            "What's the weather like on Saturday?": ("weather.forecast", "saturday"),
            "Will it rain Friday": ("weather.rain", "friday"),
            "What's the highest temperature for Sunday": ("weather.high", "sunday"),
            "What's the weather like?": ("weather.forecast", "today"),
            "Will it rain tomorrow?": ("weather.rain", "tomorrow"),
            "What's today's forecast?": ("weather.forecast", "today"),
            "What is tomorrow's weather like": ("weather.forecast", "tomorrow"),
            "What's tonight's weather forecast": ("weather.forecast", "tonight"),
            "Is it forecast to rain today?": ("weather.rain", "today"),
            "Is it expected to rain this afternoon": ("weather.rain", "this afternoon"),
        }
        for text, expected in cases.items():
            self.assertEqual(nlu.recognize(text), expected, text)
        for text in (
            "what's the weather like in Paris",
            "will it rain at 3",
            "should I take an umbrella tomorrow or Friday",
            "will it rain tomorrow or Friday",
            "what's the weather this weekend",
            "what's the weather on Saturday and Sunday",
            "will it rain later this week",
            "what's the weather tonight in London",
            "will it rain next Saturday",
            "what's the weather on Saturday morning",
            "what's today's date",
            "what's today's forecast for London",
            "is it forecast to snow today",
            "what's saturday's forecast",
        ):
            self.assertIsNone(nlu.recognize(text), text)

    def hourly(self, now, values):
        """values: {local hour offset from midnight of now's day: (temp, condition, rain)}"""
        midnight = nlu.dt.start_of_local_day(now)
        return [
            {
                "datetime": (midnight + timedelta(hours=h)).isoformat(),
                "temperature": t,
                "condition": c,
                "precipitation_probability": r,
            }
            for h, (t, c, r) in sorted(values.items())
        ]

    def frozen(self, now, hourly=None, daily=None):
        self.p["weather"] = "weather.home"
        self.states["weather.home"] = NS(state="cloudy")
        self.r.forecast = AsyncMock(
            return_value={
                "temperature_unit": "°C",
                "hourly": hourly or [],
                "daily": daily or [],
            }
        )
        return self.r.forecast.return_value

    async def test_weather_day_parts_from_hourly_rows(self):
        from datetime import datetime

        # Wednesday 16 December 2026, 10:30 local.
        now = datetime(2026, 12, 16, 10, 30, tzinfo=nlu.dt.get_default_time_zone())
        values = {h: (5, "rainy", 5) for h in range(0, 54)}
        values.update({12: (7, "cloudy", 10), 13: (9, "cloudy", 40), 14: (8, "rainy", 20),
                       15: (6, "cloudy", 0), 16: (6, "partlycloudy", 0), 17: (4, "cloudy", 0)})
        values.update({h: (h - 16, "clear-night", 30) for h in range(18, 30)})
        values.update({h: (h - 30, "sunny", 15) for h in range(30, 36)})
        data = self.frozen(now, self.hourly(now, values))
        self.enterContext(patch.object(nlu.dt, "now", return_value=now))
        self.assertEqual(await self.say("Will it rain this afternoon?"),
                         "There's up to a 40 percent chance of precipitation this afternoon.")
        self.assertEqual(await self.say("What's the weather this afternoon?"),
                         "This afternoon looks cloudy, with a high of 9 degrees Celsius.")
        self.assertEqual(await self.say("What's the high tonight?"),
                         "The forecast high tonight is 13 degrees Celsius.")
        self.assertEqual(await self.say("How's the weather tonight"),
                         "Tonight looks clear, with a high of 13 degrees Celsius.")
        self.assertEqual(await self.say("What's the weather like this morning?"),
                         "This morning looks rainy, with a high of 5 degrees Celsius.")
        self.assertEqual(await self.say("Is it going to rain later today?"),
                         "There's up to a 40 percent chance of precipitation later today.")
        self.assertEqual(await self.say("What's the forecast for tomorrow morning"),
                         "Tomorrow morning looks sunny, with a high of 5 degrees Celsius.")
        self.assertIn("5 percent", await self.say("Will it rain tomorrow afternoon?"))
        self.assertEqual(await self.say("What's the weather this evening?"),
                         "This evening looks clear, with a high of 5 degrees Celsius.")
        self.assertIn("up to a 5 percent", await self.say("Will it rain tomorrow night?"))
        # Telemetry keeps the coarse label only.
        row = self.pilot.telemetry.rows[-1]
        self.assertEqual((row["route"], row["intent"]), ("direct", "weather.rain"))
        self.assertNotIn("night", str(self.pilot.telemetry.rows))
        self.assertNotIn("afternoon", str(self.pilot.status()))
        # A missing or out-of-range value inside the window, or the wrong unit, goes to the model.
        data["hourly"][13]["precipitation_probability"] = None
        self.assertIsNone(await self.say("Will it rain this afternoon?"))
        data["hourly"][13]["precipitation_probability"] = 140
        self.assertIsNone(await self.say("Will it rain this afternoon?"))
        data["hourly"][13]["precipitation_probability"] = 40
        data["hourly"][14]["temperature"] = None
        self.assertIsNone(await self.say("What's the high this afternoon?"))
        data["hourly"][14]["temperature"] = 8
        data["hourly"][15]["condition"] = "unknown"
        self.assertIsNone(await self.say("What's the weather this afternoon?"))
        data["hourly"][15]["condition"] = "cloudy"
        data["temperature_unit"] = "°F"
        self.assertIsNone(await self.say("What's the weather this afternoon?"))
        self.assertEqual(self.pilot.last["route"], "fallback")
        data["temperature_unit"] = "°C"
        data["hourly"].append({"temperature": 5, "condition": "rainy"})
        self.assertIsNone(await self.say("What's the weather this afternoon?"))

    async def test_hourly_rows_must_be_dated_distinct_and_reach_the_window(self):
        from datetime import datetime

        now = datetime(2026, 12, 16, 10, 30, tzinfo=nlu.dt.get_default_time_zone())
        self.enterContext(patch.object(nlu.dt, "now", return_value=now))
        data = self.frozen(now, self.hourly(now, {h: (5, "cloudy", 10) for h in range(0, 30)}))
        self.assertIn("10 percent", await self.say("Will it rain this afternoon?"))
        rows = data["hourly"]
        # Out of order is fine; the earliest hour still breaks a tie between conditions.
        for h in (12, 13, 14):
            rows[h]["condition"] = "sunny"
        rows.reverse()
        self.assertEqual(await self.say("What's the weather this afternoon?"),
                         "This afternoon looks sunny, with a high of 5 degrees Celsius.")
        rows.reverse()
        # A time without an offset is not guessed at.
        kept = rows[13]["datetime"]
        rows[13]["datetime"] = kept[:19]
        self.assertIsNone(await self.say("Will it rain this afternoon?"))
        self.assertEqual(self.pilot.telemetry.rows[-1]["reason"], "invalid_reading")
        # Nor is the same hour twice.
        rows[13]["datetime"] = rows[14]["datetime"]
        self.assertIsNone(await self.say("Will it rain this afternoon?"))
        rows[13]["datetime"] = kept
        # A forecast that stops early in the period, or starts late in it, does not speak for it.
        data["hourly"] = rows[:14]
        self.assertIsNone(await self.say("Will it rain this afternoon?"))
        self.assertEqual(self.pilot.telemetry.rows[-1]["reason"], "unavailable")
        data["hourly"] = rows[16:]
        self.assertIsNone(await self.say("Will it rain this afternoon?"))
        data["hourly"] = rows
        self.assertIn("10 percent", await self.say("Will it rain this afternoon?"))

    async def test_weather_day_parts_defer_when_over_or_short(self):
        from datetime import datetime

        tz = nlu.dt.get_default_time_zone()
        values = {h: (5, "cloudy", 10) for h in range(0, 54)}
        for hour, minute, phrase in (
            (13, 0, "What's the weather this morning?"),
            (22, 30, "Will it rain this evening?"),
            (3, 0, "Will it rain tonight?"),
            (11, 30, "Will it rain this morning?"),  # One hourly row left.
            (23, 30, "Will it rain later?"),
        ):
            with self.subTest(phrase=phrase):
                now = datetime(2026, 12, 16, hour, minute, tzinfo=tz)
                with patch.object(nlu.dt, "now", return_value=now):
                    self.frozen(now, self.hourly(now, values))
                    self.assertIsNone(await self.say(phrase))
        now = datetime(2026, 12, 16, 10, 30, tzinfo=tz)
        with patch.object(nlu.dt, "now", return_value=now):
            # Only tomorrow's rows: today's afternoon has none and never borrows them.
            self.frozen(now, self.hourly(now, {h: (5, "cloudy", 10) for h in range(24, 48)}))
            self.assertIsNone(await self.say("Will it rain this afternoon?"))
            self.assertIn("10 percent", await self.say("Will it rain tomorrow afternoon?"))
            self.frozen(now, [])
            self.assertIsNone(await self.say("Will it rain later?"))
        self.assertIn(self.pilot.telemetry.rows[-1]["reason"], ("unavailable",))

    async def test_weather_weekdays_use_their_own_daily_row(self):
        from datetime import datetime

        tz = nlu.dt.get_default_time_zone()
        now = datetime(2026, 12, 16, 10, 30, tzinfo=tz)  # A Wednesday.
        daily = [
            {
                "datetime": (nlu.dt.start_of_local_day(now) + timedelta(days=d, hours=12)).isoformat(),
                "temperature": 10 + d,
                "condition": "partlycloudy",
                "precipitation_probability": 20 + d,
            }
            for d in range(3)
        ]
        with patch.object(nlu.dt, "now", return_value=now):
            data = self.frozen(now, daily=daily)
            self.assertEqual(await self.say("Will it rain on Friday?"),
                             "There's a 22 percent chance of precipitation on Friday.")
            self.assertEqual(await self.say("What's the weather like Thursday"),
                             "Thursday looks partly cloudy, with a high of 11 degrees Celsius.")
            self.assertEqual(await self.say("What's the high on Wednesday?"),
                             "The forecast high on Wednesday is 10 degrees Celsius.")
            # Saturday is beyond these rows: never another day's row.
            self.assertIsNone(await self.say("What's the weather on Saturday?"))
            self.assertIsNone(await self.say("Will it rain on Tuesday?"))
            self.assertEqual(self.pilot.telemetry.rows[-1]["reason"], "unavailable")
            # Existing day answers are unchanged.
            self.assertEqual(await self.say("What's the weather today?"),
                             "Today looks partly cloudy, with a high of 10 degrees Celsius.")
            data["daily"][2]["precipitation_probability"] = None
            self.assertIsNone(await self.say("Will it rain on Friday?"))

    async def fallback_log(self, key):
        log = chat_log.ChatLog(hass=self.hass, conversation_id=key)
        token = chat_log.current_chat_log.set(log)
        try:
            self.assertIsNone(await self.say("private speech"))
        finally:
            chat_log.current_chat_log.reset(token)
        return log

    async def test_chat_log_round_trip_and_privacy(self):
        t = self.pilot.telemetry
        log = await self.fallback_log("private-key")
        other = await self.fallback_log("private-other")
        other.async_add_user_content(chat_log.UserContent(content="private speech"))
        log.async_add_assistant_content_without_tools(
            chat_log.AssistantContent(
                agent_id="private", tool_calls=[NS(external=True, tool_name="private")]
            )
        )
        log.async_add_assistant_content_without_tools(
            chat_log.ToolResultContent(
                agent_id="private",
                tool_call_id="private",
                tool_name="private",
                result=llm.ToolResult(data={"value": "private"}),
            )
        )
        log.async_add_assistant_content_without_tools(
            chat_log.AssistantContent(agent_id="private", content="private answer")
        )
        await asyncio.sleep(0)
        first, second = t.recent(2)
        self.assertEqual(first["reply"], "observed")
        self.assertEqual(first["tool_calls"], 1)
        self.assertLessEqual(first["ms"], first["first_tool_ms"])
        self.assertLessEqual(first["first_tool_ms"], first["last_tool_result_ms"])
        self.assertLessEqual(first["last_tool_result_ms"], first["reply_ms"])
        self.assertEqual(second["reply"], "superseded")
        self.assertNotIn("private", str(t.recent(2)))
        self.assertFalse(t.pending)
        self.assertIsNone(t.unsubscribe)

    async def test_telemetry_expiry_and_disable(self):
        t = self.pilot.telemetry
        await self.fallback_log("one")
        await self.fallback_log("two")
        handle = t.pending["one"][2]
        t.finish("one", "expired")
        self.assertTrue(handle.cancelled())
        self.pilot.disable()
        self.assertFalse(self.pilot.enabled)
        self.assertEqual([r["reply"] for r in t.recent(2)], ["expired", "stopped"])
        self.assertIsNone(t.unsubscribe)
        self.assertFalse(t.pending)

    async def test_tool_failures_and_repeats_are_counted_per_turn(self):
        log = await self.fallback_log("private")
        for index in range(2):
            log.async_add_assistant_content_without_tools(
                chat_log.AssistantContent(
                    agent_id="private",
                    tool_calls=[NS(external=True, tool_name="private_tool")],
                )
            )
            log.async_add_assistant_content_without_tools(
                chat_log.ToolResultContent(
                    agent_id="private",
                    tool_name="private_tool",
                    tool_call_id=str(index),
                    result=llm.ToolResult(
                        data={"status": "failed"} if index else {}, error=not index
                    ),
                )
            )
        log.async_add_assistant_content_without_tools(
            chat_log.AssistantContent(agent_id="private", content="private reply")
        )
        row = self.pilot.telemetry.recent(1)[0]
        self.assertEqual(
            (row["tool_calls"], row["failed_tool_calls"], row["repeated_tool_calls"]),
            (2, 2, 1),
        )
        self.assertNotIn("private", str(row))

    def test_report_separates_reply_and_local_latency(self):
        recent = [
            dict(
                seq=seq,
                timestamp=123456,
                route=route,
                intent="clock",
                reason="test",
                ms=ms,
                **extra,
            )
            for seq, route, ms, extra in (
                (1, "direct", 90, {}),
                (2, "direct", 2, {"dispatch_ms": 1}),
                (3, "fallback", 0.4, {"reply_ms": 800}),
                (4, "fallback", 0.2, {"reply": "expired"}),
            )
        ]
        data = {
            **self.pilot.status(),
            "recent": recent,
            "counts": {"direct": 2, "fallback": 2, "failed": 0},
        }
        text = "\n".join(report(data, after=1))
        self.assertIn("Local answers and actions  n=1  median=2.00", text)
        self.assertIn("Action dispatch  n=1  median=1.00", text)
        self.assertIn("Local fallback decision  n=2  median=0.30", text)
        self.assertIn("Observed fallback reply  n=1  median=800.00", text)
        self.assertIn("expired", text)

    async def test_diagnostics_are_admin_only_and_bounded(self):
        connection = Mock()
        msg = {"id": 1, "limit": 2}
        self.hass.data[nlu.DOMAIN] = self.r
        self.r.profile = Mock(return_value=self.p)
        connection.user.is_admin = False
        with self.assertRaises(Unauthorized):
            ws_kitchen_nlu(self.hass, connection, msg)
        connection.user.is_admin = True
        connection.user.permissions.check_entity.return_value = False
        ws_kitchen_nlu(self.hass, connection, msg)
        connection.send_error.assert_called_once()
        connection.user.permissions.check_entity.return_value = True
        for _ in range(260):
            await self.say("What time is it?")
        ws_kitchen_nlu(self.hass, connection, msg)
        data = connection.send_result.call_args.args[1]
        self.assertEqual([row["seq"] for row in data["recent"]], [259, 260])
        self.assertEqual(data["counts"]["direct"], 260)
        self.assertEqual(len(self.pilot.telemetry.rows), 256)


class PilotTimerListTests(ListBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kitchen.update(id="echo_show_8", area_id="kitchen")
        self.runtime.voice_area = Mock(return_value="kitchen")
        self.runtime.pilot.enabled = True

    async def say(self, text):
        return await self.runtime.pilot.respond(
            NS(text=text, device_id="esp-kitchen", context=NS(user_id=None))
        )

    async def test_extension_after_finished_and_dismissed_alarm(self):
        for phrase in (
            "Add ten minutes to timer",
            "Give me another ten minutes",
            "Add another ten minutes",
        ):
            self.kiosk(event_type="finished", total_seconds=1200)
            self.assertIsNone(await self.say(phrase))
            self.kiosk(event_type="dismissed")
            self.assertIn("10 minutes", await self.say(phrase))
            self.assertEqual(self.runtime.timers(self.kitchen)[0]["seconds_left"], 600)
            self.assertEqual(self.runtime.pilot.last["intent"], "timer.followup")
            await self.say("Cancel the timer")
        self.assertIn("10 minutes", await self.say("Set a ten minute timer up"))

    async def test_repeat_uses_verified_duration_once_and_preserves_model_guard(self):
        self.kiosk(event_type="finished", total_seconds="1200")
        self.kiosk(event_type="dismissed")
        with patch(
            "custom_components.echo_experience.user_said", return_value="Set it again"
        ):
            with self.assertRaises(ValueError):
                await self.timer("start", seconds=1200, pilot_repeat=True)
            self.assertIn("20 minutes", await self.say("Set it again"))
            await self.say("Cancel the timer")
            self.assertIsNone(await self.say("Restart the timer"))

    async def test_repeat_rejects_wrong_owner_stale_ambiguous_and_disabled(self):
        self.kiosk(device="esp-bedroom", event_type="finished")
        self.kiosk(device="esp-bedroom", event_type="dismissed")
        self.assertIsNone(await self.say("Restart the timer"))
        self.kiosk(event_type="finished")
        self.kiosk(event_type="finished", timer_id="t2")
        self.kiosk(event_type="dismissed")
        self.kiosk(event_type="dismissed", timer_id="t2")
        self.assertIsNone(await self.say("Restart the timer"))
        self.kiosk(event_type="finished")
        self.kiosk(event_type="dismissed")
        with patch.object(nlu, "REPEAT_WINDOW", -1):
            self.assertIsNone(await self.say("Set it again"))
        self.runtime.pilot.disable()
        self.runtime.pilot.enabled = True
        self.assertIsNone(await self.say("Set it again"))
        self.assertFalse(self.runtime.timers(self.kitchen))

    async def test_timer_lifecycle(self):
        self.assertIn(
            "1 minute 30 seconds",
            await self.say("Set a timer for a minute and thirty seconds"),
        )
        self.assertIn("paused", await self.say("Pause my timer"))
        self.assertIn(
            "paused with 1 minute",
            await self.say("How much time is remaining on the timer?"),
        )
        self.assertIsNone(await self.say("add 30 seconds to the timer"))
        self.assertIn("resumed", await self.say("Resume the timer"))
        self.assertIn("Added 30 seconds", await self.say("Add 30 seconds to the timer"))
        self.assertIn("Added 1 minute", await self.say("Extend the timer by a minute"))
        self.assertIn("3 minutes", await self.say("How long is left on the timer?"))
        self.assertIn("cancelled", await self.say("Cancel the timer"))
        self.assertFalse(self.runtime.timers(self.kitchen))
        self.assertFalse(self.lists["esp-bedroom"].timers)
        self.assertEqual(
            self.runtime.pilot.counts, {"direct": 8, "fallback": 1, "failed": 0}
        )

    async def test_foreign_timer_and_disconnected_list(self):
        self.manager.timers["browser"] = NS(
            id="browser",
            name="Timer",
            device_id="device-kitchen",
            seconds_left=40,
            created_seconds=60,
            is_active=True,
        )
        self.assertIsNone(await self.say("Cancel the timer"))
        self.manager.cancel_timer.assert_not_called()
        self.manager.timers.clear()
        self.lists["esp-kitchen"]._entry_data.available = False
        self.assertIsNone(await self.say("Set a two minute timer"))
        self.assertFalse(self.lists["esp-kitchen"].timers)


class RoomTests(ListBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        from custom_components.echo_experience import Experience, assist

        areas = ("bedroom", "living_room", "studio", "study")
        self.kitchen.update(id="echo_show_8", area_id="kitchen")
        self.dots = {
            area: dict(
                id="dot_" + area,
                screenless=True,
                device_id="esp-" + area,
                satellite="assist_satellite.ks_" + area,
                area_id=area,
                music_player=None,
                weather="weather.home",
            )
            for area in (*areas, "spare")
        }
        self.dots["spare"]["area_id"] = None
        self.r = Experience(
            self.hass,
            dict(
                devices=[self.kitchen, *self.dots.values()],
                assist_areas=["kitchen", *areas],
                lighting_overrides={a: dict(light="light." + a) for a in areas},
            ),
        )
        self.hook = object.__new__(LightHolds)
        self.hook.runtime = self.r
        self.hook.rooms = {a: {} for a in areas}
        self.hook.active = {}
        self.r.assist_power = AsyncMock(return_value={"status": "request_accepted"})
        self.entries = {}
        for a, p in self.dots.items():
            for e in [
                p["satellite"],
                "light." + a,
                "binary_sensor." + a + "_timer_ringing",
            ]:
                self.entries[e] = NS(
                    entity_id=e,
                    domain=e.split(".")[0],
                    disabled_by=None,
                    area=p["area_id"],
                    device_id=p["device_id"],
                )
                self.states[e] = NS(state="off", attributes={})
        registry = NS(entities=self.entries, async_get=self.entries.get)
        self.enterContext(patch.object(nlu.er, "async_get", return_value=registry))
        self.enterContext(
            patch.object(
                nlu.er,
                "async_entries_for_device",
                side_effect=lambda reg, d: [
                    e for e in reg.entities.values() if e.device_id == d
                ],
            )
        )
        self.enterContext(
            patch.object(
                nlu.er, "async_get_effective_area_id", side_effect=lambda h, e: e.area
            )
        )
        self.enterContext(
            patch.object(
                assist,
                "area_names",
                return_value=[(a, a.replace("_", " ")) for a in areas],
            )
        )
        self.enterContext(patch.object(assist, "exposed_names", return_value=set()))
        self.enterContext(
            patch(
                "custom_components.echo_experience.async_should_expose",
                return_value=True,
            )
        )
        self.enterContext(
            patch.object(
                nlu,
                "async_should_expose",
                side_effect=lambda h, d, e: e not in nlu.READINGS,
            )
        )
        self.store = NS(async_load=AsyncMock(return_value=None), async_save=AsyncMock())
        self.enterContext(patch.object(nlu, "Store", return_value=self.store))
        self.register = self.enterContext(
            patch.object(nlu, "async_register_admin_service")
        )
        await nlu.setup_rooms(self.r, Mock())
        self.assertFalse(any(p.enabled for p in self.r.pilots.values()))
        self.assertEqual(self.register.call_args.args[2], "set_nlu")
        self.toggle = self.register.call_args.args[3]
        await self.toggle(NS(data=dict(enabled=True, kitchen_household_readings=True)))

    async def say(self, text, room="bedroom", user=None):
        return await self.hook.voice(
            NS(text=text, device_id="esp-" + room, context=NS(user_id=user))
        )

    def with_music(self, state="playing", **result):
        for a in ("bedroom", "living_room", "studio", "study"):
            self.dots[a]["music_player"] = "media_player." + a
        self.r.music_playing = Mock(return_value=state == "playing")
        done = dict(status="completed", direction="up", playing=state == "playing", capped=False)
        self.r.step_volume = AsyncMock(return_value={**done, **result})
        self.r.set_volume = AsyncMock(return_value={**done, "volume": 40, **result})
        self.r.ducking = NS(turn_over=Mock())

    async def test_every_room_changes_its_own_volume_without_the_model(self):
        self.with_music()
        for room in ("bedroom", "living_room", "studio", "study"):
            for text, direction in (
                ("Alexa, turn up the volume.", 1),
                ("Alexa, turn it down.", -1),
                ("Volume down.", -1),
            ):
                with self.subTest(room=room, text=text):
                    self.r.step_volume.reset_mock()
                    answer = await self.say(text, room)
                    self.assertEqual(answer, "")
                    self.assertTrue(answer, "a false answer would send it to the model as well")
                    profile = self.r.step_volume.await_args.args[0]
                    self.assertEqual(
                        (profile["area_id"], self.r.step_volume.await_args.args[1]),
                        (room, direction),
                    )
                    self.r.ducking.turn_over.assert_called_with(
                        ["assist_satellite.ks_" + room]
                    )
        self.assertEqual(await self.say("Alexa, set volume to forty."), "")
        self.assertEqual(self.r.set_volume.await_args.args[1], 0.4)

    async def test_volume_with_nothing_playing(self):
        self.with_music("idle")
        self.assertEqual(await self.say("Alexa, turn up the volume."), "Volume up.")
        self.r.ducking.turn_over.assert_not_called()
        self.r.step_volume.reset_mock()
        self.assertIsNone(await self.say("Alexa, turn it up."))
        self.r.step_volume.assert_not_awaited()

    async def test_volume_failure_and_limits_are_said_once(self):
        self.with_music(status="at_limit")
        self.assertEqual(
            await self.say("Turn it up."), "The volume is already at its highest."
        )
        self.r.step_volume.side_effect = ValueError("That speaker is unavailable")
        with self.assertLogs("custom_components.echo_experience.relay", "WARNING"):
            self.assertEqual(
                await self.say("Turn it up."), "Sorry, I couldn't change the volume."
            )

    async def test_volume_needs_a_speaker_and_the_right_room(self):
        self.with_music()
        self.dots["study"]["music_player"] = None
        self.assertIsNone(await self.say("Turn up the volume.", "study"))
        for text in ("Turn up the heating.", "Set the kitchen volume to 40", "Turn the lights down."):
            self.assertIsNone(await self.say(text))
        self.entries["assist_satellite.ks_bedroom"].area = "studio"
        self.assertIsNone(await self.say("Turn up the volume."))
        self.r.step_volume.assert_not_awaited()

    async def test_persistence_and_sensor_isolation(self):
        settings = self.store.async_save.call_args.args[0]
        self.assertEqual(settings, dict(enabled=True, kitchen_household_readings=True))
        await self.toggle(NS(data=dict(enabled=False)))
        self.assertFalse(
            any(p.enabled or p.household_readings for p in self.r.pilots.values())
        )
        self.assertIsNone(await self.say("What time is it?"))
        self.store.async_load.return_value = settings
        await nlu.setup_rooms(self.r, Mock())
        self.assertTrue(all(p.enabled for p in self.r.pilots.values()))
        self.assertEqual(
            [a for a, p in self.r.pilots.items() if p.household_readings], ["kitchen"]
        )
        self.states[nlu.CHARGE] = NS(
            state="47", attributes={"unit_of_measurement": "%"}
        )
        self.assertIn(
            "47", self.r.pilot.read(self.kitchen, "battery.status", None, None)
        )
        self.assertIsNone(await self.say("How full is the home battery?"))
        self.assertEqual(
            self.r.pilots["bedroom"].telemetry.recent(1)[0]["reason"], "not_exposed"
        )
        await self.toggle(NS(data=dict(enabled=True)))
        self.assertFalse(self.r.pilot.household_readings)
        self.store.async_save.side_effect = OSError
        with self.assertRaises(OSError):
            await self.toggle(NS(data=dict(enabled=False)))
        self.assertTrue(self.r.pilot.enabled)

    async def test_local_lights_and_temperature(self):
        for area in ("bedroom", "study", "studio", "living_room"):
            room = area.replace("_", " ")
            self.hass.states.async_all = lambda domain: [
                NS(
                    entity_id="climate.local",
                    attributes={"friendly_name": room.title()},
                )
            ]
            self.states["climate.local"] = NS(
                state="heat",
                attributes={"current_temperature": 18, "temperature_unit": "\u00b0C"},
            )
            self.assertIn(room, await self.say("Which room am I in?", area))
            self.assertIn(room, await self.say("What's the temperature in here?", area))
            # Outside the kitchen the outdoor reading needs Assist exposure like any other; here it is hidden.
            self.states[nlu.OUTSIDE] = NS(state="4", attributes={"unit_of_measurement": "\u00b0C"})
            self.assertEqual(
                await self.say("What's the temperature?", area), f"The {room} is 18 degrees Celsius."
            )
            self.assertIn(room, await self.say("Are the lights on?", area))
            for phrase, answer in (
                ("Turn on the lights", "OK."),
                (f"Turn off the {room} lights", f"The {room} lights are already off."),
            ):
                self.assertEqual(await self.say(phrase, area), answer)
                route = self.r.assist_power.call_args.kwargs["pilot_route"]
                self.assertEqual(
                    (route.area, route.entity, route.override),
                    (area, "light." + area, True),
                )
            self.assertIsNone(await self.say("Turn on the kitchen lights", area))
            self.assertIsNone(await self.say("Why is the sky blue?", area))
            self.assertEqual(
                self.r.pilots[area].counts, dict(direct=6, fallback=2, failed=0)
            )
        self.assertEqual(self.r.assist_power.await_count, 8)
        self.assertEqual(self.r.pilot.counts["direct"], 0)

    async def test_room_lights_mean_a_room_called_room(self):
        # 20 December 2026: "turn on the living room lights" reached the living room Dot as "the room lights".
        said = (
            ("Alexa, turn on the room lights.", "on"),
            ("Turn the room lights off", "off"),
            ("Switch off room lights please", "off"),
        )
        living = self.dots["living_room"]
        for phrase, action in said:
            answer = "OK." if action == "on" else "The living room lights are already off."
            self.assertEqual(await self.say(phrase, "living_room"), answer, phrase)
            route = self.r.assist_power.call_args.kwargs["pilot_route"]
            self.assertEqual(
                (route.area, route.entity, route.action, route.override),
                ("living_room", "light.living_room", action, True),
            )
            # The model's tool takes the same reading when the request reaches it instead.
            self.assertEqual(self.r.assist_route(living, "esp-living_room", phrase), route)
        self.assertIn("living room", await self.say("Are the room lights on?", "living_room"))
        self.assertEqual(self.r.assist_power.await_count, 3)
        # Anywhere else the words name no room: nothing is switched, there or in the living room.
        for area in ("bedroom", "study", "studio"):
            for phrase, _ in said:
                self.assertIsNone(await self.say(phrase, area), (area, phrase))
                with self.assertRaisesRegex(ValueError, "Name one exposed device or its room"):
                    self.r.assist_route(self.dots[area], "esp-" + area, phrase)
            self.assertIsNone(await self.say("Are the room lights on?", area))
        # A different word in front of "room" is never taken for this room.
        for phrase in ("Turn on the room light switch", "Turn on the spare room lights"):
            self.assertNotEqual(await self.say(phrase, "living_room"), "OK.", phrase)
        self.assertEqual(self.r.assist_power.await_count, 3)

    async def test_any_room_switches_another_rooms_lights(self):
        for phrase, action, target in (
            ("Alexa, turn on the bedroom lights.", "on", "bedroom"),
            ("Turn the living room lights off please", "off", "living_room"),
            ("Switch off study lights", "off", "study"),
        ):
            answer = "OK." if action == "on" else f"The {target.replace('_', ' ')} lights are already off."
            self.assertEqual(await self.say(phrase, "studio"), answer, phrase)
            route = self.r.assist_power.call_args.kwargs["pilot_route"]
            self.assertEqual((route.area, route.entity, route.action), (target, "light." + target, action))
        self.assertEqual(self.r.pilots["studio"].last["intent"], "light.other")
        done = self.r.assist_power.await_count
        for phrase in (
            "Turn on the kitchen lights",  # no such light in this house
            "Turn on the bedroom lights at seven", "Don't turn off the bedroom lights", "Turn off all the lights",
            "Turn on the bedroom and study lights", "Set the bedroom lights to 35 percent", "Turn on the garage lights",
        ):
            self.assertIsNone(await self.say(phrase, "studio"), phrase)
        # An exposed lamp somewhere else that is called "study lights" is not the study.
        self.entries["light.study"].area = "bedroom"
        self.assertIsNone(await self.say("Turn on the study lights", "studio"))
        self.assertEqual(self.r.assist_power.await_count, done)
        # A write that was sent is never handed to the model as well.
        self.r.assist_power.side_effect = TimeoutError
        self.assertIn("couldn't confirm", await self.say("Turn on the bedroom lights", "studio"))

    async def test_lights_already_so_are_named_in_the_answer(self):
        # 22 December 2026: "turn off bedroom lights" was heard as "turn on" with the lights on; "OK." hid it.
        def room(area, *lamps):
            """The live layout: a group around a Zigbee group, which lists its lamps as group_entities."""
            names = [f"light.{area}_lamp_{i}" for i in range(len(lamps))]
            lit = "on" if "on" in lamps else "off"
            self.states["light." + area] = NS(state=lit, attributes={"entity_id": ["light.zha_" + area]})
            self.states["light.zha_" + area] = NS(state=lit, attributes={"group_entities": names})
            self.states.update({n: NS(state=s, attributes={}) for n, s in zip(names, lamps)})

        on, off = "Alexa, turn on bedroom lights.", "Alexa, turn off bedroom lights."
        for lamps, phrase, answer in (
            (("on", "on"), on, "The bedroom lights are already on."),
            (("off", "off"), off, "The bedroom lights are already off."),
            (("on", "on"), off, "OK."),
            (("off", "off"), on, "OK."),
            (("on", "off"), on, "OK."),  # The group says "on" with one lamp lit.
            (("on", "off"), off, "OK."),
            (("on", "unavailable"), on, "The bedroom lights are already on."),
            (("unavailable", "unavailable"), on, "OK."),
            (("on", "unknown"), on, "OK."),
        ):
            room("bedroom", *lamps)
            for asked_in in ("bedroom", "study"):
                sent = self.r.assist_power.await_count
                self.assertEqual(await self.say(phrase, asked_in), answer, (lamps, phrase, asked_in))
                self.assertEqual(self.r.assist_power.await_count, sent + 1)  # Sent either way.
        room("bedroom", "on")
        self.assertEqual(await self.say("Turn on the lights"), "The bedroom lights are already on.")
        room("living_room", "off")
        self.assertEqual(
            await self.say("Turn the living room lights off please"), "The living room lights are already off."
        )
        del self.states["light.bedroom_lamp_0"]
        self.assertEqual(await self.say(on), "OK.")
        # The state is read before the request goes out, not after it took effect.
        room("bedroom", "off")

        async def switch(*args, **kwargs):
            room("bedroom", "on")
            return {"status": "request_accepted"}

        self.r.assist_power.side_effect = switch
        self.assertEqual(await self.say(on), "OK.")
        self.r.assist_power.side_effect = TimeoutError
        self.assertIn("couldn't confirm", await self.say(on))

    async def test_only_a_bare_ok_becomes_the_brief_mode_sound(self):
        class Acknowledgement(str):
            pass

        fork = {"custom_components.extended_openai_conversation.brief": NS(Acknowledgement=Acknowledgement)}
        with patch.dict("sys.modules", fork):
            answer = await self.say("Alexa, turn on bedroom lights.")
            self.assertEqual((answer, type(answer)), ("OK.", Acknowledgement))
            self.assertIs(type(await self.say("Turn off the bedroom lights", "study")), str)  # "... already off."
            self.assertIs(type(await self.say("Which room am I in?")), str)
            self.assertIsNone(await self.say("Why is the sky blue?"))
            self.r.assist_power.side_effect = TimeoutError
            self.assertIs(type(await self.say("Turn on the lights")), str)
            self.r.assist_power.side_effect = None
        # No fork, or one from before Brief Mode: spoken as before.
        for other in ({}, {next(iter(fork)): NS()}):
            with patch.dict("sys.modules", other):
                self.assertIs(type(await self.say("Turn on the lights")), str)

    async def test_misheard_wake_word_in_a_room_that_answers_for_itself(self):
        # 23 December 2026: "Alex, turn on bedroom lights." ended in "The action failed."
        for phrase in ("Alex, turn on bedroom lights.", "Alex. Lights off", "Lexa, turn off the TV"):
            self.assertEqual(await self.say(phrase), "Sorry, I didn't catch that.", phrase)
        self.r.assist_power.assert_not_awaited()
        self.assertIn("bedroom", await self.say("Alex, which room am I in?"))
        self.assertIn("off", await self.say("Alex, are the lights on?"))
        self.assertEqual(await self.say("Kalexa, turn on the lights"), "OK.")
        # Anything else goes on to the model with the words as they were heard.
        self.assertIsNone(await self.say("Alex, tell the hoover to start"))
        self.assertIsNone(await self.hook.voice(NS(text="Alex, lights on", device_id=None, context=NS(user_id=None))))

    async def test_own_television_and_christmas_tree(self):
        from custom_components.echo_experience import power

        tv, tree = "media_player.tv", "light.tree"
        for entity, platform in ((tv, "webostv"), (tree, "govee_light_local")):
            self.entries[entity] = NS(entity_id=entity, domain=entity.split(".")[0], disabled_by=None,
                                      area="living_room", device_id=None, platform=platform)
            self.states[entity] = NS(state="off", attributes=dict(device_class="tv", supported_features=384))
        self.r.televisions, self.r.christmas_light = {tv: ["LG TV"]}, tree
        self.enterContext(patch.object(power.er, "async_get", return_value=NS(
            entities=self.entries, async_get=self.entries.get)))
        for phrase, room, entity, action, intent in (
            ("Turn off television.", "living_room", tv, "off", "tv.power"),
            ("Alexa, switch the TV on", "living_room", tv, "on", "tv.power"),
            ("Turn on Christmas tree lights", "living_room", tree, "on", "tree.power"),
            ("Turn the Xmas lights off", "study", tree, "off", "tree.power"),
        ):
            self.assertEqual(await self.say(phrase, room), "OK.", phrase)
            route = self.r.assist_power.call_args.kwargs["pilot_route"]
            self.assertEqual((route.entity, route.action), (entity, action))
            self.assertEqual(self.r.pilots[room].last["intent"], intent)
        done = self.r.assist_power.await_count
        # A room with no TV never reaches for another room's.
        self.assertIsNone(await self.say("Turn off the television", "study"))
        for phrase in ("Turn off the TV in ten minutes", "Turn off the study TV", "Turn the TV down", "Is the TV on?"):
            self.assertIsNone(await self.say(phrase, "living_room"), phrase)
        self.assertEqual(self.r.assist_power.await_count, done)

    async def test_skip_song_only_while_music_plays(self):
        self.radio_setup()
        for phrase in ("Skip song.", "Alexa, okay, skip song", "Skip this track", "Next song please", "Play the next song"):
            self.call.reset_mock()
            self.assertEqual(await self.say(phrase), "OK.", phrase)
            self.assertEqual([c.args[1] for c in self.call.await_args_list], ["media_next_track"])
        self.call.reset_mock()
        for phrase in ("Skip the timer", "Next", "Skip to the weather", "Play the next episode", "What's the next song?"):
            self.assertIsNone(await self.say(phrase), phrase)
        for e in (self.player, self.native):
            self.states[e].state = "idle"
        self.assertIsNone(await self.say("Skip song"))
        self.assertEqual(self.room.telemetry.recent(1)[0]["reason"], "not_playing")
        self.assertFalse([c for c in self.call.await_args_list if c.args[1] != "search"])

    async def test_unassigned_stale_and_denied(self):
        for room in ("spare", "unknown"):
            self.assertIsNone(await self.say("Which room am I in?", room))
        self.assertIn("Name a room", await self.say("Turn on the lights", "spare"))
        self.assertNotIn("nlu", self.r.snapshot(self.dots["spare"]))
        self.entries["assist_satellite.ks_bedroom"].area = "studio"
        self.assertIsNone(await self.say("Turn on the lights"))
        self.entries["assist_satellite.ks_bedroom"].area = "bedroom"
        self.hass.auth = NS(
            async_get_user=AsyncMock(
                return_value=NS(permissions=NS(check_entity=lambda *a: False))
            )
        )
        self.assertIsNone(await self.say("Turn on the lights", user="denied"))
        self.entries["light.bedroom"].area = "studio"
        self.assertIsNone(await self.say("Turn on the lights"))
        self.r.assist_power.assert_not_awaited()

    async def test_admin_report_by_profile(self):
        await self.say("Which room am I in?")
        self.hass.data[nlu.DOMAIN] = self.r
        connection = Mock()
        connection.user.is_admin = True
        ws_kitchen_nlu(self.hass, connection, dict(id=1, device="dot_bedroom", limit=5))
        result = connection.send_result.call_args.args[1]
        self.assertEqual(result["area"], "bedroom")
        self.assertEqual(result["recent"][0]["intent"], "room.identify")
        self.assertIn("Bedroom pilot", next(report(result)))
        self.assertFalse(self.r.pilot.telemetry.recent(5))

    async def test_arithmetic_has_room_and_permission_checks(self):
        for area in ("study", "living_room", "studio", "bedroom"):
            self.assertEqual(await self.say("What's six times seven?", area), "42.")
        self.assertIsNone(await self.say("What's six times seven?", "spare"))
        self.hass.auth = NS(async_get_user=AsyncMock(return_value=None))
        self.assertIsNone(await self.say("What's six times seven?", user="denied"))
        self.assertEqual(
            self.r.pilots["bedroom"].telemetry.recent(1)[0]["reason"], "permission"
        )

    def radio_setup(self):
        self.player = "media_player.private"
        self.native = "media_player.speaker"
        self.station = {"name": "Private FM", "uri": "library://radio/42"}
        self.dots["bedroom"].update(
            music_assistant_entry="entry",
            music_player=self.player,
            speakers=[{"entity_id": self.player}],
            native_players=[self.native],
        )
        self.states[self.player] = NS(state="playing", attributes={})
        self.states[self.native] = NS(
            state="playing", attributes=dict(media_content_id="before", volume_level=0.05)
        )
        self.r.ducking = NS(leases={self.native: dict(original=0.5, ducked=0.05)})
        self.room = self.r.pilots["bedroom"]
        self.addCleanup(self.room.disable)
        self.remove_listener = Mock()
        self.tracker = self.enterContext(
            patch("custom_components.echo_experience.kitchen_telemetry.async_track_state_change_event",
                  return_value=self.remove_listener)
        )
        self.call = self.hass.services.async_call = AsyncMock(
            return_value={"radio": [self.station]}
        )

    async def test_radio_startup_and_volume_markers(self):
        self.radio_setup()
        self.assertEqual(await self.say("Alexa, play Private FM please."), "OK.")
        lookup, play = self.call.await_args_list
        self.assertTrue(lookup.args[2]["library_only"])
        self.assertEqual(play.args[:2], ("music_assistant", "play_media"))
        self.assertEqual(play.args[2], dict(entity_id=self.player, media_type="radio",
                                           media_id="library://radio/42", enqueue="replace"))
        self.assertTrue(play.kwargs["blocking"])
        self.assertIs(lookup.kwargs["context"], play.kwargs["context"])
        self.assertEqual(self.tracker.call_args.args[1], [self.native])
        changed = self.tracker.call_args.args[2]
        row = self.room.telemetry.rows[-1]
        fields = row["music"][0]
        self.assertEqual(row["route"], "direct")
        self.assertGreaterEqual(fields["accepted_ms"], fields["request_ms"])
        self.assertFalse(fields["early_ack"])
        old = self.states[self.native]
        changed(NS(data=dict(new_state=old, old_state=old)))
        self.assertNotIn("playing_ms", fields)
        next_state = NS(state="playing", attributes=dict(media_content_id="after", volume_level=0.05))
        changed(NS(data=dict(new_state=next_state, old_state=old)))
        self.assertIn("playing_ms", fields)
        self.assertNotIn("restored_ms", fields)
        restored = NS(state="playing", attributes=dict(media_content_id="after", volume_level=0.5))
        changed(NS(data=dict(new_state=restored, old_state=next_state)))
        self.assertGreaterEqual(fields["restored_ms"], fields["playing_ms"])
        self.remove_listener.assert_called_once()
        self.assertNotIn("private", str(row).lower())
        self.assertNotIn("library://", str(row))

    async def test_radio_defers_before_any_write(self):
        self.radio_setup()
        for result in ([], [dict(self.station, name="Private FM Extra")],
                       [self.station, dict(self.station, uri="library://radio/43")],
                       [dict(self.station, uri="provider://radio/42")], [self.station]*10):
            self.call.return_value = {"radio": result}
            self.assertIsNone(await self.say("play Private FM"))
        self.call.side_effect = TimeoutError
        self.assertIsNone(await self.say("play Private FM"))
        self.assertTrue(all(c.args[1] == "search" for c in self.call.await_args_list))
        self.call.reset_mock()
        for phrase in ("play Private FM in the study", "play Private FM on Dot",
                       "play Private FM and stop", "don't play Private FM", "play my playlist"):
            self.assertIsNone(await self.say(phrase))
        self.hass.auth = NS(async_get_user=AsyncMock(return_value=NS(
            permissions=NS(check_entity=lambda e, policy: e != self.player))))
        self.assertIsNone(await self.say("play Private FM", user="denied"))
        self.call.assert_not_awaited()

    async def test_radio_rechecks_group_after_search(self):
        self.radio_setup()
        async def changed(*args, **kwargs):
            self.states[self.native].attributes["group_members"] = ["media_player.elsewhere"]
            return {"radio": [self.station]}
        self.call.side_effect = changed
        self.assertIsNone(await self.say("play Private FM"))
        self.call.assert_awaited_once()
        self.assertEqual(self.call.await_args.args[1], "search")

    async def test_radio_early_ack_late_failure_and_overlap(self):
        self.radio_setup()
        gate = asyncio.Event()
        async def slow(domain, service, data, **kwargs):
            if service == "search":
                return {"radio": [self.station]}
            if service == "play_media":
                await gate.wait()
                raise TimeoutError
        self.call.side_effect = slow
        self.assertEqual(await self.say("tune in to Private FM radio"), "OK.")
        fields = self.room.telemetry.rows[-1]["music"][0]
        self.assertTrue(fields["early_ack"])
        self.assertNotIn("accepted_ms", fields)
        self.assertIn("already starting", await self.say("play Private FM"))
        gate.set()
        await self.room.radio_task
        self.assertEqual(fields["outcome"], "unconfirmed")
        services = [c.args[1] for c in self.call.await_args_list]
        self.assertEqual(services.count("play_media"), 1)
        self.assertEqual(services.count("announce"), 1)
        self.assertEqual(self.call.await_args.args[2]["entity_id"], self.dots["bedroom"]["satellite"])
        self.assertEqual(self.room.counts["fallback"], 0)

    async def test_radio_immediate_failure_never_retries(self):
        self.radio_setup()
        self.call.side_effect = [{"radio": [self.station]}, TimeoutError]
        self.assertIn("couldn't confirm", await self.say("play Private FM"))
        self.assertEqual(self.call.await_count, 2)
        self.assertEqual(self.room.last["route"], "failed")
        self.remove_listener.assert_called_once()

    async def test_music_stages_on_the_correct_fallback_only(self):
        p = self.dots["bedroom"]
        player = "media_player.private"
        p.update(
            music_assistant_entry="private",
            music_player=player,
            speakers=[dict(entity_id=player, name="private")],
            native_players=[],
        )
        self.states[player] = NS(state="idle", attributes={})
        self.hass.services.async_call = AsyncMock(
            side_effect=[
                {},
                {"radio": [{"name": "Private", "uri": "library://radio/private"}]},
                None,
            ]
        )
        log = chat_log.ChatLog(hass=self.hass, conversation_id="private")
        pilot = self.r.pilots["bedroom"]
        token = chat_log.current_chat_log.set(log)
        try:
            await self.say("play some music")
            args = dict(action="play", media_type="radio", query="Private radio")
            result = await self.r.music(p, args)
            self.assertEqual(result["status"], "request_accepted")
            self.hass.services.async_call.side_effect = TimeoutError
            for _ in range(9):
                with self.assertRaises(TimeoutError):
                    await self.r.music(p, dict(action="pause"))
        finally:
            chat_log.current_chat_log.reset(token)
            pilot.disable()
        data = {**pilot.status(), "recent": pilot.telemetry.recent(1)}
        calls = data["recent"][0]["music"]
        self.assertEqual(len(calls), 8)
        self.assertTrue(calls[0]["saved_radio"])
        self.assertEqual(calls[0]["library_search_calls"], 2)
        self.assertEqual(calls[0]["play_media_calls"], 1)
        self.assertNotIn("shuffle_ms", calls[0])
        self.assertIn("publish_ms", calls[0])
        self.assertGreaterEqual(calls[0]["total_ms"], calls[0]["play_media_ms"])
        self.assertTrue(calls[1]["interrupted"])
        self.assertIn("control_ms", calls[1])
        self.assertNotIn("private", str(data).lower())
        self.assertIn("play_media_ms", "\n".join(report(data)))
        self.assertFalse(self.r.pilot.telemetry.recent(1))

    async def test_models_slow_play_is_answered_early(self):
        self.radio_setup()
        self.dots["bedroom"]["relay"] = {}
        gate, fail = asyncio.Event(), []

        async def service(domain, name, data, **kwargs):
            if name == "search":
                return {"artists": [{"name": "Private Band", "uri": "library://artist/7"}]}
            if name == "play_media":
                await gate.wait()
                if fail:
                    raise TimeoutError

        self.call.side_effect = service
        self.states[self.player].attributes["media_title"] = "Old Song"
        p = self.dots["bedroom"]
        # The model sent the artist and no query; 19 December 2026's refused requests had this shape.
        args = dict(action="play", media_type="artist", artist="Private Band")
        for expected in (0, 1):
            gate.clear()
            self.call.reset_mock()
            result = await self.r.execute(p, "music", dict(args), None, "esp-bedroom")
            self.assertEqual(result["status"], "request_accepted")
            self.assertNotIn("Old Song", str(result))
            fail[:] = [1] * expected
            gate.set()
            for _ in range(8):
                await asyncio.sleep(0)
            services = [c.args[1] for c in self.call.await_args_list]
            self.assertEqual((services.count("play_media"), services.count("announce")), (1, expected))
        self.assertEqual(self.r.music_players[p["id"]], self.player)
        # The card has no voice device to answer, so it still waits for the outcome.
        gate.set()
        with self.assertRaises(TimeoutError):
            await self.r.execute(p, "music", dict(args), None)

    async def test_refused_music_records_a_fixed_reason(self):
        self.radio_setup()
        self.dots["bedroom"]["speakers"][0]["name"] = "Private"
        log = chat_log.ChatLog(hass=self.hass, conversation_id="refused")
        token = chat_log.current_chat_log.set(log)
        try:
            await self.say("play some music")
            for args, _ in ((dict(action="play", media_type="track"), "no_query"),
                            (dict(action="play", query="x", speaker="Secret Speaker"), "speaker_name")):
                with self.assertRaises(ValueError):
                    await self.r.music(self.dots["bedroom"], args)
        finally:
            chat_log.current_chat_log.reset(token)
            self.room.disable()
        row = self.room.telemetry.recent(1)[0]
        self.assertEqual([m["refused"] for m in row["music"]], ["no_query", "speaker_name"])
        self.assertNotIn("Secret", str(row))

    async def test_music_timing_cannot_follow_a_reused_conversation(self):
        from custom_components.echo_experience.kitchen_telemetry import music_timing

        pilot = self.r.pilots["bedroom"]
        log = chat_log.ChatLog(hass=self.hass, conversation_id="same")
        token = chat_log.current_chat_log.set(log)
        try:
            await self.say("play some music")
            with music_timing(pilot):
                await self.say("why is the sky blue")
            self.assertTrue(all("music" not in r for r in pilot.telemetry.recent(2)))
        finally:
            chat_log.current_chat_log.reset(token)
            pilot.disable()

    async def test_dot_timer_alarm_owner_and_single_repeat(self):
        self.assertIn("2 minutes", await self.say("Set a two minute timer"))
        self.assertIn("paused", await self.say("Pause the timer"))
        self.assertIn("resumed", await self.say("Resume the timer"))
        item = self.lists["esp-bedroom"].timers[0]
        item.status = "finished"
        item.ended_at = nlu.dt.utcnow()
        alarm = self.states["binary_sensor.bedroom_timer_ringing"]
        for alarm.state in ("on", "unavailable"):
            self.assertIsNone(await self.say("Set it again"))
            self.assertIsNone(await self.say("Set a timer for a minute"))
        alarm.state = "off"
        self.assertIsNone(await self.say("Set it again", "study"))
        self.assertIn("2 minutes", await self.say("Set it again"))
        self.assertIn("cancelled", await self.say("Cancel the timer"))
        self.lists["esp-bedroom"].items.pop("L2")
        self.assertIsNone(await self.say("Set it again"))
        self.assertFalse(self.lists["esp-kitchen"].timers)

    async def test_dot_archive_requires_one_recent_finish_since_enable(self):
        from test_timer_bridge import Item

        items = self.lists["esp-bedroom"].items
        item = items["a"] = Item("a", None, 60, "finished")
        item.ended_at = nlu.dt.utcnow() - timedelta(minutes=4)
        self.assertIsNone(await self.say("Set it again"))
        item.ended_at = nlu.dt.utcnow()
        await self.toggle(NS(data=dict(enabled=False)))
        await self.toggle(NS(data=dict(enabled=True)))
        self.assertIsNone(await self.say("Set it again"))
        item.ended_at = nlu.dt.utcnow()
        items["b"] = Item("b", None, 90, "finished")
        items["b"].ended_at = nlu.dt.utcnow()
        self.assertIsNone(await self.say("Set it again"))
        items.pop("b")
        self.assertIn("3 minutes", await self.say("Give me another three minutes"))

    def music_setup(self, enable=True):
        self.radio_setup()
        self.room.local_music = enable
        self.items = {
            "artists": [{"name": "Private Band", "uri": "library://artist/7"}],
            "albums": [{"name": "Hidden Record", "uri": "library://album/8",
                        "artists": [{"name": "Private Band"}]}],
            "tracks": [{"name": "Quiet Hours", "uri": "library://track/9",
                        "artists": [{"name": "Private Band"}], "album": {"name": "Hidden Record"}}],
            "radio": [],
        }

        async def services(domain, service, data, **kwargs):
            if service == "search":
                key = {"artist": "artists", "album": "albums", "track": "tracks",
                       "radio": "radio"}[data["media_type"][0]]
                return {key: list(self.items[key])}
            return None

        self.call.side_effect = services

    def services(self):
        return [c.args[1] for c in self.call.await_args_list]

    def test_local_music_grammar(self):
        from custom_components.echo_experience.local_music import music_request

        cases = {
            "play songs by private band": dict(media_type="artist", query="private band"),
            "play some songs by private band": dict(media_type="artist", query="private band"),
            "play some music by private band": dict(media_type="artist", query="private band"),
            "play music by private band": dict(media_type="artist", query="private band"),
            "play something by private band": dict(media_type="artist", query="private band"),
            "play the album hidden record by private band": dict(media_type="album", query="hidden record", artist="private band"),
            "play album hidden record": dict(media_type="album", query="hidden record"),
            "play the song quiet hours by private band": dict(media_type="track", query="quiet hours", artist="private band"),
            "play track quiet hours": dict(media_type="track", query="quiet hours"),
            "play quiet hours by private band": dict(media_type="track", query="quiet hours", artist="private band"),
        }
        for words, slots in cases.items():
            self.assertEqual(music_request(words), dict(action="play", **slots), words)
            self.assertEqual(nlu.recognize(words, music=True), ("music.play", dict(action="play", **slots)))
            self.assertIsNone(nlu.recognize(words), words)
        for words in (
            "play some jazz", "play jazz", "play private band", "play my workout playlist",
            "play the workout playlist", "play absolute radio", "play some music", "play something",
            "play songs by private band and turn off the lights", "play songs by private band in the kitchen",
            "play songs by private band then stop", "play stand by me by ben e king", "play stand by me",
            "play the latest album by private band", "play the newest album by private band",
            "shuffle songs by private band", "play songs by private band on the dot",
            "don't play songs by private band", "play it by ear", "play songs by", "play the album",
            "play the live version of quiet hours by private band", "play quiet hours by private band please now",
        ):
            self.assertIsNone(music_request(words), words)
            # A bare "play X" stays with the saved-station route, as before.
            self.assertNotEqual((nlu.recognize(words, music=True) or ("",))[0], "music.play", words)
        # Stations keep their own route, ahead of music.
        self.assertEqual(nlu.recognize("play private fm", music=True), ("radio.play", "private fm"))

    async def test_local_music_off_changes_nothing(self):
        self.music_setup(enable=False)
        status = self.room.status()
        self.assertFalse(status["local_playback"])
        for phrase in ("Play songs by Private Band", "Play the album Hidden Record by Private Band",
                       "Play Quiet Hours by Private Band"):
            self.assertIsNone(await self.say(phrase))
            self.assertEqual((self.room.last["route"], self.room.last["intent"]), ("fallback", "unrecognized"))
            self.assertEqual(self.room.telemetry.rows[-1]["reason"], "unrecognized")
        self.call.assert_not_awaited()
        self.assertNotIn("music", str(self.room.telemetry.rows[-1]))
        # Every authored phrase is recognized exactly as before while the setting is off.
        import json
        import pathlib

        def outcome(text, **kwargs):
            try:
                return nlu.recognize(text, **kwargs)
            except ValueError as err:
                return type(err).__name__, str(err)

        for path in sorted(pathlib.Path(__file__).parent.joinpath("fixtures").glob("echo_nlu*.jsonl")):
            for line in path.read_text().splitlines():
                text = json.loads(line)["text"]
                off = outcome(text)
                self.assertEqual(off, outcome(text, music=False))
                on = outcome(text, music=True)
                if on != off:
                    self.assertEqual(on[0], "music.play", text)
                    self.assertIsNone(off, text)

    def test_the_action_forms_offer_every_option(self):
        import pathlib
        import yaml

        forms = yaml.safe_load(
            (pathlib.Path(nlu.__file__).parent / "services.yaml").read_text()
        )
        with patch.object(nlu, "async_register_admin_service") as register:
            nlu.RoomPilot(self.r).register(Mock())
        for call in (self.register.call_args, register.call_args):
            options = {str(k) for k in call.kwargs["schema"].schema}
            self.assertEqual(set(forms[call.args[2]]["fields"]), options)

    async def test_local_music_setting_is_persisted_for_the_kitchen_only(self):
        await self.toggle(NS(data=dict(enabled=True, kitchen_local_music=True)))
        self.assertEqual(self.store.async_save.call_args.args[0], dict(enabled=True, kitchen_local_music=True))
        self.assertEqual([a for a, p in self.r.pilots.items() if p.local_music], ["kitchen"])
        self.assertTrue(self.r.pilot.status()["local_playback"])
        await self.toggle(NS(data=dict(enabled=True)))
        self.assertFalse(any(p.local_music for p in self.r.pilots.values()))
        await self.toggle(NS(data=dict(enabled=True, kitchen_local_music=True)))
        await self.toggle(NS(data=dict(enabled=False)))
        self.assertFalse(any(p.local_music for p in self.r.pilots.values()))
        pilot = nlu.RoomPilot(self.r)
        with patch.object(nlu, "async_register_admin_service") as register:
            pilot.register(Mock())
        callback = register.call_args.args[3]
        await callback(NS(data={"enabled": True, "local_music": True}))
        self.assertTrue(pilot.local_music and pilot.enabled)
        self.assertFalse(pilot.household_readings)
        await callback(NS(data={"enabled": True}))
        self.assertFalse(pilot.local_music)
        await callback(NS(data={"enabled": True, "local_music": True}))
        await callback(NS(data={"enabled": False}))
        self.assertFalse(pilot.local_music)

    async def test_local_music_plays_through_the_tool_path(self):
        self.music_setup()
        for phrase, uri, kind in (
            ("Alexa, play songs by Private Band.", "library://artist/7", "artist"),
            ("Play the album Hidden Record by Private Band", "library://album/8", "album"),
            ("Play Quiet Hours by Private Band please", "library://track/9", "track"),
        ):
            self.call.reset_mock()
            self.assertEqual(await self.say(phrase), "OK.", self.room.telemetry.rows[-1])
            await self.room.radio_task
            services = self.services()
            self.assertEqual(services.count("play_media"), 1)
            self.assertTrue(all(s == "search" for s in services[:-1]))
            self.assertTrue(self.call.await_args_list[0].args[2]["library_only"])
            play = self.call.await_args
            self.assertEqual(play.args[2], dict(entity_id=self.player, media_id=uri,
                                               enqueue="replace", media_type=kind))
            row = self.room.telemetry.rows[-1]
            self.assertEqual((row["route"], row["intent"], row["reason"]), ("direct", "music.play", "action"))
            fields = row["music"][0]
            self.assertIn("dispatch_ms", fields)
            self.assertEqual(fields["outcome"], "accepted")
            self.assertNotIn("private", str(row).lower())
            self.assertNotIn("library://", str(row))
        self.assertEqual(self.room.counts, dict(direct=3, fallback=0, failed=0))

    async def test_local_music_defers_before_any_write(self):
        self.music_setup()
        # A miss, an ambiguity and a different artist all reach the model with nothing written.
        self.items["artists"] = []
        self.assertIsNone(await self.say("Play songs by Private Band"))
        self.assertEqual(self.room.telemetry.rows[-1]["reason"], "no_match")
        self.items["artists"] = [{"name": "Private Band", "uri": "library://artist/7"},
                                 {"name": "Private Band", "uri": "library://artist/70"}]
        self.assertIsNone(await self.say("Play songs by Private Band"))
        self.items["tracks"][0]["artists"] = [{"name": "Someone Else"}]
        self.assertIsNone(await self.say("Play Quiet Hours by Private Band"))
        # An album name that only matches a saved station never plays the station.
        self.items["albums"] = []
        self.items["radio"] = [{"name": "Hidden Record", "uri": "library://radio/5"}]
        self.assertIsNone(await self.say("Play the album Hidden Record"))
        self.assertEqual(self.room.telemetry.rows[-1]["reason"], "media_type")
        self.assertNotIn("play_media", self.services())
        self.assertNotIn("shuffle_set", self.services())
        # Denied, unavailable or reassigned speakers never search.
        self.call.reset_mock()
        self.hass.auth = NS(async_get_user=AsyncMock(return_value=NS(
            permissions=NS(check_entity=lambda e, policy: e != self.player))))
        self.assertIsNone(await self.say("Play songs by Private Band", user="denied"))
        self.hass.auth = NS(async_get_user=AsyncMock(return_value=None))
        self.states[self.player] = NS(state="unavailable", attributes={})
        self.assertIsNone(await self.say("Play songs by Private Band"))
        self.call.assert_not_awaited()
        self.assertEqual(self.room.counts["direct"] + self.room.counts["failed"], 0)

    async def test_local_music_room_change_during_search_defers(self):
        self.music_setup()
        items = dict(self.items)

        async def moving(domain, service, data, **kwargs):
            if service == "search":
                self.states[self.native].attributes["group_members"] = ["media_player.elsewhere"]
                return {"artists": items["artists"]}
            return None

        self.call.side_effect = moving
        self.assertIsNone(await self.say("Play songs by Private Band"))
        self.assertNotIn("play_media", self.services())
        self.assertEqual(self.room.last["route"], "fallback")

    async def test_local_music_slow_search_is_cancelled_and_deferred(self):
        from custom_components.echo_experience import local_music

        self.music_setup()
        gate = asyncio.Event()

        async def slow(domain, service, data, **kwargs):
            await gate.wait()
            return {"artists": self.items["artists"]}

        self.call.side_effect = slow
        with patch.object(local_music, "RESOLVE_WAIT", 0.05):
            self.assertIsNone(await self.say("Play songs by Private Band"))
        self.assertEqual(self.room.telemetry.rows[-1]["reason"], "timeout")
        self.assertTrue(self.room.radio_task.cancelled())
        gate.set()
        await asyncio.sleep(0)
        self.assertNotIn("play_media", self.services())

    async def test_local_music_failure_after_dispatch_never_retries(self):
        self.music_setup()
        searches = self.call.side_effect

        async def failing(domain, service, data, **kwargs):
            if service == "play_media":
                raise TimeoutError
            return await searches(domain, service, data, **kwargs)

        self.call.side_effect = failing
        self.assertIn("couldn't confirm", await self.say("Play songs by Private Band"))
        self.assertEqual(self.services().count("play_media"), 1)
        self.assertEqual(self.room.last["route"], "failed")
        self.assertEqual(self.room.counts["fallback"], 0)
        self.assertEqual(self.room.telemetry.rows[-1]["music"][0]["outcome"], "unconfirmed")

    def test_released_recognition_is_unchanged(self):
        """What release 0.24.0 recognized in its own test phrases, recorded from that release."""
        import json
        from pathlib import Path

        table = json.loads((Path(__file__).parent / "fixtures" / "kitchen_recognition_0_24.json").read_text())
        self.assertGreater(len(table), 80)
        for text, rooms in table.items():
            for room, expected in rooms.items():
                for music in (False, True):
                    got = nlu.recognize(text, room, music=music)
                    self.assertEqual(got and [got[0], repr(got[1])], expected, (text, room, music))

    def shuffling_player(self, shuffle=False):
        self.states[self.player] = NS(state="playing", attributes=dict(supported_features=32768, shuffle=shuffle))

    async def test_local_music_checks_before_the_shuffle_write_and_again_before_play(self):
        self.music_setup()
        self.shuffling_player()
        self.assertEqual(await self.say("Play songs by Private Band"), "OK.")
        await self.room.radio_task
        writes = [s for s in self.services() if s != "search"]
        self.assertEqual(writes, ["shuffle_set", "play_media"])
        # A match of another kind and an ambiguity are refused before the shuffle write too.
        self.call.reset_mock()
        self.shuffling_player(shuffle=True)
        self.items["albums"] = []
        self.items["radio"] = [{"name": "Hidden Record", "uri": "library://radio/5"}]
        self.assertIsNone(await self.say("Play the album Hidden Record"))
        self.items["artists"] = self.items["artists"] + [{"name": "Private Band", "uri": "library://artist/70"}]
        self.shuffling_player()
        self.assertIsNone(await self.say("Play songs by Private Band"))
        self.assertEqual([s for s in self.services() if s != "search"], [])

    async def test_local_music_refused_after_the_shuffle_write_is_not_handed_over(self):
        self.music_setup()
        self.shuffling_player()
        searches = self.call.side_effect

        async def leaving(domain, service, data, **kwargs):
            if service == "shuffle_set":
                # The speaker drops out while the first write is in flight.
                self.states[self.player] = NS(state="unavailable", attributes={})
            return await searches(domain, service, data, **kwargs)

        self.call.side_effect = leaving
        self.assertIn("couldn't confirm", await self.say("Play songs by Private Band"))
        self.assertEqual([s for s in self.services() if s != "search"], ["shuffle_set"])
        self.assertEqual((self.room.last["route"], self.room.counts["fallback"]), ("failed", 0))
        self.assertEqual(self.room.telemetry.rows[-1]["music"][0]["outcome"], "unconfirmed")

    async def test_local_music_search_that_ignores_cancellation_cannot_write(self):
        from custom_components.echo_experience import local_music

        self.music_setup()
        self.shuffling_player()
        gate, ignored = asyncio.Event(), []

        async def stubborn(domain, service, data, **kwargs):
            if service == "search" and not ignored:
                try:
                    await gate.wait()
                except asyncio.CancelledError:
                    ignored.append(True)
            return {"artists": self.items["artists"]} if service == "search" else None

        self.call.side_effect = stubborn
        with patch.object(local_music, "RESOLVE_WAIT", 0.05):
            self.assertIsNone(await self.say("Play songs by Private Band"))
        await asyncio.sleep(0.05)
        self.assertTrue(ignored)
        self.assertTrue(self.room.radio_task.done())
        self.assertEqual([s for s in self.services() if s != "search"], [])
        self.assertEqual(self.room.telemetry.rows[-1]["reason"], "timeout")
        self.assertEqual(self.room.counts, dict(direct=0, fallback=1, failed=0))

    async def test_a_write_hook_is_consulted_without_a_timing(self):
        self.music_setup()
        self.shuffling_player()
        seen = []

        def refuse(kind):
            seen.append(kind)
            raise ValueError("refused")

        with self.assertRaises(ValueError):
            await self.r.music(self.dots["bedroom"], dict(action="play", media_type="artist", query="Private Band"),
                               on_write=refuse)
        self.assertEqual(seen, ["artist"])
        self.assertEqual([s for s in self.services() if s != "search"], [])

    async def test_local_music_early_ack_late_failure_and_overlap(self):
        self.music_setup()
        searches = self.call.side_effect
        gate = asyncio.Event()

        async def slow(domain, service, data, **kwargs):
            if service == "play_media":
                await gate.wait()
                raise TimeoutError
            return await searches(domain, service, data, **kwargs)

        self.call.side_effect = slow
        self.items["radio"] = [self.station]
        self.assertEqual(await self.say("Play songs by Private Band"), "OK.")
        fields = self.room.telemetry.rows[-1]["music"][0]
        self.assertTrue(fields["early_ack"])
        self.assertIn("already starting", await self.say("Play the album Hidden Record by Private Band"))
        self.assertIn("already starting", await self.say("play Private FM"))
        gate.set()
        await self.room.radio_task
        self.assertEqual(fields["outcome"], "unconfirmed")
        self.assertEqual(self.services().count("play_media"), 1)
        self.assertEqual(self.services().count("announce"), 1)
        self.assertEqual(self.call.await_args.args[2]["entity_id"], self.dots["bedroom"]["satellite"])
        self.assertEqual(self.room.counts["fallback"], 0)
