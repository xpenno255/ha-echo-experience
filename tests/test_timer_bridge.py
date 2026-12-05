"""Home Assistant 2026.12 keeps an ESPHome voice satellite's timers in a timer list entity, not in the intent
timer manager. The Kiosk's timers must be started, found, changed and brought back there."""
import asyncio
import sys
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

import test_experience  # noqa: F401 - bootstraps the package like the other suites
from test_native import Base
from homeassistant.core import CoreState
from custom_components.echo_experience import Experience, native, timer_bridge, timer_journal
from custom_components.echo_experience.core import validate_profiles
from custom_components.echo_experience.timer_bridge import ListTimer, Timers
from custom_components.echo_experience.timer_journal import TimerJournal

NOW = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)
try:
    import aioesphomeapi  # noqa: F401 - always there where the ESPHome integration is; not in the pinned test set
except ImportError:
    sys.modules['aioesphomeapi'] = NS(VoiceAssistantTimerEventType=NS(VOICE_ASSISTANT_TIMER_CANCELLED='cancelled'))


class Item:
    """The fields of Home Assistant's TimerItem."""
    def __init__(self, timer_id, name, seconds, status='active'):
        self.timer_id, self.name, self.status = timer_id, name, status
        self.created_duration = self.total_duration = timedelta(seconds=seconds)
        self.left = timedelta(seconds=seconds)

    def remaining_at(self, now):
        return self.left if self.status in ('active', 'paused') else timedelta(0)


class FakeList:
    """A timer list entity as the ESPHome integration provides it: in memory, with the device's connection."""
    def __init__(self, entity_id='timer_list.ks_kitchen_timers', available=True):
        self.entity_id = entity_id
        self.items = {}
        self.sent = []
        self._entry_data = NS(available=available, client=NS(send_voice_assistant_timer_event=lambda *a: self.sent.append(a)))

    @property
    def timers(self):
        return list(self.items.values())

    async def async_create_timer(self, *, name, duration):
        timer_id = f'L{len(self.items) + 1}'
        self.items[timer_id] = Item(timer_id, name, duration.total_seconds())
        return timer_id

    async def async_cancel_timer(self, timer_id):
        self.items[timer_id].status = 'cancelled'

    async def async_pause_timer(self, timer_id):
        self.items[timer_id].status = 'paused'

    async def async_unpause_timer(self, timer_id):
        self.items[timer_id].status = 'active'

    async def async_add_time(self, timer_id, duration):
        item = self.items[timer_id]
        item.left += duration
        item.total_duration = max(item.total_duration, item.left)


class ListBase(Base):
    """The 2026.12 layout: the Kiosks have timer lists and no handler in the timer manager."""
    async def asyncSetUp(self):
        await super().asyncSetUp()
        for device in ('esp-kitchen', 'esp-bedroom'):
            self.manager.handlers.pop(device)
        self.lists = {'esp-kitchen': FakeList(), 'esp-bedroom': FakeList('timer_list.ks_bedroom_timers')}
        patch.object(Timers, 'list_for', lambda bridge, device_id: self.lists.get(device_id)).start()
        patch.object(Timers, '_now', lambda bridge: NOW).start()
        self.addCleanup(patch.stopall)

    async def timer(self, operation, **args):
        return await self.runtime.execute(self.kitchen, 'timer', {'operation': operation, **args}, origin='esp-kitchen')


