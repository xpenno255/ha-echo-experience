"""Exercise the Assist tool, including requests from another room."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from homeassistant.components.conversation.chat_log import current_chat_log

import custom_components.echo_experience as ee
from custom_components.echo_experience import lighting


class LightingTest(IsolatedAsyncioTestCase):
    def setUp(self):
        config = json.loads((Path(__file__).parents[1] / 'profiles.json').read_text())
        self.show = next(p for p in config['devices'] if p['id'] == 'echo_show_8')
        self.helper = 'input_boolean.study_lights_override'
        self.states = {}
        self.entities = {}
        self.calls = []
        self.triggers = []
        self.automation = 'automation.auto_bedroom_lights'
        self.context = NS(user_id=None)
        self.hass = NS(states=NS(get=self.states.get), services=NS(async_call=self.service),
                       config_entries=NS(async_entries=lambda _: []))
        for device, area in [('desk', 'study'), ('second', 'study'), ('other', 'studio'),
                             ('sofa', 'living_room'), ('bed', 'bedroom'), ('hall', 'hall')]:
            satellite = 'assist_satellite.' + device
            config['devices'].append(dict(id=device, screenless=True, device_id=device,
                area_id=area, satellite=satellite, weather='weather.home', music_player=None))
            self.entities[satellite] = NS(device_id=device, area_id=area, domain='assist_satellite', disabled_by=None)
        self.runtime = ee.Experience(self.hass, ee.room_config(config, {}))
        self.controllers = {}
        for area in ('study', 'studio', 'living_room'):
            rule = self.runtime.lighting_rules[area]
            self.controllers[area] = rule.pop('automation')  # Also cover older helper-only profiles.
            rule['settle_seconds'] = 0
        for entity, area in [('light.study', 'study'), ('light.studio_lights', 'studio'), (self.helper, None),
                             ('light.living_room_lights_all', 'living_room'), ('light.bedroom', 'bedroom'),
                             ('input_boolean.studio_lights_override', None), ('input_boolean.living_room_lights_override', None),
                             ('input_select.bedroom_lights_mode', 'bedroom'), ('light.hall', 'hall')]:
            self.add(entity, area)
        self.states['input_select.bedroom_lights_mode'].attributes['options'] = ['on', 'off', 'reading']
        self.add(self.automation, 'bedroom')
        self.states[self.automation].state = 'on'
        registry = NS(entities=self.entities, async_get=self.entities.get)
        self.enterContext(patch.object(ee.er, 'async_get', return_value=registry))
        self.enterContext(patch.object(ee.er, 'async_get_effective_area_id', side_effect=lambda h, e: e.area_id))
        self.exposed = self.enterContext(patch.object(ee, 'async_should_expose', return_value=True))
        areas = [NS(id=a, aliases=set(), name=a.replace('_', ' ').title())
                 for a in ('study', 'studio', 'kitchen', 'living_room', 'bedroom', 'hall')]
        self.enterContext(patch.object(lighting.ar, 'async_get', return_value=NS(async_list_areas=lambda: areas)))

    def add(self, entity, area):
        self.entities[entity] = NS(entity_id=entity, area_id=area, disabled_by=None,
                                   domain=entity.split('.')[0], platform='group', aliases=[])
        self.states[entity] = NS(state='off', attributes={})

    async def service(self, domain, service, data, *, blocking, context):
        self.assertIs(context, self.context)
        entity = data['entity_id']
        if domain == 'automation':
            self.assertFalse(blocking)
            self.assertEqual((service, entity, data['skip_condition']), ('trigger', self.automation, False))
            self.triggers.append(data['variables']['echo_lights'])
            return
        self.assertTrue(blocking)
        self.calls.append((entity, service, data.get('brightness_pct')))
        await asyncio.sleep(0)
        self.states[entity].state = data.get('option', service.removeprefix('turn_'))
        if entity == self.helper:
            # The motion automation reapplies off when the room is vacant.
            self.states['light.study'].state = 'off'

    async def ask(self, action, text='Turn off the lights', device='desk', error=False, **args):
        ctx = NS(device_id=device, context=self.context)
        api = await ee.ExperienceAPI(self.hass, self.runtime).async_get_api_instance(ctx)
        tool = next(t for t in api.tools if t.name == 'echo_lights')
        with current_chat_log.set(NS(content=[NS(role='user', content=text)])):
            data, failed = await tool.run(NS(tool_args=dict(action=action, **args)), ctx)
        self.assertEqual(failed, error, data)

    async def test_off_when_dark_repeated_then_brightness_from_another_dot(self):
        await self.ask('off')
        self.assertEqual(self.states[self.helper].state, 'on')
        await self.ask('off')
        await self.ask('on', 'Set lights to 50%', 'second', brightness_pct=50)
        self.assertEqual(self.calls, [(self.helper, 'turn_on', None), ('light.study', 'turn_off', None),
            ('light.study', 'turn_off', None), (self.helper, 'turn_off', None), ('light.study', 'turn_on', 50)])
        self.assertEqual(self.states[self.helper].state, 'off')
        self.assertEqual(self.states['light.study'].state, 'on')

    async def test_exposed_alias_and_individual_light(self):
        self.entities['light.study'].aliases = ['Office Lights']
        await self.ask('off', 'Turn off Office Lights')
        self.assertEqual(self.states[self.helper].state, 'on')
        self.add('light.desk', 'study')
        self.entities['light.desk'].aliases = ['Reading Lamp']
        self.calls.clear()
        await self.ask('on', 'Turn on the reading lamp')
        self.assertEqual(self.calls, [('light.desk', 'turn_on', None)])
        self.assertEqual(self.states[self.helper].state, 'on')
        self.entities['light.desk'].aliases = ['Office Lights']
        await self.ask('on', 'Turn on office lights', error=True)
        await self.ask('off', "Don't turn the lights off", error=True)
        self.assertEqual(len(self.calls), 1)

    async def test_named_room_requires_utterance_and_uses_target_helper(self):
        await self.ask('off', 'Turn the Study lights off', 'other', room='study')
        self.assertEqual([x[0] for x in self.calls], [self.helper, 'light.study'])
        await self.ask('on', 'Turn on the lights in the Study', 'other')
        self.assertEqual(self.states[self.helper].state, 'off')
        self.calls.clear()
        await self.ask('off', device='other', room='study', error=True)
        await self.ask('off', 'Turn off the lights so I can study', 'other', error=True)
        await self.ask('on', 'Are the lights on?', error=True)
        await self.ask('on', 'Turn on the Studio and Study lights', error=True)
        await self.ask('on', 'Turn on the Kitchen lights', error=True)
        self.assertFalse(self.calls)
        await self.ask('off', device='hall')
        self.assertEqual(self.calls, [('light.hall', 'turn_off', None)])

    async def test_local_off_and_named_brightness_use_same_room_controller(self):
        for device, area, light in [('desk', 'study', 'light.study'),
                                    ('sofa', 'living_room', 'light.living_room_lights_all'),
                                    ('other', 'studio', 'light.studio_lights')]:
            with self.subTest(area=area):
                self.calls.clear()
                self.triggers.clear()
                self.automation = self.controllers[area]
                self.runtime.lighting_rules[area]['automation'] = self.automation
                self.add(self.automation, area)
                self.states[self.automation].state = 'on'
                helper = f'input_boolean.{area}_lights_override'
                await self.ask('off', device=device)
                self.assertEqual(self.states[helper].state, 'on')
                await self.ask('on', f"Set the {area.replace('_', ' ')} lights to 40%", 'bed',
                               room=area, brightness_pct=40)
                self.assertEqual(self.calls, [(helper, 'turn_on', None), (helper, 'turn_off', None)])
                self.assertEqual(self.triggers, [{'entity_id': light, 'action': 'off'},
                                                 {'entity_id': light, 'action': 'on', 'brightness_pct': 40}])

    async def test_bedroom_redundant_quotes_reach_controller_once(self):
        await self.ask('"on"', 'Alexa, turn on bedroom lights.', 'bed', room='"bedroom"')
        self.assertEqual(self.triggers, [{'entity_id': 'light.bedroom', 'action': 'on'}])
        await self.ask('on', 'Set the bedroom lights to 40%', 'desk', room='"bedroom"', brightness_pct='"40"')
        self.assertEqual(self.triggers[-1], {'entity_id': 'light.bedroom', 'action': 'on', 'brightness_pct': 40})
        await self.ask('"off"', 'Turn off the lights', 'bed')
        self.assertEqual(self.triggers[-1], {'entity_id': 'light.bedroom', 'action': 'off'})
        self.assertEqual(len(self.triggers), 3)

    async def test_redundant_quotes_do_not_bypass_validation(self):
        for action, args in [
            ('"on', {}), ('on"', {}), ('""on""', {}), ('"toggle"', {}), ('" on "', {}),
            ('"on"', {'room': '"unknown"'}), ('"on"', {'room': '"bedroom" or "study"'}),
            ('"on"', {'room': '"study"'}), ('"on"', {'brightness_pct': '"101"'}),
            ('"on"', {'brightness_pct': '"40%"'}), ('"on"', {'brightness_pct': '"4_0"'}),
            ('"on"', {'extra': '"bedroom"'}),
        ]:
            with self.subTest(action=action, args=args):
                await self.ask(action, 'Turn on bedroom lights', 'bed', error=True, **args)
        await self.ask('"on"', 'Are the bedroom lights on?', 'bed', room='"bedroom"', error=True)
        self.exposed.return_value = False
        await self.ask('"on"', 'Turn on bedroom lights', 'bed', room='"bedroom"', error=True)
        self.assertFalse(self.calls or self.triggers)

    async def test_bedroom_uses_mode_and_preserves_reading_until_off(self):
        mode = self.states['input_select.bedroom_lights_mode']
        mode.state = 'reading'
        await self.ask('on', 'Dim the lights', 'bed', brightness_pct=35)
        self.assertEqual(mode.state, 'reading')
        await self.ask('off', 'Turn off the Bedroom lights', room='bedroom')
        self.assertEqual(mode.state, 'off')
        await self.ask('on', 'Turn on the lights', 'bed')
        self.assertEqual(mode.state, 'on')
        self.assertEqual([c[0] for c in self.calls], ['input_select.bedroom_lights_mode'] * 2)
        self.assertEqual(self.triggers, [
            {'entity_id': 'light.bedroom', 'action': 'on', 'brightness_pct': 35},
            {'entity_id': 'light.bedroom', 'action': 'off'},
            {'entity_id': 'light.bedroom', 'action': 'on'}])

    async def test_kitchen_show_and_named_kitchen_use_the_same_controller(self):
        helper = 'input_boolean.kitchen_lights_override'
        group = 'light.kitchen_diner_lights_all'
        self.automation = 'automation.kitchen_diner_lights_apply_mode'
        for entity in (group, helper, self.automation):
            self.add(entity, 'kitchen')
        self.states[self.automation].state = 'on'
        self.entities[self.show['satellite']] = NS(device_id=self.show['device_id'], area_id='kitchen',
                                                   domain='assist_satellite', disabled_by=None)
        await self.ask('off', device=self.show['device_id'])
        await self.ask('on', 'Set the Kitchen lights to 35 percent', 'desk', brightness_pct=35)
        self.assertEqual(self.calls, [(helper, 'turn_on', None), (helper, 'turn_off', None)])
        self.assertEqual(self.triggers, [{'entity_id': group, 'action': 'off'},
                                         {'entity_id': group, 'action': 'on', 'brightness_pct': 35}])

    async def test_repeated_and_named_voice_commands_retrigger_controller(self):
        await self.ask('on', 'Turn on the bedroom lights', 'desk')
        await self.ask('on', 'Turn on the lights', 'bed')
        self.runtime.assist_areas = set()
        await self.ask('on', 'Turn on the lights', 'bed')
        self.assertEqual(self.triggers, [{'entity_id': 'light.bedroom', 'action': 'on'}] * 3)
        self.assertEqual(self.calls, [('input_select.bedroom_lights_mode', 'select_option', None)])

    async def test_bedroom_checks_automation_before_mode_change(self):
        self.states[self.automation].state = 'off'
        await self.ask('on', 'Turn on the lights', 'bed', error=True)
        self.states[self.automation].state = 'on'
        self.entities[self.automation].area_id = 'study'
        await self.ask('on', 'Turn on the lights', 'bed', error=True)
        self.entities[self.automation].area_id = 'bedroom'
        self.context.user_id = 'limited'
        user = NS(permissions=NS(check_entity=lambda entity, policy: entity != self.automation))
        self.hass.auth = NS(async_get_user=AsyncMock(return_value=user))
        await self.ask('on', 'Turn on the lights', 'bed', error=True)
        self.assertFalse(self.calls or self.triggers)

    async def test_preflight_blocks_partial_changes(self):
        self.states[self.helper].state = 'unavailable'
        await self.ask('off', error=True)
        self.states[self.helper].state = 'off'
        self.entities[self.helper].area_id = 'studio'
        await self.ask('off', error=True)
        self.entities[self.helper].area_id = None
        self.exposed.return_value = False
        await self.ask('off', error=True)
        self.exposed.return_value = True
        self.context.user_id = 'limited'
        user = NS(permissions=NS(check_entity=lambda entity, policy: entity != self.helper))
        self.hass.auth = NS(async_get_user=AsyncMock(return_value=user))
        await self.ask('off', error=True)
        self.assertFalse(self.calls)

    async def test_helper_write_must_take_effect(self):
        self.hass.services.async_call = AsyncMock()
        await self.ask('off', error=True)
        self.assertEqual(self.hass.services.async_call.await_count, 1)

    async def test_simultaneous_commands_are_serialized_by_area(self):
        await asyncio.gather(self.ask('off'), self.ask('on', 'Turn on the lights', 'second'))
        self.assertEqual([x[1] for x in self.calls], ['turn_on', 'turn_off', 'turn_off', 'turn_on'])

    async def test_selector_modes_preserve_reading_and_zero_means_off(self):
        mode = 'input_select.study_mode'
        self.add(mode, 'study')
        self.states[mode].attributes['options'] = ['reading', 'normal', 'off']
        self.runtime.lighting_rules['study'].update(helper=mode, off_mode='off', on_mode='normal')
        await self.ask('on', 'Turn on the lights')
        self.assertEqual(self.states[mode].state, 'normal')
        self.states[mode].state = 'reading'
        await self.ask('on', 'Dim the lights', brightness_pct=32)
        self.assertEqual(self.states[mode].state, 'reading')
        await self.ask('on', 'Set lights to zero percent', brightness_pct=0)
        self.assertEqual(self.states[mode].state, 'off')
        self.assertEqual(self.states['light.study'].state, 'off')

    def test_pause_after_releasing_an_override(self):
        rules = ee.lighting_rules({'lighting_overrides': {'hall': {}, 'study': {'settle_seconds': 0}}})
        self.assertEqual([rules[a]['settle_seconds'] for a in ('hall', 'study')], [0.2, 0])

    def test_invalid_config(self):
        for rules in [[], {'study': {'helper': 'switch.study'}}, {'study': {'helper': 'input_select.mode'}},
                      {'study': {'automation': self.automation}},
                      {'study': {'light': 'light.study', 'automation': 'script.invalid'}},
                      {'study': {'settle_seconds': -1}}, {'study': {}, 'studio': {'helper': self.helper}}]:
            with self.subTest(rules=rules), self.assertRaises(ValueError):
                ee.lighting_rules({'lighting_overrides': rules})
