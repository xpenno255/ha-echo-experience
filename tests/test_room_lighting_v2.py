"""Run the Kitchen blueprint in a temporary HA instance with simulated light outputs."""
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from homeassistant import bootstrap, loader
from homeassistant.core import HomeAssistant
from homeassistant.helpers.sun import get_astral_event_date
from homeassistant.util import dt
from homeassistant.util.yaml import load_yaml

ROOT = Path(__file__).parents[1]
AUTO = ROOT / 'automations'
PROFILE = json.loads((ROOT / 'profiles.json').read_text())['lighting_overrides']['kitchen']
GROUP = PROFILE['light']
CONTROLLER = PROFILE['automation']
OCCUPANCY = 'binary_sensor.kitchen_diner_occupancy'
MODE = 'input_select.kitchen_diner_lights_mode'
PLAN = 'input_text.kitchen_lights_schedule'
BLOCK = 'input_boolean.kitchen_lights_override'
TIMER = 'timer.kitchen_lights_vacancy'
HOLIDAY = 'input_boolean.holiday_mode'
REPLAY = 'sensor.holiday_kitchen_lights'
BRIGHT = 'scene.kitchen_diner_bright_lights_v5'
EVENING = 'scene.kitchen_diner_dimmed_lights_v5'
NIGHT = 'scene.kitchen_diner_night_lights_v5'
MOOD = 'scene.kitchen_lights_mood_v5'
OFF = 'scene.kitchen_diner_lights_off_v5'


