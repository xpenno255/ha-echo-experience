"""Alarms: the time meant, kept over restarts, and rung as a finished timer on the Echo that was asked."""
import asyncio
from datetime import date, datetime, timedelta
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch
from zoneinfo import ZoneInfo
import unittest

import test_experience  # noqa: F401 - bootstraps the package like the other suites
from test_kitchen_nlu import RoomTests
from test_timer_bridge import FakeList, Item, ListBase
from custom_components.echo_experience import ActionTool, alarms
from custom_components.echo_experience.alarms import Alarms, When, clock_name, describe, is_alarm, next_time, request
from custom_components.echo_experience.kitchen_nlu import recognize
from custom_components.echo_experience.stop_route import StopRoute

LONDON = ZoneInfo('Europe/London')
EVENING = datetime(2026, 12, 23, 21, 30, tzinfo=LONDON)  # a Wednesday
AFTERNOON = EVENING.replace(hour=15, minute=0)
MORNING = EVENING.replace(hour=8, minute=0)


def heard(text, now=EVENING):
    """The time a request to set an alarm comes to, as 'Thu 07:00'."""
    operation, said = request(text)
    assert operation == 'set', text
    return next_time(said, now).strftime('%a %H:%M')


class WordsTest(unittest.TestCase):
    def test_times_as_speech_to_text_writes_them(self):
        for text in ('Set an alarm for 7 a.m.', 'Set an alarm for 7am.', 'Set an alarm for seven AM', 'Alexa, set an alarm for 7:00 AM.',
                     'Set an alarm for seven.', "Set an alarm for 7 o'clock.", 'Set an alarm for 07:00', 'Set an alarm for 0700.',
                     'Could you please set an alarm for tomorrow at 7?', 'Set an alarm for 7 tomorrow morning.', 'Set a 7 AM alarm.',
                     'Set an alarm for 7 in the morning', 'Wake me up at seven.', 'Wake me up tomorrow at 7 please.', 'Set my alarm to 7',
                     'Set an alarm for Thursday at 7', 'Set a 7 AM alarm for tomorrow.', 'Create an alarm at 7 AM on Thursday'):
            with self.subTest(text=text):
                self.assertEqual(heard(text), 'Thu 07:00')
        for text, expected in {
            'Set an alarm for half past seven.': 'Thu 07:30', 'Set an alarm for seven thirty': 'Thu 07:30', 'Set an alarm for 7.30': 'Thu 07:30',
            'Set an alarm for 730.': 'Thu 07:30', 'Set an alarm for quarter to eight': 'Thu 07:45', 'Set an alarm for a quarter past 7': 'Thu 07:15',
            'Set an alarm for ten to seven AM': 'Thu 06:50', 'Set an alarm for ten minutes past seven': 'Thu 07:10',
            'Set an alarm for twenty five to eight': 'Thu 07:35', 'Set an alarm for seven oh five': 'Thu 07:05', 'Set an alarm for six forty-five a.m.': 'Thu 06:45',
            'Set an alarm for 19:30': 'Thu 19:30', 'Set an alarm for 22:15': 'Wed 22:15', 'Set an alarm for 10 PM': 'Wed 22:00',
            'Set an alarm for 10 tonight': 'Wed 22:00', 'Set an alarm for midnight': 'Thu 00:00', 'Set an alarm for midnight tonight': 'Thu 00:00',
            'Set an alarm for one tonight': 'Thu 01:00', 'Set an alarm for midday tomorrow': 'Thu 12:00', 'Set an alarm for noon': 'Thu 12:00',
            'Set an alarm for two tomorrow': 'Thu 14:00', 'Set an alarm for 6 tomorrow evening': 'Thu 18:00', 'Set an alarm for tomorrow night at 11': 'Thu 23:00',
            'Set an alarm for Saturday morning at nine': 'Sat 09:00', 'Set an alarm for 12 AM': 'Thu 00:00', 'Set an alarm for ten to twelve AM': 'Wed 23:50',
            'Set an alarm for midnight tomorrow': 'Fri 00:00',
        }.items():
            with self.subTest(text=text):
                self.assertEqual(heard(text), expected)

    def test_without_am_or_pm_the_clock_decides_except_for_waking(self):
        self.assertEqual(heard('Set an alarm for 6:30', AFTERNOON), 'Wed 18:30')
        self.assertEqual(heard('Wake me up at 6:30', AFTERNOON), 'Thu 06:30')
        self.assertEqual(heard('Set an alarm for 6:30', EVENING), 'Thu 06:30')
        self.assertEqual(heard('Set an alarm for 9', MORNING), 'Wed 09:00')
        self.assertEqual(heard('Set an alarm for 7 today', MORNING), 'Wed 19:00')
        with self.assertRaisesRegex(ValueError, 'already passed'):
            heard('Set an alarm for 7 AM today', MORNING)

    def test_a_weekday_that_is_today(self):
        self.assertEqual(next_time(When(7, 0, 'am', 2), MORNING).date(), date(2026, 12, 30), 'seven has gone, so next Wednesday')
        self.assertEqual(next_time(When(9, 0, 'am', 2), MORNING).date(), date(2026, 12, 23))

    def test_the_clocks_going_back_and_forward(self):
        for now, hours in ((datetime(2026, 10, 24, 22, tzinfo=LONDON), 10), (datetime(2027, 3, 27, 22, tzinfo=LONDON), 8)):
            at = next_time(When(7, 0, 'am'), now)
            self.assertEqual((at.hour, (at.timestamp() - now.timestamp()) / 3600), (7, hours))

    def test_only_whole_plain_requests_are_taken(self):
        for text in ('Set a timer for seven minutes', 'Set an alarm for 20 minutes', 'Wake me up in an hour', 'Set an alarm', 'Set an alarm for 25:00',
                     'Set an alarm for 7:75', 'Set an alarm for 13 PM', 'Set an alarm for half to seven', "Don't set an alarm for 7",
                     'Set an alarm for 7 AM in the bedroom', 'Set an alarm for 7 and turn off the lights', 'Set an alarm for 7 AM tomorrow evening',
                     'Set an alarm for next Friday at 7', 'Set an alarm for one tomorrow night', 'Stop the alarm', 'Turn off the lights',
                     'What time is it?', 'Cancel the pasta alarm', 'Play Alarm by Anne-Marie', '', 'Alarm'):
            with self.subTest(text=text):
                self.assertIsNone(request(text))

    def test_a_repeating_alarm_is_refused_not_set_once(self):
        for text in ('Set an alarm for 7 AM every day', 'Set an alarm for 7 every weekday', 'Wake me up at 7 on weekdays', 'Set an alarm for 7 on Fridays',
                     'Set a daily alarm for 7', 'Set a repeating 7 AM alarm', 'Set an alarm for 7 Monday to Friday'):
            with self.subTest(text=text):
                self.assertEqual(recognize(text), ('alarm.refused', alarms.ONE_DAY)) if 'daily alarm' not in text else \
                    self.assertTrue(alarms.repeats(alarms.plain(text)))

    def test_list_and_cancel(self):
        for text in ('What alarms do I have?', 'What alarms are set?', 'Do I have any alarms?', 'Are there any alarms set?', "What's my next alarm?",
                     'What time is my alarm set for?', "What time's my alarm?", 'When is my alarm?', 'List my alarms', 'Have I got an alarm set?'):
            with self.subTest(text=text):
                self.assertEqual(request(text), ('list', None))
        self.assertEqual(request('Cancel my alarm.'), ('cancel', None))
        self.assertEqual(request('Turn off the alarm'), ('cancel', None))
        self.assertEqual(request('Cancel all my alarms'), ('cancel_all', None))
        self.assertEqual(request('Delete all alarms'), ('cancel_all', None))
        self.assertEqual(request('Switch off all of my alarms.'), ('cancel_all', None))
        self.assertEqual(request("Cancel tomorrow's alarm"), ('cancel', When(None, day='tomorrow')))
        self.assertEqual(request('Get rid of my alarm for Friday morning'), ('cancel', When(None, half='am', day=4)))
        self.assertEqual(request('Cancel the 7 AM alarm'), ('cancel', When(7, 0, 'am')))
        self.assertEqual(request('Cancel the alarm for half past six tomorrow'), ('cancel', When(6, 30, None, 'tomorrow')))
        self.assertEqual(request("Cancel tomorrow's 7 AM alarm"), ('cancel', When(7, 0, 'am', 'tomorrow')))

    def test_how_a_time_is_said(self):
        for at, expected in {
            datetime(2026, 12, 24, 7, tzinfo=LONDON): '7 AM tomorrow', datetime(2026, 12, 23, 22, 5, tzinfo=LONDON): '10:05 PM today',
            datetime(2026, 12, 25, 12, tzinfo=LONDON): 'midday on Friday', datetime(2026, 12, 24, 0, tzinfo=LONDON): 'midnight tonight',
            datetime(2026, 12, 25, 0, tzinfo=LONDON): 'midnight tomorrow night', datetime(2027, 1, 8, 7, 30, tzinfo=LONDON): '7:30 AM on Friday 8 January',
        }.items():
            with self.subTest(at=at):
                self.assertEqual(describe(at, EVENING), expected)
        self.assertEqual(describe(datetime(2026, 12, 24, 7, tzinfo=LONDON), datetime(2026, 12, 23, 0, 30, tzinfo=LONDON)), '7 AM tomorrow, Thursday')

    def test_an_alarm_is_told_from_a_timer_by_its_name(self):
        for hour, minute in ((7, 0), (19, 30), (0, 0), (12, 0), (0, 5)):
            self.assertTrue(is_alarm(clock_name(EVENING.replace(hour=hour, minute=minute)) + ' alarm'))
        for name in ('pasta', 'Timer', None, 'alarm', 'fire alarm', '7 minute'):
            self.assertFalse(is_alarm(name))


