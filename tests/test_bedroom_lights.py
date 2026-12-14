"""Run the Bedroom automation actions in Home Assistant with simulated lights."""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase

import yaml
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.script import Script


class BedroomAutomationTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.hass = HomeAssistant(self.enterContext(TemporaryDirectory()))
        self.calls = []
        self.started = asyncio.Event()

        async def capture(call):
            self.calls.append((call.domain, call.service, call.data.get('brightness_pct')))
            self.started.set()

        for domain, service in [('light', 'turn_on'), ('light', 'turn_off'), ('scene', 'turn_on')]:
            self.hass.services.async_register(domain, service, capture)
        path = Path(__file__).parents[1] / 'automations' / 'bedroom_lights.yaml'
        config = yaml.safe_load(path.read_text())
        vacant, = [t for t in config['triggers'] if t.get('id') == 'vacant']
        self.assertEqual(vacant['to'], 'off')
        self.assertNotIn('for', vacant)
        delay, = [s['then'][0]['delay'] for s in config['actions'] if 'then' in s and 'delay' in s['then'][0]]
        self.assertEqual(delay.pop('seconds'), 30)
        delay['milliseconds'] = 150
        self.script = Script(self.hass, cv.SCRIPT_SCHEMA(config['actions']), config['alias'],
                             'automation', script_mode=config['mode'])

    async def request(self, occupancy, mode='on', voice=None, brightness=None, trigger=None):
        self.hass.states.async_set('input_select.bedroom_lights_mode', mode)
        self.hass.states.async_set('binary_sensor.bedroom_occupancy', occupancy)
        variables = {'trigger': {'platform': None} if trigger is None else {'id': trigger}}
        if voice:
            variables['echo_lights'] = {'action': voice, 'entity_id': 'light.bedroom'}
            if brightness:
                variables['echo_lights']['brightness_pct'] = brightness
        await self.script.async_run(variables, Context())

    async def test_vacant_voice_and_motion_use_same_scene_and_timeout(self):
        await self.request('off', voice='on')
        expected = [('scene', 'turn_on', None), ('light', 'turn_off', None)]
        self.assertEqual(self.calls, expected)
        self.calls.clear()
        await self.request('on', trigger='occupied')
        await self.request('off', trigger='vacant')
        self.assertEqual(self.calls, expected)

    async def test_returning_occupant_cancels_pending_off(self):
        pending = asyncio.create_task(self.request('off', voice='on'))
        await asyncio.wait_for(self.started.wait(), 2)
        await self.request('on', trigger='occupied')
        with self.assertRaises(asyncio.CancelledError):
            await pending
        self.assertEqual(self.calls, [('scene', 'turn_on', None)] * 2)

    async def test_second_voice_request_restarts_the_delay(self):
        pending = asyncio.create_task(self.request('off', voice='on'))
        await asyncio.wait_for(self.started.wait(), 2)
        await self.request('off', voice='on', brightness=40)
        with self.assertRaises(asyncio.CancelledError):
            await pending
        self.assertEqual(self.calls, [('scene', 'turn_on', None), ('light', 'turn_on', 40),
                                      ('light', 'turn_off', None)])

    async def test_dim_uses_requested_level_and_reading_holds(self):
        await self.request('off', voice='on', brightness=35)
        self.assertEqual(self.calls, [('light', 'turn_on', 35), ('light', 'turn_off', None)])
        self.calls.clear()
        await self.request('off', mode='reading', voice='on', brightness=22)
        self.assertEqual(self.calls, [('light', 'turn_on', 22)])

    async def test_manual_off_blocks_motion_and_startup_reconciles_vacancy(self):
        await self.request('on', mode='off', voice='off')
        await self.request('on', mode='off', trigger='occupied')
        await self.request('off', trigger='start')
        self.assertEqual(self.calls, [('light', 'turn_off', None)] * 3)
