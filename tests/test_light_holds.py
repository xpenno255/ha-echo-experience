"""Exercise kitchen holds with the real kitchen blueprint and simulated outputs."""

from datetime import datetime
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace as NS
import time
from unittest import IsolatedAsyncioTestCase, TestCase
from zoneinfo import ZoneInfo

from custom_components.echo_experience.light_holds import LightHolds, parse

ROOT = Path(__file__).resolve().parents[1]
lighting = ROOT / "room_lighting"
if not lighting.is_dir():
    lighting = ROOT.parent / "room_lighting"
fixture = lighting / "tests" / "test_room_lighting_v2.py"
if not fixture.is_file():
    raise ImportError("Clone xpenno255/ha-room-lighting into ../room_lighting for kitchen tests")
spec = importlib.util.spec_from_file_location("kitchen", fixture)
kitchen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kitchen)

ROOMS = json.loads((ROOT / "profiles.json").read_text())[
    "lighting_holds"
]
NOW = datetime(2026, 12, 15, 20, 30, tzinfo=ZoneInfo("Europe/London"))


class Speech(TestCase):
    def test_examples(self):
        for room in ROOMS:
            self.assertEqual(
                parse(
                    f"keep the {room.replace('_', ' ')} lights off for 45 minutes",
                    "kitchen",
                    ROOMS,
                    NOW,
                ),
                (room, "off", NOW.timestamp() + 2700),
            )
        self.assertEqual(
            parse("Leave the lights on for an hour and a half", "kitchen", ROOMS, NOW),
            ("kitchen", "on", NOW.timestamp() + 5400),
        )
        self.assertEqual(
            parse("Keep the kitchen lights off until nine am", "kitchen", ROOMS, NOW),
            ("kitchen", "off", NOW.timestamp() + 45000),
        )
        self.assertEqual(
            parse("Extend the lighting override by an hour", "kitchen", ROOMS, NOW),
            ("kitchen", "extend", 3600),
        )
        self.assertEqual(
            parse("How long are the lights staying off?", "kitchen", ROOMS, NOW),
            ("kitchen", "status", None),
        )
        self.assertEqual(
            parse("Cancel the kitchen lighting override", "kitchen", ROOMS, NOW),
            ("kitchen", "auto", None),
        )
        self.assertEqual(
            parse("Keep the lights on", "kitchen", ROOMS, NOW), ("kitchen", "on", None)
        )

    def test_ordinary_and_ambiguous(self):
        self.assertEqual(
            parse("keep the lights off until nine thirty am", "kitchen", ROOMS, NOW),
            ("kitchen", "off", NOW.timestamp() + 46800),
        )
        self.assertIsNone(parse("keep it off for ten minutes", "kitchen", ROOMS, NOW))
        for text in ("turn off the lights and set a timer for ten minutes", "Turn off the kitchen lights, set a timer for ten minutes and stop the music"):
            self.assertIsNone(parse(text, "kitchen", ROOMS, NOW), text)
        for text in ("turn off the kitchen and hall lights for ten minutes", "turn off the lights and turn on the lamp for ten minutes"):
            with self.assertRaises(ValueError, msg=text):
                parse(text, "kitchen", ROOMS, NOW)
        with self.assertRaises(ValueError):
            parse("keep the lights on for -5 minutes", "kitchen", ROOMS, NOW)
        self.assertEqual(
            parse("turn off the lights", "kitchen", ROOMS, NOW),
            ("kitchen", "power_off", None),
        )
        for text in [
            "set a timer for one hour",
            "are the lights off",
            "turn the TV on",
        ]:
            self.assertIsNone(parse(text, "kitchen", ROOMS, NOW))
        for text in [
            "keep the mystery lights on for 5 minutes",
            "keep the lights on until 9",
            "keep the lights on for zero minutes",
            "keep the lights off for ten minutes and play music",
        ]:
            with self.assertRaises(ValueError):
                parse(text, "kitchen", ROOMS, NOW)