class Fixture:
    """Alarms over a clock the test moves, with the scheduled callback kept instead of waited for."""
    def start(self, runtime, stored=None):
        self.now, self.stored, self.waiting, self.tasks = EVENING, stored, [], []
        def background(coro, name=None):
            task = asyncio.ensure_future(coro)
            self.tasks.append(task)
            return task
        def track(hass, action, when):
            self.waiting = [(action, when)]
            return self.waiting.clear
        runtime.hass.async_create_background_task = background
        self.enterContext(patch.object(alarms, 'async_track_point_in_utc_time', track))
        self.enterContext(patch.object(alarms.dt_util, 'as_local', lambda at: at.astimezone(LONDON)))
        async def save(data):
            self.stored = data
        async def nap(seconds):
            self.now += timedelta(seconds=seconds)
            await asyncio.sleep(0)
        runtime.alarms = Alarms(runtime.hass, runtime, now=lambda: self.now, sleep=nap,
                                store=NS(async_load=AsyncMock(side_effect=lambda: self.stored), async_save=AsyncMock(side_effect=save)))
        return runtime.alarms

    async def pass_time(self, to):
        self.now = to
        for action, when in list(self.waiting):
            if when.timestamp() <= to.timestamp():
                action(to)
        for task in list(self.tasks):
            await task


