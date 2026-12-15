"""Relay input controls stay limited to the named fallback agent and registered room."""
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import custom_components.echo_experience as ee


class BriefRelayTest(IsolatedAsyncioTestCase):
    async def test_input_only_gets_power_tools_in_its_area(self):
        hass = NS(config_entries=NS(async_entries=lambda _: []))
        room = dict(id='show', area_id='kitchen', voice_output='screen', display_only=True,
                    satellite='assist_satellite.show', device_id='show',
                    relay=dict(fallback_agent='conversation.echo_home'),
                    input_satellites=['assist_satellite.dot'])
        runtime = ee.Experience(hass, dict(devices=[room], assist_areas=['kitchen']))
        entry = NS(device_id='dot', area_id='kitchen')
        registry = NS(async_get=lambda _: entry)
        context = NS(device_id='dot', agent_id='conversation.echo_home')
        api = ee.ExperienceAPI(hass, runtime)

        async def names():
            return {t.name for t in (await api.async_get_api_instance(context)).tools}

        with patch.object(ee.er, 'async_get', return_value=registry), patch.object(
                ee.er, 'async_get_effective_area_id', side_effect=lambda h, e: e.area_id):
            self.assertEqual(await names(), {'echo_power', 'echo_lights'})
            self.assertEqual(runtime.voice_area(room, 'dot'), 'kitchen')
            context.agent_id = 'conversation.other'
            self.assertFalse(await names())
            context.agent_id = 'conversation.echo_home'
            entry.area_id = 'study'
            self.assertFalse(await names())
            with self.assertRaises(ValueError):
                runtime.voice_area(room, 'dot')
