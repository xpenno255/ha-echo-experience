"""Power commands use the spoken name and the registered satellite, never a guessed player."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.components.conversation.chat_log import current_chat_log
import custom_components.echo_experience as ee
from custom_components.echo_experience import power

STUDY = 'media_player.study_tv'
LIVING = 'media_player.lg_webos_smart_tv'
TREE = 'light.govee_xmas_tree_lights'


class PowerBase(IsolatedAsyncioTestCase):
    def setUp(self):
        self.cfg = json.loads((Path(__file__).parents[1] / 'profiles.json').read_text())
        entities = self.entities = {}
        self.states = {}
        self.areas = {}
        for area in ('study', 'living_room', 'studio'):
            self.areas[area] = NS(id=area, aliases=set(), name=area.replace('_', ' ').title())
            satellite = 'assist_satellite.' + area
            entities[satellite] = NS(area_id=area, device_id=area)
            self.cfg['devices'].append(dict(id=area, area_id=area, screenless=True, device_id=area,
                satellite=satellite, weather='weather.home', music_player=None))
        show = self.cfg['devices'][0]
        entities[show['satellite']] = NS(area_id=None, device_id=show['device_id'])
        for key, area, platform in [(STUDY, 'study', 'samsungtv'), (LIVING, 'living_room', 'webostv'),
                                    (TREE, 'living_room', 'govee_light_local')]:
            entities[key] = NS(area_id=area, platform=platform, disabled_by=None, aliases=[], config_entry_id=area)
            self.states[key] = NS(state='off', attributes={'device_class': 'tv', 'supported_features': 384})
        self.states[LIVING].attributes['friendly_name'] = 'LG webOS Smart TV'
        entities[LIVING].aliases = ['LG webOS Smart TV']
        for entity in entities.values():
            entity.disabled_by = None
        self.call = AsyncMock()
        self.hass = NS(services=NS(async_call=self.call), states=NS(get=self.states.get),
                       async_create_background_task=lambda work, name: asyncio.ensure_future(work),
                       config_entries=NS(async_entries=lambda _: [], async_get_entry=lambda _: None))
        self.runtime = ee.Experience(self.hass, ee.room_config(self.cfg, {}))
        self.context = NS(user_id=None)
        self.enterContext(patch.object(ee.er, 'async_get', return_value=NS(async_get=entities.get, entities=entities)))
        self.enterContext(patch.object(ee.er, 'async_get_effective_area_id', side_effect=lambda h, e: e.area_id))
        self.enterContext(patch.object(power.ar, 'async_get', return_value=NS(
            async_get_area=self.areas.get, async_list_areas=self.areas.values)))
        self.exposed = self.enterContext(patch.object(ee, 'async_should_expose', return_value=True))


class PowerTest(PowerBase):
    async def ask(self, text, device='study', target=None, action='on', tool='echo_power', **args):
        self.call.reset_mock()
        ctx = NS(device_id=device, context=self.context)
        if tool == 'echo_lights':
            args['action'] = action
        with current_chat_log.set(NS(content=[NS(role='user', content=text)])):
            api = await ee.ExperienceAPI(self.hass, self.runtime).async_get_api_instance(ctx)
            fn = next(t for t in api.tools if t.name == tool)
            result, failed = await fn.run(NS(tool_args=args), ctx)
        if not target:
            self.assertTrue(failed, (text, result))
            self.call.assert_not_awaited()
            return
        self.assertFalse(failed, (text, result))
        self.call.assert_awaited_once_with(target.split('.')[0], 'turn_' + action,
                                           {'entity_id': target}, blocking=True, context=self.context)
        self.exposed.assert_any_call(self.hass, 'conversation', target)

    async def test_edited_aliases_and_area(self):
        self.entities[LIVING].aliases.append('Lounge Telly')
        self.entities[TREE].aliases = ['Festive Lights']
        self.areas['living_room'].aliases.add('Lounge')
        await self.ask('Switch on the Lounge Telly', target=LIVING)
        await self.ask('Turn off the TV in the Lounge', target=LIVING, action='off')
        await self.ask('Put the festive lights on', target=TREE, tool='echo_lights')
        await self.ask('Turn on the festive lights', 'studio', TREE)
        self.runtime.assist_areas.remove('studio')
        await self.ask('Turn on the festive lights', 'studio')
        self.entities[TREE].aliases.clear()
        await self.ask('Put the festive lights on')
        self.entities[STUDY].aliases.append('Lounge Telly')
        await self.ask('Turn on the Lounge Telly')
        self.exposed.return_value = False
        await self.ask('Turn on the TV')

    def test_preview_is_read_only_and_scoped(self):
        self.hass.data = {ee.DOMAIN: self.runtime}
        conn = NS(user=NS(is_admin=True, permissions=NS(check_entity=lambda *args: True)),
                  send_result=Mock(), send_error=Mock())
        msg = dict(id=1, device='study', text='Turn on the TV', lookup=False)
        ee.ws_resolve(self.hass, conn, msg)
        self.assertEqual(conn.send_result.call_args.args[1]['entity_id'], STUDY)
        ee.ws_resolve(self.hass, conn, dict(msg, device='living_room'))
        self.assertEqual(conn.send_result.call_args.args[1]['entity_id'], LIVING)
        self.runtime.assist_areas.remove('living_room')
        ee.ws_resolve(self.hass, conn, dict(msg, device='living_room'))
        conn.send_error.assert_called_once()
        self.call.assert_not_called()

    async def test_room_and_names(self):
        await self.ask('Alexa, turn on the TV.', target=STUDY)
        await self.ask('Switch the telly off please', 'living_room', LIVING, 'off')
        await self.ask('Turn the Study TV off', 'living_room', STUDY, 'off')
        await self.ask('Turn on the TV in the living room', target=LIVING)
        await self.ask('Switch the television off in the Study', 'studio', STUDY, 'off')
        await self.ask('Turn on the L G T V', 'studio', LIVING)
        await self.ask('Turn on LG webOS Smart TV', target=LIVING)
        await self.ask('Could you please switch on the Samsung TV?', self.cfg['devices'][0]['device_id'], STUDY)

    async def test_tv_on_answers_before_its_wake_up_automation_ends(self):
        # 21 December 2026: the LG's wake-up automation held the answer for 4.6 s; it can wait 30 s for the TV.
        for outcome, spoken in ((None, 0), (TimeoutError, 1)):
            gate = asyncio.Event()

            async def service(domain, action, data, **kwargs):
                if action == 'turn_on':
                    await gate.wait()
                    if outcome:
                        raise outcome

            self.call.side_effect = service
            started = asyncio.get_running_loop().time()
            await self.ask('Turn on the TV', 'living_room', LIVING)
            self.assertLess(asyncio.get_running_loop().time() - started, 1)
            gate.set()
            for _ in range(5):
                await asyncio.sleep(0)
            said = [c.args[2] for c in self.call.await_args_list if c.args[1] == 'announce']
            self.assertEqual(len(said), spoken)
            # One attempt only, and the failure is spoken in the room that asked.
            self.assertEqual([c.args[1] for c in self.call.await_args_list].count('turn_on'), 1)
        self.assertEqual(said[0]['entity_id'], 'assist_satellite.living_room')
        self.assertIn("couldn't confirm", said[0]['message'])

    async def test_tv_that_refuses_at_once_is_reported_as_failed(self):
        self.call.side_effect = ValueError('off the network')
        ctx = NS(device_id='living_room', context=self.context)
        with current_chat_log.set(NS(content=[NS(role='user', content='Turn on the TV')])):
            api = await ee.ExperienceAPI(self.hass, self.runtime).async_get_api_instance(ctx)
            result, failed = await next(t for t in api.tools if t.name == 'echo_power').run(NS(tool_args={}), ctx)
        self.assertTrue(failed, result)
        self.call.assert_awaited_once()

    async def test_living_room_transcripts(self):
        await self.ask("I'd like to turn on Christmas lights.", 'living_room', TREE)
        await self.ask('Alexa, turn on Christmas tree lights.', 'living_room', TREE)
        await self.ask("I'd like to turn off Christmas lights.", 'living_room', TREE,
                       'off', tool='echo_lights')

    async def test_conversational_power_requests(self):
        for name, target in [('TV', LIVING), ('Study TV', STUDY), ('LG TV', LIVING),
                             ('Christmas lights', TREE), ('Xmas lights', TREE),
                             ('Christmas tree lights', TREE), ('Xmas tree lights', TREE)]:
            for action in ('on', 'off'):
                for text in (
                    f"I'd like to turn {action} the {name}.",
                    f"Alexa, I\u2019d like to switch the {name} {action}, please.",
                    f'I would like to power {action} the {name}.',
                    f'Can we put the {name} {action}?',
                    f"Let's turn the {name} {action}.",
                    f'Would you mind switching {action} the {name}?',
                    f'Do you mind turning the {name} {action}?',
                    f'Put the {name} {action}.',
                ):
                    with self.subTest(text=text):
                        await self.ask(text, 'living_room', target, action)
        await self.ask('Could we please put the TV on in the Study?', 'studio', STUDY)
        await self.ask('Lets put on the telly', target=STUDY)
        await self.ask('Would you mind putting the Samsung TV off?', 'studio', STUDY, 'off')

    async def test_conversational_requests_require_one_clear_action(self):
        for text in (
            "I'd like to know if the TV is on.",
            "I'd like to know how to turn on Christmas lights.",
            "I'd like to turn the TV on later.",
            "Let's not turn off the LG TV.",
            "Would you mind not switching on Christmas lights?",
            "Can we check if the Christmas lights are off?",
            "Can we put the TV on and the Christmas lights off?",
            "Don't put the Christmas lights on.",
            "Put the TV on or off.",
            "Would you mind switching off both TVs?",
        ):
            with self.subTest(text=text):
                await self.ask(text)
        await self.ask("I'd like to turn on the TV.", 'studio')
        await self.ask("Let's not switch off Christmas lights.", tool='echo_lights')

    async def test_fail_closed(self):
        for text in ('Is the TV on?', 'Turn off the bedroom TV', 'Turn on both TVs',
                     'Turn on the Study TV and the LG TV', 'Turn off the TV lights',
                     'Do not turn on the TV', 'Are the Christmas lights off?', ''):
            await self.ask(text)
        await self.ask('Turn on the TV', 'studio')
        await self.ask('Turn on the TV', self.cfg['devices'][0]['device_id'])
        await self.ask('Turn on the TV', entity_id=LIVING)
        self.entities[LIVING].area_id = 'study'
        await self.ask('Turn on the TV')
        await self.ask('Turn on the Samsung TV', target=STUDY)
        self.entities['assist_satellite.study'].area_id = 'studio'
        await self.ask('Turn on the TV')

    async def test_unassigned_spare_needs_a_named_target(self):
        self.runtime.profile('studio')['area_id'] = None
        self.entities['assist_satellite.studio'].area_id = None
        await self.ask('Turn on the TV', 'studio')
        await self.ask('Turn on the LG TV', 'studio', LIVING)
        await self.ask('Turn on the Xmas lights', 'studio', TREE)

    async def test_tree_is_separate_from_room_lights(self):
        for alias in ('Xmas lights', 'Xmas tree lights', 'Christmas lights', 'Christmas tree lights',
                      'X-mas tree lights', 'Govee Xmas tree lights'):
            await self.ask('Turn on the ' + alias, 'studio', TREE)
            await self.ask('Switch the ' + alias + ' off', 'living_room', TREE, 'off')
        await self.ask('Turn on the Christmas lights', 'study', TREE, tool='echo_lights')
        self.entities[TREE].platform = 'govee'
        await self.ask('Turn off the Xmas lights')

    async def test_availability_feature_exposure_and_permission(self):
        self.states[STUDY].attributes['supported_features'] = 256
        await self.ask('Turn on the TV')
        await self.ask('Turn off the TV', target=STUDY, action='off')
        self.states[STUDY].state = 'unavailable'
        await self.ask('Turn off the TV')
        self.exposed.return_value = False
        await self.ask('Turn off the LG TV')
        self.exposed.return_value = True
        self.context.user_id = 'limited'
        self.hass.auth = NS(async_get_user=AsyncMock(return_value=NS(permissions=NS(check_entity=lambda e,p: False))))
        await self.ask('Turn on the LG TV')
        await self.ask('Turn off the Christmas lights')