class KitchenTest(Fixture, ListBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kitchen.update(id='echo_show_8', area_id='kitchen')
        self.runtime.voice_area = Mock(return_value='kitchen')
        self.runtime.dot_ringing = Mock(return_value=False)
        self.runtime.pilot.enabled = True
        self.enterContext(patch('custom_components.echo_experience.assist.area_names', return_value=[('kitchen', 'kitchen'), ('bedroom', 'bedroom')]))
        await self.start(self.runtime).async_start()

    async def say(self, text, device='esp-kitchen'):
        return await self.runtime.pilot.respond(NS(text=text, device_id=device, context=NS(user_id=None)))

    def ringing(self, device='esp-kitchen'):
        return [(i.name, i.created_duration.total_seconds()) for i in self.lists[device].timers]

    async def test_set_kept_and_rung(self):
        self.assertEqual(await self.say('Set an alarm for 7 AM'), 'Alarm set for 7 AM tomorrow.')
        self.assertEqual(self.runtime.pilot.last['intent'], 'alarm.set')
        self.assertEqual([a['device_id'] for a in self.stored['alarms']], ['esp-kitchen'])
        self.assertEqual(self.runtime.timers(self.kitchen), [], 'no timer counts down through the night')
        self.assertEqual(await self.say('Set an alarm for 7 tomorrow'), 'There is already an alarm for 7 AM tomorrow.')
        await self.pass_time(EVENING + timedelta(hours=9))
        self.assertEqual(self.ringing(), [])
        await self.pass_time(EVENING.replace(day=24, hour=7, minute=0))
        self.assertEqual(self.ringing(), [('7 AM alarm', 1.0)])
        self.assertEqual(self.ringing('esp-bedroom'), [])
        self.assertEqual((self.stored, self.waiting), ({'alarms': []}, []))

    async def test_several_alarms_each_ring_at_their_time(self):
        await self.say('Set an alarm for 10 PM')
        await self.say('Set an alarm for 7 AM')
        self.assertEqual(await self.say('What alarms do I have?'), 'There are 2 alarms set for 10 PM today and 7 AM tomorrow.')
        await self.pass_time(EVENING.replace(hour=22, minute=0))
        self.assertEqual(self.ringing(), [('10 PM alarm', 1.0)])
        self.assertEqual(await self.say('When is my next alarm?'), 'There is an alarm set for 7 AM tomorrow.')
        await self.pass_time(EVENING.replace(day=24, hour=7, minute=0))
        self.assertEqual([name for name, _ in self.ringing()], ['10 PM alarm', '7 AM alarm'])

    async def test_cancel(self):
        self.assertEqual(await self.say('Cancel my alarm'), 'There are no alarms set on this Echo.')
        await self.say('Set an alarm for 7 AM')
        await self.say('Set an alarm for 8 AM on Friday')
        self.assertIn('Say which one to cancel', await self.say('Cancel my alarm'))
        self.assertEqual(await self.say('Cancel the 9 AM alarm'), 'There is no alarm for that time. There are alarms for 7 AM tomorrow and 8 AM on Friday.')
        self.assertIn('no alarm for that time', await self.say('Cancel the 8 AM alarm for tomorrow'))
        self.assertEqual(len(self.stored['alarms']), 2)
        self.assertIn('no alarm for then', await self.say("Cancel Saturday's alarm"))
        self.assertIn('no alarm for then', await self.say('Cancel the alarm for Friday evening'))
        self.assertEqual(await self.say("Cancel tomorrow's alarm"), 'Cancelled the alarm for 7 AM tomorrow.')
        await self.say('Set an alarm for 7 AM')
        self.assertEqual(await self.say('Cancel the 8 AM alarm'), 'Cancelled the alarm for 8 AM on Friday.')
        await self.say('Set an alarm for 9 AM')
        self.assertEqual(await self.say('Cancel all alarms'), 'Cancelled the alarms for 7 AM tomorrow and 9 AM tomorrow.')
        await self.pass_time(EVENING + timedelta(days=3))
        self.assertEqual(self.ringing(), [])

    async def test_cancel_while_one_sounds_leaves_tomorrows_alone(self):
        await self.say('Set an alarm for 7 AM')
        self.kiosk(event_type='finished', name='9 PM alarm', total_seconds=1)
        self.runtime.dismiss = AsyncMock(return_value={'status': 'dismissed', 'timers': ['9 PM alarm']})
        self.assertEqual(await self.say('Turn off the alarm'), 'Alarm stopped.')
        self.assertEqual(len(self.stored['alarms']), 1)

    async def test_stop_says_alarm_and_the_timer_is_not_repeatable(self):
        self.kiosk(event_type='finished', name='7 AM alarm', total_seconds=1)
        self.assertIsNone(self.runtime.pilot.finished)
        route = StopRoute(self.hass, self.runtime)
        route.legacy_enabled = lambda: False
        route.owners = {'esp-kitchen': 'echo_show_8'}
        route.origin_device = lambda _: 'esp-kitchen'
        self.runtime.playback_target = Mock(return_value=None)
        for names, reply in ((['7 AM alarm'], 'Alarm stopped.'), (['pasta'], 'Timer stopped.'), (['7 AM alarm', 'pasta'], 'Timer stopped.')):
            self.runtime.dismiss_for_device = AsyncMock(return_value={'status': 'dismissed', 'timers': names})
            self.assertEqual(await route.answer(NS(text='stop', context=None)), reply)

    async def test_an_echo_that_is_away_rings_when_it_is_back(self):
        await self.say('Set an alarm for 10 PM')
        self.lists['esp-kitchen']._entry_data.available = False
        self.now = EVENING.replace(hour=22, minute=0)
        naps = self.runtime.alarms.sleep
        async def nap(seconds):
            await naps(seconds)
            self.lists['esp-kitchen']._entry_data.available = self.now >= EVENING.replace(hour=22, minute=2)
        self.runtime.alarms.sleep = nap
        with self.assertLogs(alarms._LOGGER, 'WARNING') as logs:
            await self.pass_time(self.now)
        self.assertEqual(len(logs.output), 1, 'said once, not every five seconds')
        self.assertEqual(self.ringing(), [('10 PM alarm', 1.0)])
        self.assertEqual(self.stored, {'alarms': []})

    async def test_one_that_never_could_ring_is_reported(self):
        await self.say('Set an alarm for 10 PM')
        self.lists['esp-kitchen']._entry_data.available = False
        with self.assertLogs(alarms._LOGGER, 'ERROR'):
            await self.pass_time(EVENING.replace(hour=22, minute=0))
        self.assertEqual(self.ringing(), [])
        self.assertEqual(self.stored, {'alarms': []})
        self.assertIn(('persistent_notification', 'create'), [c.args[:2] for c in self.hass.services.async_call.await_args_list])

    async def test_a_restart_keeps_alarms_and_rings_one_just_missed(self):
        await self.say('Set an alarm for 10 PM')
        await self.say('Set an alarm for 7 AM')
        kept = self.stored
        self.runtime.alarms.stop()
        self.assertEqual(self.waiting, [])
        again = self.start(self.runtime, kept)
        self.now = EVENING.replace(hour=22, minute=3)
        await again.async_start()
        for task in list(self.tasks):
            await task
        self.assertEqual(self.ringing(), [('10 PM alarm', 1.0)])
        self.assertEqual(await self.say('What alarms are set?'), 'There is an alarm set for 7 AM tomorrow.')

    async def test_a_failed_save_sets_nothing(self):
        self.runtime.alarms.store.async_save = AsyncMock(side_effect=OSError)
        self.assertIn("couldn't confirm", await self.say('Set an alarm for 7 AM'))
        self.assertEqual((self.runtime.alarms.alarms, self.waiting), ([], []))

    # ---- through the language model
    async def tool(self, said, **args):
        with patch('custom_components.echo_experience.user_said', return_value=said):
            return await self.runtime.execute(self.kitchen, 'alarm', args, origin='esp-kitchen')

    async def test_the_users_own_words_beat_the_models_arguments(self):
        result = await self.tool('Set an alarm for 7 AM', operation='set', time='19:00', day='today')
        self.assertEqual(result['message'], 'Alarm set for 7 AM tomorrow.')
        result = await self.tool('Cancel all my alarms', operation='cancel', time='21:30')
        self.assertEqual(result['message'], 'Cancelled the alarm for 7 AM tomorrow.')

    async def test_other_wordings_use_the_models_time(self):
        for said, time, day, expected in (
                ('I need to be up by half six tomorrow, set an alarm', '06:30', 'tomorrow', '6:30 AM tomorrow'),
                ('Set an alarm for 5 on the second of January', '17:00', '2027-01-02', '5 PM on Saturday 2 January'),
                ('An alarm for 6 PM on the 2nd of January please', '18:00', '2017-01-02', '6 PM on Saturday 2 January'),
                ('Can I have an alarm at 7?', '07:00', 'today', '7 AM tomorrow'),
                ('I want an alarm for 8 on Friday', '08:00', 'Friday', '8 AM on Friday')):
            with self.subTest(said=said):
                self.assertEqual((await self.tool(said, operation='set', time=time, day=day))['message'], f'Alarm set for {expected}.')
        self.assertEqual(len((await self.tool('Any alarms on?', operation='list'))['alarms']), 5)
        result = await self.tool('I do not need the alarm on Friday any more', operation='cancel', time='00:00')
        self.assertEqual(result['message'], 'Cancelled the alarm for 8 AM on Friday.')

    async def test_what_the_model_may_not_do(self):
        for said, args, message in (
                ('Set an alarm', {'time': '07:00'}, alarms.NO_TIME), ('I want an alarm for 7', {}, alarms.NO_TIME),
                ('I want an alarm at 7 every weekday', {'time': '07:00', 'day': 'monday'}, alarms.ONE_DAY),
                ('Set an alarm in the bedroom for 7', {'time': '07:00'}, alarms.OTHER_ROOM),
                ('Set a bedtime alarm for the bedroom for 7', {'time': '07:00'}, alarms.OTHER_ROOM),
                ('I want an alarm at 7', {'time': 'seven-ish'}, alarms.NO_TIME),
                ('I want an alarm on the 1st of December at 7', {'time': '07:00', 'day': 'the first'}, 'day of the week')):
            with self.subTest(said=said), self.assertRaisesRegex(ValueError, message):
                await self.tool(said, operation='set', **args)
        self.assertEqual(self.runtime.alarms.alarms, [])


class DotTest(Fixture, RoomTests):
    """A Dot that answers for itself rings itself, and keeps its alarms apart from the kitchen's."""
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.start(self.r).async_start()
        self.lists['esp-bedroom'] = FakeList()

    async def ask(self, text, area='bedroom'):
        pilot = self.r.pilots[area]
        pilot.enabled = True
        return await pilot.respond(NS(text=text, device_id='esp-' + area, context=NS(user_id=None)))

    async def test_bedroom(self):
        self.r.voice_area = Mock(side_effect=lambda p, origin: p['area_id'])
        self.assertEqual(await self.ask('Wake me up at 7'), 'Alarm set for 7 AM tomorrow.')
        self.assertEqual(await self.ask('What alarms are set?', 'study'), 'There are no alarms set on this Echo.')
        self.states['binary_sensor.bedroom_timer_ringing'].state = 'on'
        self.assertEqual(await self.ask('Cancel the alarm'), alarms.SOUNDING)
        self.states['binary_sensor.bedroom_timer_ringing'].state = 'off'
        await self.pass_time(EVENING.replace(day=24, hour=7, minute=0))
        self.assertEqual([i.name for i in self.lists['esp-bedroom'].timers], ['7 AM alarm'])

    async def test_a_finished_alarm_is_not_the_timer_to_set_again(self):
        pilot = self.r.pilots['bedroom']
        ended = alarms.dt_util.utcnow()
        pilot.archive_after = ended - timedelta(minutes=1)
        item = Item('a', '7 AM alarm', 1, 'finished')
        item.ended_at = ended
        pilot.dot_finish(NS(list_for=lambda _: NS(timers=[item])), 'esp-bedroom')
        self.assertIsNone(pilot.finished)


# The room fixture's own tests run in their own module.
for name in [n for n in dir(RoomTests) if n.startswith('test_') and n not in DotTest.__dict__]:
    setattr(DotTest, name, None)
del RoomTests, ListBase