class KitchenController(IsolatedAsyncioTestCase):
    async def start(self, **options):
        directory = self.enterContext(TemporaryDirectory())
        self.hass = h = HomeAssistant(directory)
        h.config.skip_pip = True
        loader.async_setup(h)
        target = Path(directory) / 'blueprints/automation/xpenno255'
        target.mkdir(parents=True)
        shutil.copy(AUTO / 'room_lighting_v2.yaml', target)
        kitchen = load_yaml(str(AUTO / 'kitchen_lights.yaml'))
        kitchen['id'] = 'kitchen'
        inputs = kitchen['use_blueprint']['input']
        self.assertEqual(inputs['group'], GROUP)
        self.assertEqual(inputs['vacancy_delay'], 5)
        inputs.update(options)
        dimmer = {
            'alias': 'Test wall buttons',
            'triggers': [{'trigger': 'event', 'event_type': button, 'id': button}
                         for button in ('turn_on', 'turn_off', 'dim_up', 'dim_down')],
            'actions': load_yaml(str(AUTO / 'kitchen_dimmer_actions.yaml')),
        }
        h.states.async_set(OCCUPANCY, 'off')
        h.states.async_set(GROUP, 'off')
        self.calls = []

        async def capture(call):
            entity, = call.data['entity_id']
            self.calls.append((entity, call.data.get('transition', call.data.get('brightness_pct'))))
            h.states.async_set(GROUP, 'off' if entity == OFF else 'on')

        self.assertTrue(await bootstrap.async_from_config_dict({
            'homeassistant': {'latitude': 52, 'longitude': 0, 'time_zone': 'UTC', 'unit_system': 'metric'},
            'input_select': {'kitchen_diner_lights_mode': {'options': ['normal', 'evening', 'night', 'mood', 'off']}},
            'input_text': {'kitchen_lights_schedule': {}},
            'input_boolean': {'kitchen_lights_override': {}, 'holiday_mode': {}},
            'timer': {'kitchen_lights_vacancy': {'duration': '00:00:05', 'restore': True}},
            'automation': [kitchen, dimmer],
        }, h))
        self.addAsyncCleanup(h.async_stop)
        for domain in ('scene', 'light'):
            h.services.async_register(domain, 'turn_on', capture)
        await h.async_start()
        await h.async_block_till_done()
        self.assertEqual(self.state(CONTROLLER), 'on')
        self.assertIn(self.state(PLAN), ('normal', 'evening', 'night', 'mood'))
        self.assertEqual(self.calls, [])

    def state(self, entity):
        return self.hass.states.get(entity).state

    async def set_state(self, entity, value, **attrs):
        self.hass.states.async_set(entity, value, attrs)
        await self.hass.async_block_till_done()

    async def service(self, service, entity, **data):
        await self.hass.services.async_call(entity.split('.')[0], service,
                                            dict(entity_id=entity, **data), blocking=True)
        await self.hass.async_block_till_done()

    async def voice(self, action, **extra):
        await self.service('turn_on' if action == 'off' else 'turn_off', BLOCK)
        await self.service('trigger', CONTROLLER, skip_condition=False,
                           variables={'echo_lights': dict(entity_id=GROUP, action=action, **extra)})

    async def at(self, trigger, instant):
        with patch.object(dt, 'utcnow', return_value=instant), patch.object(dt, 'now', return_value=instant):
            controller = self.hass.data['automation'].get_entity(CONTROLLER)
            await controller.async_trigger({'trigger': {'id': trigger}})
            await self.hass.async_block_till_done()

    async def test_entry_with_one_stray_spotlight_reapplies_scene(self):
        await self.start()
        await self.set_state(GROUP, 'on')
        await self.set_state(OCCUPANCY, 'on')
        expected = BRIGHT if self.state(PLAN) == 'normal' else EVENING
        self.assertEqual(self.calls, [(expected, 0.5)])

    async def test_partial_group_does_not_defeat_holds(self):
        await self.start()
        for hold in ('off', 'on'):
            await self.set_state('sensor.echo_hold_kitchen', hold)
            await self.set_state(GROUP, 'on')
            await self.set_state(OCCUPANCY, 'on')
            await self.set_state(OCCUPANCY, 'off')
        self.assertEqual(self.calls, [])
        await self.set_state('sensor.echo_hold_kitchen', 'auto')
        await self.voice('off')
        self.calls.clear()
        await self.set_state(GROUP, 'on')
        await self.set_state(OCCUPANCY, 'on')
        self.assertEqual(self.calls, [(OFF, 0.5)])

    async def test_vacant_voice_timer_and_motion_return(self):
        await self.start()
        expected = BRIGHT if self.state(PLAN) == 'normal' else EVENING
        await self.voice('on')
        self.assertEqual(self.state(TIMER), 'active')
        self.assertEqual(self.hass.states.get(TIMER).attributes['duration'], '0:00:05')
        await self.voice('on', brightness_pct=35)
        await self.set_state(OCCUPANCY, 'on')
        self.assertEqual(self.state(TIMER), 'idle')
        self.hass.bus.async_fire('timer.finished', {'entity_id': TIMER})
        await self.hass.async_block_till_done()
        await self.set_state(OCCUPANCY, 'off')
        self.assertEqual(self.state(TIMER), 'active')
        await self.service('finish', TIMER)
        self.assertEqual(self.calls, [(expected, 0.5), (GROUP, 35), (OFF, 0.5)])
        self.assertEqual(self.state(BLOCK), 'off')

    async def test_off_survives_schedule_motion_and_reload_until_voice_on(self):
        await self.start(schedule_entity='schedule.kitchen')
        await self.voice('off')
        await self.set_state('schedule.kitchen', 'on', mode='mood')
        await self.set_state(OCCUPANCY, 'on')
        self.hass.bus.async_fire('automation_reloaded')
        await self.hass.async_block_till_done()
        self.assertEqual(self.state(PLAN), 'mood')
        self.assertEqual(self.state(MODE), 'off')
        self.assertEqual(self.state(BLOCK), 'on')
        await self.voice('on')
        self.assertEqual(self.state(MODE), 'mood')
        self.assertEqual(self.calls, [(OFF, 0.5), (MOOD, 0.5)])

    async def test_boundary_during_countdown_does_not_cancel_or_extend_it(self):
        await self.start(schedule_entity='schedule.kitchen')
        await self.voice('on')
        deadline = self.hass.states.get(TIMER).attributes['finishes_at']
        await self.set_state('schedule.kitchen', 'on', mode='night')
        self.assertEqual(self.hass.states.get(TIMER).attributes['finishes_at'], deadline)
        await self.service('finish', TIMER)
        await self.set_state(OCCUPANCY, 'on')
        self.assertEqual(self.calls[1:], [(OFF, 0.5), (NIGHT, 0.5)])

    async def test_buttons_and_dropdown_send_once_per_explicit_request(self):
        await self.start()
        for button in ['turn_off', 'turn_on', 'dim_up', 'dim_down', 'dim_down']:
            self.hass.bus.async_fire(button)
            await self.hass.async_block_till_done()
        await self.service('select_option', MODE, option='mood')
        self.assertEqual(self.calls, [(x, 0.5) for x in [OFF, BRIGHT, EVENING, NIGHT, NIGHT, MOOD]])
        self.assertEqual(self.state(BLOCK), 'off')
        self.assertEqual(self.state(TIMER), 'active')

    async def test_manual_mode_even_if_same_as_plan_last_until_vacancy(self):
        await self.start(schedule_entity='schedule.kitchen', manual_policy='vacancy')
        await self.set_state(OCCUPANCY, 'on')
        original = self.state(PLAN)
        await self.service('trigger', CONTROLLER, variables={'room_mode': original}, skip_condition=False)
        await self.set_state('schedule.kitchen', 'on', mode='night')
        self.assertEqual(self.state(MODE), original)
        await self.set_state(OCCUPANCY, 'off')
        await self.service('finish', TIMER)
        self.assertEqual(self.state(MODE), 'night')
        self.assertEqual(self.calls[-1], (OFF, 0.5))

    async def test_manual_mode_until_cancel_and_explicit_return_to_auto(self):
        await self.start(schedule_entity='schedule.kitchen', manual_policy='cancelled')
        await self.service('trigger', CONTROLLER, variables={'room_mode': 'mood'}, skip_condition=False)
        await self.service('finish', TIMER)
        await self.set_state('schedule.kitchen', 'on', mode='night')
        await self.set_state(OCCUPANCY, 'on')
        self.assertEqual(self.state(MODE), 'mood')
        await self.service('trigger', CONTROLLER, variables={'room_mode': 'auto'}, skip_condition=False)
        self.assertEqual(self.state(MODE), 'night')
        self.assertEqual(self.calls[-1], (NIGHT, 0.5))

    async def test_solar_offsets_and_no_repeated_fade(self):
        await self.start(sunrise_offset='00:15:00', sunset_offset='-00:30:00')
        await self.set_state(OCCUPANCY, 'on')
        day = datetime(2026, 12, 14, tzinfo=UTC)
        rise = get_astral_event_date(self.hass, 'sunrise', day.date()) + timedelta(minutes=15)
        sunset = get_astral_event_date(self.hass, 'sunset', day.date()) - timedelta(minutes=30)
        await self.at('sunset', rise - timedelta(seconds=1))
        self.assertEqual(self.state(MODE), 'evening')
        self.calls.clear()
        await self.at('sunrise', rise)
        await self.at('sunrise', sunset - timedelta(seconds=1))
        await self.at('sunset', sunset)
        await self.at('reload', sunset)
        self.assertEqual(self.calls, [(BRIGHT, 300), (EVENING, 300)])

    async def test_windows_first_match_overnight_weekdays_and_weekly_priority(self):
        await self.start(windows=[
            dict(mode='night', start='23:00', end='06:00', weekdays=['mon'], transition=10),
            dict(mode='mood', start='sunset', end='sunrise'),
        ], schedule_entity='schedule.kitchen')
        await self.set_state(OCCUPANCY, 'on')
        monday = datetime(2026, 12, 14, 23, tzinfo=UTC)
        await self.at('clock', monday - timedelta(minutes=1))
        self.calls.clear()
        await self.at('clock', monday)
        await self.at('clock', monday + timedelta(hours=3))
        await self.at('clock', monday + timedelta(hours=7))
        self.assertEqual(self.calls, [(NIGHT, 10), (MOOD, 300)])
        await self.set_state('schedule.kitchen', 'on', mode='night')
        self.assertEqual(self.state(MODE), 'night')
        await self.set_state('schedule.kitchen', 'on', mode='evening')
        self.assertEqual(self.state(MODE), 'evening')

    async def test_holiday_ignores_occupancy_and_respects_hours(self):
        await self.start()
        await self.set_state(REPLAY, '0')
        await self.service('turn_on', HOLIDAY)
        await self.set_state(OCCUPANCY, 'on')
        self.assertEqual(self.calls, [])
        morning = datetime(2026, 12, 14, 6, 44, tzinfo=UTC)
        with patch.object(dt, 'now', return_value=morning):
            await self.set_state(REPLAY, '1')
        self.assertEqual(self.calls, [])
        await self.at('replay_boundary', morning + timedelta(minutes=1))
        await self.at('replay_boundary', morning.replace(hour=23, minute=0))
        self.assertEqual(self.calls, [(EVENING, 0.5), (OFF, 0.5)])
