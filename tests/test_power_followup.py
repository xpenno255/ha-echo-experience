"""Exercise the Echo Assistant path, including the real route, permission and room checks."""

from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.components import conversation

from custom_components.echo_experience.voice import agent, followup
from test_power import LIVING, TREE, PowerBase


class FollowupTest(PowerBase):
    def setUp(self):
        super().setUp()
        self.device = self.cfg["devices"][0]["device_id"]
        self.hass.data = {}
        self.hass.config = NS(path=lambda file: file)
        self.runtime.rooms = {}
        self.runtime.device_of = lambda e: None
        self.runtime.holds = None
        self.runtime.stop_route = None
        self.runtime.pilot_for = lambda p: None
        self.runtime.cookbook = None
        self.runtime.timers = lambda p: []
        self.runtime.ringing_timers = lambda p: []
        rule = self.runtime.lighting_rules["living_room"]
        for key in ("light", "helper", "automation"):
            entity = rule[key]
            self.entities[entity] = NS(entity_id=entity, area_id="living_room", disabled_by=None, aliases=[], platform="group")
            self.states[entity] = NS(state="on" if key == "automation" else "off", attributes={})
        self.agent = agent.EchoAssistant(self.runtime, NS(entry_id="test"))
        self.agent.hass = self.hass
        self.agent.entity_id = "conversation.echo_assistant"
        self.agent.trace.write = Mock()
        self.agent.brain.answer = AsyncMock(return_value="The lights are off.")
        self.enterContext(patch.object(agent.model, "settings", return_value=NS()))
        self.log = NS(content=[], conversation_id="kitchen")
        self.log.async_add_assistant_content_without_tools = self.log.content.append

    async def say(self, text, device=None):
        request = NS(text=text, device_id=device or self.device, satellite_id=None,
                     context=self.context, language="en")
        self.log.content.append(conversation.UserContent(content=text))
        result = await self.agent._async_handle_message(request, self.log)
        return result.response.speech["plain"]["speech"]

    async def pair(self, question, command, seconds, entity):
        self.call.reset_mock()
        self.agent.brain.answer.reset_mock()
        with patch.object(followup, "time", NS(monotonic=Mock(return_value=100))) as clock:
            await self.say(question)
            self.call.assert_not_awaited()
            clock.monotonic.return_value += seconds
            self.assertEqual(await self.say(command), "OK.")
        self.agent.brain.answer.assert_awaited_once()
        if entity == TREE:
            self.call.assert_awaited_once_with("light", "turn_on", {"entity_id": TREE},
                                               blocking=True, context=self.context)
        else:
            self.call.assert_awaited_once_with("automation", "trigger", {
                "entity_id": "automation.living_room_lights_apply_mode", "skip_condition": False,
                "variables": {"echo_lights": {"entity_id": entity, "action": "on"}}},
                blocking=False, context=self.context)

    async def test_kitchen_requests(self):
        for when, name, seconds, entity in (
            ("29 Dec 08:37", "Christmas tree", 6.77, TREE),
            ("31 Dec 11:46", "Christmas tree", 7.43, TREE),
            ("31 Dec 14:41", "living room", 6.30, "light.living_room_lights_all"),
        ):
            with self.subTest(when=when):
                await self.pair(f"Alexa, are the {name} lights on?", "Alexa, turn them on.", seconds, entity)

    async def test_singular_and_one_use(self):
        self.agent.brain.answer.return_value = "The TV is on."
        await self.say("Is the living room TV on?")
        self.assertEqual(await self.say("Switch it off please."), "OK.")
        self.assertEqual(await self.say("Turn it on."), followup.NAME_DEVICE)
        self.call.assert_awaited_once_with("media_player", "turn_off", {"entity_id": LIVING},
                                           blocking=True, context=self.context)

    async def test_no_guess(self):
        for question in ("Are they on?", "Is the TV on and are the Christmas lights off?",
                         "Are all lights on?", "Are the spare lights off?", "What's the weather?"):
            await self.say(question)
            self.assertEqual(await self.say("Turn them on."), followup.NAME_DEVICE)
        self.call.assert_not_awaited()

    async def test_only_the_last_turn_in_this_conversation(self):
        question = "Are the Christmas lights on?"
        await self.say(question)
        self.log.conversation_id = "different"
        self.assertEqual(await self.say("Turn them on."), followup.NAME_DEVICE)
        await self.say(question)
        await self.say("What time is it?")
        self.assertEqual(await self.say("Turn them on."), followup.NAME_DEVICE)
        with patch.object(followup, "WINDOW", -1):
            await self.say(question)
        self.assertEqual(await self.say("Turn them on."), followup.NAME_DEVICE)
        await self.say(question)
        self.assertEqual(await self.say("Turn them on.", "study"), followup.NAME_DEVICE)
        self.call.assert_not_awaited()

    async def test_recheck_exposure_and_permission(self):
        question = "Are the Christmas lights on?"
        await self.say(question)
        self.exposed.return_value = False
        self.assertNotEqual(await self.say("Turn them on."), "OK.")
        self.exposed.return_value = True
        self.context.user_id = "limited"
        self.hass.auth = NS(async_get_user=AsyncMock(return_value=NS(permissions=NS(check_entity=lambda *args: False))))
        await self.say(question)
        self.assertNotEqual(await self.say("Turn them on."), "OK.")
        self.hass.auth.async_get_user.assert_awaited_once_with("limited")
        self.call.assert_not_awaited()

    async def test_question_negation_and_extra_words_never_reuse_a_target(self):
        for words in ("Turn them on?", "Are they on?", "Don't turn them on.",
                      "Turn them on in ten minutes.", "Turn them on and turn the TV off."):
            with self.subTest(words=words):
                await self.say("Are the Christmas tree lights on?")
                await self.say(words)
                self.assertNotEqual(await self.say("Turn them on."), "OK.")
                self.call.assert_not_awaited()

    async def test_changed_target_is_never_substituted(self):
        self.entities[TREE].aliases.append("festive lights")
        await self.say("Are the festive lights on?")
        self.entities[TREE].aliases.clear()
        self.entities[LIVING].aliases.append("festive lights")
        self.assertEqual(await self.say("Turn them on."), followup.NAME_DEVICE)
        self.call.assert_not_awaited()

    async def test_no_context_from_failed_reply_or_unavailable_device(self):
        self.agent.brain.answer.return_value = "Something went wrong."
        await self.say("Are the Christmas lights on?")
        self.assertEqual(await self.say("Turn them on."), followup.NAME_DEVICE)
        self.agent.brain.answer.return_value = "The Christmas lights are off."
        await self.say("Are the Christmas lights on?")
        self.states[TREE].state = "unavailable"
        self.assertNotEqual(await self.say("Turn them on."), "OK.")
        self.call.assert_not_awaited()
