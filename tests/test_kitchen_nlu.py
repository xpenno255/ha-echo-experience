"""Exercise the Echo Home hook with no lights, timers or models on the network."""

from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from custom_components.echo_experience import kitchen_nlu as nlu
from custom_components.echo_experience.light_holds import LightHolds


class PilotTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.p = dict(
            id="echo_show_8",
            area_id="kitchen",
            device_id="show",
            satellite="assist_satellite.show",
            room_light="light.group",
            native=dict(device_id="native", satellite="assist_satellite.native"),
        )
        self.states = {
            "light.group": NS(state="off"),
            "climate.kitchen": NS(
                state="heat",
                attributes={"temperature_unit": "\u00b0C", "current_temperature": 19.5},
            ),
        }
        self.hass = NS(
            states=NS(get=self.states.get), auth=NS(async_get_user=AsyncMock())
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
            timer_manager=lambda: NS(is_timer_device=lambda device: device == "native"),
            timers=lambda p: [],
            ringing_timers=lambda p: [],
            timer_identity=lambda p, origin: p["native"],
            execute=AsyncMock(return_value={"status": "completed"}),
        )
        self.pilot = self.r.pilot = nlu.KitchenPilot(self.r)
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
        pilot = self.r.pilot = nlu.KitchenPilot(self.r)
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
        self.assertIn("5 minutes", await self.say("Start a five-minute timer"))
        self.assertEqual(
            self.r.execute.call_args.args[2], {"operation": "start", "seconds": 300}
        )
        self.r.timers = lambda p: [{"seconds_left": 92, "is_active": True}]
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
