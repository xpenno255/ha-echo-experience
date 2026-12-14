"""Exercise the deployed room controller actions with simulated services and short delays."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase

from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA, PLATFORM_SCHEMA
from homeassistant.components.blueprint.models import Blueprint, BlueprintInputs
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers.script import Script
from homeassistant.util.yaml import load_yaml

ROOT = Path(__file__).parents[1]
AUTO = ROOT / 'automations'
RULES = json.loads((ROOT / 'profiles.json').read_text())['lighting_overrides']


class RoomLightsTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.hass = HomeAssistant(self.enterContext(TemporaryDirectory()))
        self.calls = []
        self.events = []
        self.hass.bus.async_listen('echo_experience_living_room_lights', lambda e: self.events.append(e.data))

        async def capture(call):
            targets = call.data['entity_id']
            self.calls.append((call.service, targets[0] if len(targets) == 1 else targets, call.data.get('brightness_pct')))

        for domain, service in [('light', 'turn_on'), ('light', 'turn_off'), ('scene', 'turn_on')]:
            self.hass.services.async_register(domain, service, capture)
        self.set = self.hass.states.async_set
        self.set('input_boolean.holiday_mode', 'off')

    def controller(self, room, *, timer=False):
        group = RULES[room]['light']
        self.set(f'input_select.{room}_lights_mode', 'normal', {'options': ['normal']})
        self.set(f'input_boolean.{room}_lights_override', 'off')
        self.set(f'binary_sensor.{room}_occupancy', 'off')
        if room == 'living_room':
            name = 'living_room_lights_vacancy_off' if timer else 'living_room_lights_apply_mode'
            config = load_yaml(str(AUTO / (name + '.yaml')))
            if timer:
                delay, = [a['delay'] for a in config['actions'] if 'delay' in a]
                self.assertEqual(delay.pop('seconds'), 60)
                delay['milliseconds'] = 100
        else:
            bp = Blueprint(load_yaml(str(AUTO / 'room_lighting.yaml')), schema=AUTOMATION_BLUEPRINT_SCHEMA)
            inputs = BlueprintInputs(bp, load_yaml(str(AUTO / (room + '_lights.yaml'))))
            inputs.validate()
            self.assertEqual(inputs.inputs['voice_light'], group)
            self.assertEqual(inputs.inputs['vacancy_delay'], 15 if room == 'studio' else 60)
            config = inputs.async_substitute()
            config['variables']['vacancy_delay'] = 0.1
        cfg = PLATFORM_SCHEMA(config)
        script = Script(self.hass, cfg['actions'], cfg['alias'], 'automation', script_mode=cfg['mode'])

        async def run(action=None, brightness=None, trigger=None):
            values = {'trigger': trigger or {'platform': None}}
            if action:
                values['echo_lights'] = {'entity_id': group, 'action': action}
                if brightness:
                    values['echo_lights']['brightness_pct'] = brightness
            if 'variables' in cfg:
                values = cfg['variables'].async_render(self.hass, values)
            await script.async_run(values, Context())

        return run

    async def test_voice_scene_and_brightness_then_room_specific_off(self):
        for room, scene, off in [
            ('study', 'scene.study_lights_bright', ('turn_off', 'light.study', None)),
            ('studio', 'scene.studio_lights', ('turn_on', 'scene.studio_lights_off', None)),
        ]:
            with self.subTest(room=room):
                run = self.controller(room)
                await run('on')
                await run('on', 35)
                self.set(f'input_boolean.{room}_lights_override', 'on')
                await run('off')
                self.assertEqual(self.calls, [('turn_on', scene, None), off,
                                              ('turn_on', RULES[room]['light'], 35), off, off])
                self.calls.clear()

    async def test_voice_replaces_vacancy_and_occupancy_cancels_voice_delay(self):
        run = self.controller('study')
        pending = asyncio.create_task(run(trigger={'id': 'vacant'}))
        await asyncio.sleep(0.02)
        voice = asyncio.create_task(run('on', 35))
        with self.assertRaises(asyncio.CancelledError):
            await pending
        await asyncio.sleep(0.02)
        self.set('binary_sensor.study_occupancy', 'on')
        await run(trigger={'id': 'occupied'})
        with self.assertRaises(asyncio.CancelledError):
            await voice
        self.assertEqual(self.calls, [('turn_on', 'light.study', 35), ('turn_on', 'scene.study_lights_bright', None)])

    async def test_study_holiday_replay_precedes_motion(self):
        run = self.controller('study')
        self.set('input_boolean.holiday_mode', 'on')
        self.set('sensor.holiday_study_lights', '1')
        await run(trigger={'id': 'replay_changed'})
        self.assertEqual(self.calls, [('turn_on', 'scene.study_lights_bright', None)])

    async def test_living_room_scene_priority_and_manual_off(self):
        run = self.controller('living_room')
        for mode, tv, scene in [('normal', 'off', 'all_lights_normal'), ('normal', 'playing', 'auto_tv_lights'),
                                ('movie', 'on', 'lights_movie'), ('tv', 'on', 'lights_govee_low')]:
            self.set('input_select.living_room_lights_mode', mode)
            self.set('media_player.lg_webos_smart_tv', tv)
            await run('on')
            self.assertEqual(self.calls[-1], ('turn_on', 'scene.living_room_' + scene, None))
        await run('on', 35)
        self.assertEqual(self.calls[-1], ('turn_on', ['light.living_room_lights', 'light.living_room_govee_lights'], 35))
        self.set('input_boolean.living_room_lights_override', 'on')
        await run('off')
        self.assertEqual(self.calls[-1], ('turn_off', RULES['living_room']['light'], None))
        await self.hass.async_block_till_done()
        self.assertEqual(self.events, [{'action': 'on'}] * 5 + [{'action': 'off'}])

    async def test_living_room_vacancy_restarts_and_cancels(self):
        run = self.controller('living_room', timer=True)
        voice = {'id': 'voice', 'event': {'data': {'action': 'on'}}}
        pending = asyncio.create_task(run(trigger={'id': 'vacant'}))
        await asyncio.sleep(0.02)
        replacement = asyncio.create_task(run(trigger=voice))
        await asyncio.sleep(0.02)
        self.assertTrue(pending.done())
        self.assertFalse(replacement.done())
        self.assertFalse(self.calls)
        await replacement
        pending = asyncio.create_task(run(trigger=voice))
        await asyncio.sleep(0.02)
        self.set('binary_sensor.living_room_occupancy', 'on')
        await run(trigger={'id': 'occupied'})
        self.assertTrue(pending.done())
        self.assertEqual(self.calls, [('turn_on', 'scene.living_room_all_lights_off', None)])