class ListTimerTest(ListBase):
    async def test_a_timer_starts_in_the_kiosks_timer_list_not_the_manager(self):
        result = await self.timer('start', name='Pasta', seconds=120)
        self.assertEqual(self.manager.started, [], 'the manager no longer reaches an ESPHome satellite')
        self.assertEqual([(i.name, i.created_duration) for i in self.lists['esp-kitchen'].timers], [('pasta', timedelta(minutes=2))])
        self.assertEqual([(t['id'], t['name'], t['seconds_left'], t['total_seconds'], t['is_active'], t['runtime']) for t in result['timers']],
                         [('L1', 'pasta', 120, 120, True, 'native')])
        self.assertEqual(self.lists['esp-bedroom'].timers, [], "another Echo's list is untouched")

    async def test_the_asking_echo_is_native_while_its_list_is_connected(self):
        self.assertEqual(self.runtime.active_identity(self.kitchen)['runtime'], 'native')
        self.lists['esp-kitchen']._entry_data.available = False
        self.assertEqual(self.runtime.active_identity(self.kitchen)['runtime'], 'dashboard',
                         'a list outlives the connection; a timer started on it then would never ring')
        with self.assertRaisesRegex(ValueError, 'not connected'):
            await self.timer('start', seconds=60)

    async def test_add_pause_resume_and_cancel_go_to_the_list(self):
        await self.timer('start', name='Pasta', seconds=120)
        result = await self.timer('add', seconds=30)
        self.assertEqual((result['added_seconds'], result['timers'][0]['seconds_left'], result['timers'][0]['total_seconds']), (30, 150, 150))
        result = await self.timer('pause')
        self.assertFalse(result['timers'][0]['is_active'])
        result = await self.timer('resume')
        self.assertTrue(result['timers'][0]['is_active'])
        result = await self.timer('cancel')
        self.assertEqual(result['timers'], [], 'a cancelled timer stays in the list as an archive entry and is not running')
        self.manager.cancel_timer.assert_not_called()

    async def test_a_timer_is_still_told_by_the_length_it_was_set_for_after_time_is_added(self):
        await self.timer('start', seconds=120)
        await self.timer('start', seconds=300)
        await self.timer('add', name='two minute', seconds=60)
        left = {i.created_duration.total_seconds(): i.left.total_seconds() for i in self.lists['esp-kitchen'].timers}
        self.assertEqual(left, {120: 180, 300: 300})
        await self.timer('cancel', name='2 minute')
        self.assertEqual([i.status for i in self.lists['esp-kitchen'].timers], ['cancelled', 'active'])

    async def test_browser_runtime_timers_in_the_manager_are_listed_beside_list_timers(self):
        await self.timer('start', name='Pasta', seconds=120)
        self.manager.timers['b1'] = NS(id='b1', name='eggs', device_id='device-kitchen', seconds_left=30, created_seconds=60, is_active=True)
        self.assertEqual(sorted((t['id'], t['runtime']) for t in self.runtime.timers(self.kitchen)), [('L1', 'native'), ('b1', 'dashboard')])
        await self.timer('cancel', name='eggs')
        self.manager.cancel_timer.assert_called_once_with('b1')
        self.assertEqual([i.status for i in self.lists['esp-kitchen'].timers], ['active'])

    async def test_a_manager_that_has_not_loaded_does_not_hide_list_timers(self):
        self.hass.data.clear()
        result = await self.timer('start', seconds=60)
        self.assertEqual(len(result['timers']), 1)

    async def test_a_spoken_timer_needs_a_spoken_length(self):
        # 2026-12-04: "set a five minute timer" was heard as "set a party timer" and the model made it an hour.
        import custom_components.echo_experience as ee
        for said in ('set a party timer', 'set a timer', 'set a pasta timer please'):
            with self.subTest(said=said), patch.object(ee, 'user_said', lambda: said):
                with self.assertRaisesRegex(ValueError, 'No length was heard.*do not ask a question'):
                    await self.timer('start', name='party', seconds=3600)
        self.assertEqual(self.lists['esp-kitchen'].timers, [])
        for said in ('set a five-minute timer', 'Set a timer for 90 seconds.', 'pasta timer for half an hour', 'timer 10 mins', ''):
            with self.subTest(said=said), patch.object(ee, 'user_said', lambda: said):
                await self.timer('start', seconds=60)
        self.assertEqual(len(self.lists['esp-kitchen'].timers), 5, 'a length in any wording is enough, and the card sends no words')

    def test_fields_of_a_list_timer(self):
        item = Item('x', None, 125)
        item.left = timedelta(seconds=64.2)
        item.total_duration = timedelta(seconds=185)
        t = ListTimer(item, 'esp-kitchen', NOW)
        self.assertEqual((t.id, t.name, t.device_id, t.is_active, t.seconds_left, t.created_seconds), ('x', None, 'esp-kitchen', True, 65, 185))
        self.assertEqual((t.start_hours, t.start_minutes, t.start_seconds), (0, 2, 5))


class JournalWithListsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = 1000.0
        self.stored = None
        self.tasks = []
        self.list = FakeList('timer_list.ks_timers', available=False)

        def task(coro, name=None):
            t = asyncio.ensure_future(coro)
            self.tasks.append(t)
            return t
        self.hass = NS(data={}, state=CoreState.starting, states=NS(get=lambda e: NS(state='idle')), services=NS(async_call=AsyncMock()),
                       bus=NS(async_listen_once=Mock(return_value=lambda: None)), async_create_task=task, config=NS(language='en'))
        config = {'devices': [{'id': 'kitchen', 'name': 'Kitchen', 'satellite': 'assist_satellite.kitchen', 'device_id': 'dev-kitchen',
                               'music_player': 'media_player.kitchen', 'weather': 'weather.home', 'dashboard': 'echo-home/kitchen',
                               'native': {'satellite': 'assist_satellite.ks', 'device_id': 'dev-ks', 'node': 'ks_echo'}}]}
        self.runtime = Experience(self.hass, validate_profiles(config))
        patch.object(Timers, 'list_for', lambda bridge, device_id: self.list if device_id == 'dev-ks' else None).start()
        patch.object(Timers, '_now', lambda bridge: NOW).start()
        patch.object(timer_journal, 'async_track_time_interval', Mock(return_value=lambda: None)).start()
        self.addCleanup(patch.stopall)
        self.store = NS(async_load=AsyncMock(side_effect=lambda: self.stored), async_save=AsyncMock(side_effect=self.save))

    async def save(self, data):
        self.stored = {'timers': [dict(r) for r in data['timers']]}

    async def nap(self, seconds):
        self.now += seconds
        if self.now >= 1020:
            self.list._entry_data.available = True  # the Kiosk reconnects 20 s after the start
        await asyncio.sleep(0)

    async def test_a_restart_brings_list_timers_back_once_the_kiosk_is_connected(self):
        self.stored = {'timers': [{'id': 'old1', 'profile': 'kitchen', 'device_id': 'dev-ks', 'name': 'pasta', 'is_active': True, 'seconds_left': 600, 'ends_at': 1600.0, 'created_seconds': 900},
                                  {'id': 'old2', 'profile': 'kitchen', 'device_id': 'dev-ks', 'name': None, 'is_active': False, 'seconds_left': 90, 'ends_at': None, 'created_seconds': 120}]}
        journal = TimerJournal(self.hass, self.runtime, store=self.store, clock=lambda: self.now, sleep=self.nap)
        await journal.async_start()
        self.assertEqual(self.list.timers, [], 'nothing is started on a list whose device is away: it would never ring')
        for t in list(self.tasks):
            await t
        self.assertEqual([(a[1], a[2], a[3], a[4], a[5]) for a in self.list.sent], [('old1', 'pasta', 900, 0, False), ('old2', None, 120, 0, False)],
                         'the Kiosk is told its old copies are gone, through the list\'s own connection')
        self.assertEqual([(i.name, i.created_duration.total_seconds(), i.status) for i in self.list.timers], [('pasta', 580.0, 'active'), (None, 90.0, 'paused')])
        self.assertEqual(sorted(r['id'] for r in self.stored['timers']), ['L1', 'L2'], 'the journal now holds the new timers')


def real_lists_available():
    try:
        from homeassistant.components.timer_list import InMemoryTimerListEntity  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


@unittest.skipUnless(real_lists_available(), 'this Home Assistant has no timer lists (before 2026.12)')
class RealTimerListTest(unittest.IsolatedAsyncioTestCase):
    """Against Home Assistant's own in-memory timer list, the class the ESPHome integration builds on."""
    async def asyncSetUp(self):
        from homeassistant.components.timer_list import InMemoryTimerListEntity

        class Quiet(InMemoryTimerListEntity):
            entity_id = 'timer_list.ks_timers'

            def async_write_ha_state(self):
                pass
        self.entity = Quiet()
        cancel = Mock()
        patch('homeassistant.components.timer_list.in_memory.async_track_point_in_utc_time', Mock(return_value=cancel)).start()
        patch.object(Timers, 'list_for', lambda bridge, device_id: self.entity if device_id == 'dev-ks' else None).start()
        self.addCleanup(patch.stopall)
        self.entity.hass = NS()
        self.bridge = Timers(NS(), None, ['dev-ks'])

    async def test_the_whole_life_of_a_timer(self):
        timer_id = await self.bridge.start_timer('dev-ks', 0, 2, 0, 'en', 'pasta')
        t = self.bridge.timers[timer_id]
        self.assertEqual((t.name, t.device_id, t.is_active, t.created_seconds, (t.start_hours, t.start_minutes, t.start_seconds)), ('pasta', 'dev-ks', True, 120, (0, 2, 0)))
        self.assertIn(t.seconds_left, (119, 120))
        await self.bridge.add_time(timer_id, 60)
        t = self.bridge.timers[timer_id]
        self.assertIn(t.seconds_left, (179, 180))
        self.assertEqual((t.created_seconds, t.start_minutes), (180, 2), 'the total grows, what it was set for does not')
        await self.bridge.pause_timer(timer_id)
        self.assertFalse(self.bridge.timers[timer_id].is_active)
        await self.bridge.unpause_timer(timer_id)
        self.assertTrue(self.bridge.timers[timer_id].is_active)
        await self.bridge.cancel_timer(timer_id)
        self.assertEqual(self.bridge.timers, {})
        self.assertEqual([i.status.value for i in self.entity.timers], ['cancelled'])


if __name__ == '__main__':
    unittest.main()
