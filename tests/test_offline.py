"""A device that cannot be reached is named, and never confirmed."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import test_experience  # noqa: F401 - bootstraps the package exactly like the existing suites
from custom_components.echo_experience import offline
from custom_components.echo_experience.voice import answers, llm


def house(**names):
    states = {key.replace("__", "."): NS(state=state, attributes={"friendly_name": name}) for key, (name, state) in names.items()}
    return NS(states=NS(get=states.get), services=NS(has_service=lambda *a: True, async_call=AsyncMock()))


class WordingTest(unittest.TestCase):
    def test_is_or_are_and_the_name(self):
        for entity, name, said in (
            ("light.a", "Study Lights", "The Study Lights are offline."),
            ("light.a", "Govee Xmas Tree Lights", "The Christmas tree lights are offline."),
            ("light.a", "The Lamp", "The Lamp is offline."),
            ("media_player.a", "Study TV", "The Study TV is offline."),
            ("media_player.a", "Kitchen Sonos", "The Kitchen Sonos is offline."),
            ("climate.a", "Hall", "The Hall heating is offline."),
        ):
            self.assertEqual(offline.sentence(house(**{entity.replace(".", "__"): (name, "unavailable")}), [entity]), said)

    def test_several(self):
        home = house(light__a=("Hall Lamp", "unavailable"), light__b=("Study Lamp", "unavailable"), light__c=("Desk Lamp", "unavailable"))
        self.assertEqual(offline.sentence(home, ["light.a", "light.b"]), "The Hall Lamp and Study Lamp are offline.")
        self.assertEqual(offline.sentence(home, ["light.a", "light.b", "light.c"]), "The Hall Lamp, Study Lamp and Desk Lamp are offline.")

    def test_only_what_is_known_to_be_offline(self):
        home = house(light__a=("Lamp", "unknown"), light__b=("Lamp", "unavailable"))
        for entity in (None, "light.gone", "light.a"):
            self.assertNotIsInstance(offline.unusable(home, entity, "No."), offline.Offline)
        refused = offline.unusable(home, "light.b", "That speaker is unavailable")
        self.assertEqual((str(refused), refused.spoken), ("That speaker is unavailable", "The Lamp is offline."))


class ServiceTest(unittest.IsolatedAsyncioTestCase):
    async def ask(self, home, *ids):
        rows = [{"domain": "light", "service": "turn_on", "service_data": {"entity_id": i}} for i in ids]
        return await llm.run_services(home, {"list": rows}, {"light.a", "light.b"}, None)

    async def test_an_offline_device_is_not_confirmed(self):
        home = house(light__a=("Hall Lamp", "unavailable"), light__b=("Study Lamp", "on"))
        result = await self.ask(home, "light.a")
        self.assertEqual(result["say"], "The Hall Lamp is offline.")
        home.services.async_call.assert_not_awaited()
        # The rest of the request is still carried out.
        for ids in (("light.a", "light.b"), ("light.a, light.b",)):
            home.services.async_call.reset_mock()
            self.assertEqual((await self.ask(home, *ids))["say"], "The Hall Lamp is offline.")
            home.services.async_call.assert_awaited_once()
        self.assertEqual(await self.ask(home, "light.b"), {"success": True})

    def test_it_is_said_as_it_is(self):
        said = "The Hall Lamp is offline."
        for tool in ("echo_power", "echo_lights", "echo_music", "execute_services"):
            self.assertEqual(answers.sentence(tool, {}, {"error": "x", "say": said}, True), said)
        self.assertIsNone(answers.sentence("echo_power", {}, {"error": "x"}, True))
        self.assertEqual(answers.joined(["OK.", said]), said)