class ResetSpeech(TestCase):
    def ask(self, text, local="kitchen"):
        return parse(text, local, ROOMS, NOW)

    def test_this_room(self):
        for text in (
            "Reset the lights.", "Alexa, reset the lights", "reset lights", "Can you reset the light please", "reset the lighting",
            "Reset the lights in here", "Reset the lights to normal", "Restore the lights", "Revert the lights", "revert the lights back to default",
            "Put the lights back to normal", "Set the lights back to normal.", "turn the lights back to normal", "Put the lights back",
            "Set the lights back to the default scene", "Set the lights back to the current default scene", "set the lights to the default scene",
            "Lights back to normal", "Put the lights back to automatic", "change the lights back to their usual brightness",
        ):
            self.assertEqual(self.ask(text, "study"), ("study", "reset", None), text)

    def test_a_named_room(self):
        for text, room in (
            ("Reset the kitchen lights", "kitchen"), ("Put the living room lights back to normal", "living_room"),
            ("Reset the lights in the bedroom", "bedroom"), ("Set the lights in the lounge back to normal", "living_room"), ("Reset the hallway lights", "hall"),
        ):
            self.assertEqual(self.ask(text, "study"), (room, "reset", None), text)
        with self.assertRaises(ValueError):
            self.ask("Reset the lights", "loft")

    def test_other_requests(self):
        for text in (
            "Set the lights to normal", "Turn the lights back", "Put the lights back to thirty percent", "Reset the timer", "Reset the Christmas lights",
            "Reset the kitchen lights in the study", "Is the light back to normal?", "Reset the lights and play some music", "Don't reset the lights",
            "Play Back to Normal",
        ):
            self.assertIsNone(self.ask(text), text)
        self.assertEqual(self.ask("Put the lights back on"), None, "an ordinary switch, left to the light rules")
        self.assertEqual(self.ask("Cancel the lights hold"), ("kitchen", "auto", None))


class HoldTests(IsolatedAsyncioTestCase):
    start = kitchen.KitchenController.start
    service = kitchen.KitchenController.service
    state = kitchen.KitchenController.state
    set_state = kitchen.KitchenController.set_state
    voice = kitchen.KitchenController.voice

    async def asyncSetUp(self):
        self.assertEqual(ROOMS["kitchen"]["light"], kitchen.GROUP)
        self.assertEqual(ROOMS["kitchen"]["automation"], kitchen.CONTROLLER)
        await self.start()
        self.holds = LightHolds(NS(hass=self.hass), {"kitchen": ROOMS["kitchen"]})
        self.addCleanup(self.holds.close)

        async def off(call):
            self.hass.states.async_set(
                kitchen.GROUP, call.service.removeprefix("turn_")
            )

        self.hass.services.async_register("light", "turn_off", off)
        self.hass.services.async_register("light", "turn_on", off)

    async def test_hold_and_extend(self):
        end = time.time() + 600
        await self.holds.run("kitchen", "on", end, None)
        await self.set_state(kitchen.OCCUPANCY, "on")
        await self.set_state(kitchen.OCCUPANCY, "off")
        self.assertEqual(self.state(kitchen.GROUP), "on")
        self.assertEqual(self.state(kitchen.TIMER), "idle")
        await self.holds.run("kitchen", "extend", 300, None)
        self.assertEqual(self.holds.active["kitchen"]["until"], end + 300)
        await self.holds.run("kitchen", "auto", None, None)
        self.assertEqual(self.state(kitchen.GROUP), "off")
        self.assertEqual(self.state(kitchen.BLOCK), "off")

    async def test_late_on_report_after_vacant_expiry(self):
        await self.holds.run("kitchen", "on", time.time() + 60, None)
        await self.holds.run("kitchen", "auto", None, None)
        stamp = self.holds.kitchen_snapshot()
        self.assertTrue(stamp)
        await self.set_state(kitchen.GROUP, "on")
        await self.holds.check_vacancy(stamp)
        self.assertEqual(self.state(kitchen.GROUP), "off")
        await self.set_state(kitchen.OCCUPANCY, "on")
        self.calls.clear()
        await self.holds.check_vacancy(stamp)
        self.assertEqual(self.calls, [])

    async def test_replacement_and_voice(self):
        self.holds.runtime.profile_for_device = lambda device: {"area_id": "kitchen"}
        self.holds.runtime.voice_area = lambda *args, **kwargs: "kitchen"
        self.holds.runtime.lighting_rules = {"kitchen": {}}
        request = NS(
            device_id="kitchen", context=None, text="Keep the lights on for 30 minutes"
        )
        self.assertIn("staying on", await self.holds.voice(request))
        first = self.holds.pending["kitchen"]
        request.text = "Keep the kitchen lights off until cancelled"
        self.assertIn("until cancelled", await self.holds.voice(request))
        self.assertTrue(first.cancelled())
        await self.holds.reconcile("kitchen")
        self.assertEqual(self.state(kitchen.GROUP), "off")
        request.text = "Turn the lights on"
        self.assertIsNone(await self.holds.voice(request))
        await self.holds.replace_for_power(kitchen.GROUP)
        self.assertEqual(self.state("sensor.echo_hold_kitchen"), "auto")

    async def test_reset(self):
        """Back to the scheduled scene after a brightness, another mode, off, or a hold, seen by the sensor or not."""
        self.holds.runtime.profile_for_device = lambda device: {"area_id": device}
        self.holds.runtime.voice_area = lambda *args, **kwargs: "kitchen"
        self.holds.runtime.lighting_rules = {"kitchen": {}}
        request = NS(device_id="kitchen", context=None, text="Reset the lights")

        async def level():
            await self.voice("on", brightness_pct=30)

        async def mood():
            await self.service("select_option", kitchen.MODE, option="mood")

        async def off():
            await self.voice("off")

        async def hold():
            await self.holds.run("kitchen", "off", None, None)

        for present in ("on", "off"):
            for before in (level, mood, off, hold):
                with self.subTest(present=present, before=before.__name__):
                    await self.set_state(kitchen.OCCUPANCY, present)
                    await before()
                    await self.hass.async_block_till_done()
                    self.calls.clear()
                    self.assertEqual(await self.holds.voice(request), "Lights back to normal.")
                    await self.hass.async_block_till_done()
                    expected = kitchen.BRIGHT if self.state(kitchen.PLAN).removeprefix("manual/") == "normal" else kitchen.EVENING
                    self.assertEqual(self.calls[-1], (expected, 0.5))
                    self.assertEqual((self.state(kitchen.GROUP), self.state(kitchen.BLOCK)), ("on", "off"))
                    self.assertEqual(self.state("sensor.echo_hold_kitchen"), "auto")
                    self.assertEqual(self.state(kitchen.TIMER), "idle" if present == "on" else "active", "an empty room still goes off in the end")

    async def test_reset_from_another_room(self):
        """Nobody has said they are in it, so an empty room goes off."""
        self.holds.runtime.profile_for_device = lambda device: {"area_id": device}
        self.holds.runtime.voice_area = lambda *args, **kwargs: "study"
        self.holds.runtime.lighting_rules = {"kitchen": {}}
        request = NS(device_id="study", context=None, text="Reset the kitchen lights")
        for present, lights in (("on", "on"), ("off", "off")):
            await self.set_state(kitchen.OCCUPANCY, present)
            await self.voice("on", brightness_pct=30)
            self.assertEqual(await self.holds.voice(request), "Kitchen lights back to normal.")
            await self.hass.async_block_till_done()
            self.assertEqual(self.state(kitchen.GROUP), lights)

    async def test_restart_and_expire(self):
        await self.voice("off")
        self.assertEqual(self.state(kitchen.MODE), "off")
        end = time.time() + 600
        await self.holds.run("kitchen", "off", end, None)
        await self.set_state(kitchen.OCCUPANCY, "on")
        self.assertEqual(self.state(kitchen.GROUP), "off")
        self.holds.close()
        saved = LightHolds(NS(hass=self.hass), {"kitchen": ROOMS["kitchen"]})
        self.addCleanup(saved.close)
        await saved.start(NS(async_on_unload=lambda cb: None))
        await self.hass.async_block_till_done()
        self.assertEqual(saved.active["kitchen"]["until"], end)
        saved.active["kitchen"]["until"] = time.time() - 1
        await saved.reconcile("kitchen")
        await self.hass.async_block_till_done()
        self.assertEqual(self.state(kitchen.GROUP), "on")
        self.assertEqual(self.state(kitchen.BLOCK), "off")
        self.assertEqual(self.state(kitchen.MODE), self.state(kitchen.PLAN))
