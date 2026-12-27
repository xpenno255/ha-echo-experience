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
from custom_components.echo_experience.core import identities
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

    def test_days_to_repeat_on(self):
        week, all_days = (0, 1, 2, 3, 4), tuple(range(7))
        for text, days in {
            'Set an alarm for 7 AM every day': all_days, 'Set an alarm for 7 every weekday': week, 'Wake me up at 7 on weekdays': week,
            'Set an alarm for 7 on Fridays': (4,), 'Set a daily alarm for 7': all_days, 'Set an alarm for 7 Monday to Friday': week,
            'Set a repeating 7 AM alarm every day': all_days, 'Wake me every weekday morning at 7': week, 'Set an alarm every Saturday and Sunday at 7 AM': (5, 6),
            'Set an alarm for 7 AM every Monday, Wednesday and Friday.': (0, 2, 4), 'Wake me up at seven every morning': all_days,
            'Set an alarm for 7 at weekends': (5, 6), 'Set an alarm for 7 a.m. and repeat it every weekday': week, 'Set a weekday alarm for 7': week,
        }.items():
            with self.subTest(text=text):
                self.assertEqual(request(text), days and ('set', When(7, 0, request(text)[1].half, days=days, waking='Wake' in text)))
        self.assertEqual(request('Set an alarm for 10 every night')[1], When(10, 0, 'pm', days=all_days))

    def test_repeats_that_alarms_do_not_have(self):
        for text in ('Set a repeating 7 AM alarm', 'Set an alarm for 7 on Monday and Tuesday', 'Set an alarm for 7 every other day', 'Set an alarm for 7 every month'):
            with self.subTest(text=text):
                self.assertEqual(recognize(text), ('alarm.refused', alarms.WHICH_DAYS))
        self.assertIsNone(recognize('Play Every Day by Buddy Holly'))
        self.assertIsNone(recognize('What is on every Friday?'))

    def test_snooze_skip_and_move(self):
        for text, wanted in {
            'Snooze.': ('snooze', 10), 'Alexa, snooze the alarm for five minutes': ('snooze', 5), 'Snooze for another 15 minutes': ('snooze', 15),
            'Snooze for half an hour': ('snooze', 30), 'Snooze for an hour': ('snooze', 60), 'Wake me again in ten minutes': ('snooze', 10),
            'Cancel the snooze': ('cancel', When(None, day='snooze')),
            "Skip tomorrow's alarm": ('skip', When(None, day='tomorrow')), 'Skip the alarm on Friday': ('skip', When(None, day=4)),
            'Skip my next alarm': ('skip', When(None, day='next')), 'Skip the alarm': ('skip', None),
            'Move my alarm to 8': ('move', alarms.Move(None, When(8))), 'Change my 7 AM alarm to 7:30': ('move', alarms.Move(When(7, 0, 'am'), When(7, 30))),
            "Change tomorrow's alarm to half past six": ('move', alarms.Move(When(None, day='tomorrow'), When(6, 30))),
            'Move the alarm from 7 to ten to seven': ('move', alarms.Move(When(7), When(6, 50))),
            'Cancel the weekday alarm': ('cancel', When(None, days=(0, 1, 2, 3, 4))), 'Cancel my every weekday alarm': ('cancel', When(None, days=(0, 1, 2, 3, 4))),
            'Snooze the news': None, 'Skip this song': None, 'Move the timer to 8': None, 'Change the alarm to loud': None,
        }.items():
            with self.subTest(text=text):
                self.assertEqual(request(text), wanted)

    def test_another_room(self):
        for text in ('Set an alarm for 7 AM in the bedroom', 'Set a bedroom alarm for 7 AM', 'Set an alarm in the bedroom for 7 AM', 'Set an alarm for 7 AM on the bedroom Echo'):
            self.assertEqual(recognize(text), ('alarm.set', alarms.Elsewhere(When(7, 0, 'am'), 'bedroom')), text)
        self.assertEqual(recognize('Set an alarm for 7 AM in the kitchen'), ('alarm.set', When(7, 0, 'am')))
        self.assertEqual(recognize('What alarms are set in the bedroom?'), ('alarm.list', alarms.Elsewhere(None, 'bedroom')))
        self.assertEqual(recognize('Turn off the bedroom lights')[0], 'light.other')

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
        next(p for p in self.runtime.profiles if any(i['device_id'] == 'esp-bedroom' for i in identities(p)))['area_id'] = 'bedroom'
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
        self.assertEqual((self.stored['alarms'], self.waiting), ([], []))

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
        self.assertEqual(self.stored['alarms'], [])

    async def test_one_that_never_could_ring_is_reported(self):
        await self.say('Set an alarm for 10 PM')
        self.lists['esp-kitchen']._entry_data.available = False
        with self.assertLogs(alarms._LOGGER, 'ERROR'):
            await self.pass_time(EVENING.replace(hour=22, minute=0))
        self.assertEqual(self.ringing(), [])
        self.assertEqual(self.stored['alarms'], [])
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

    async def morning(self, day, hour=7, minute=0):
        """Time passes until then; the alarms that rang since."""
        before = len(self.ringing())
        await self.pass_time(datetime(2026, 12, day, hour, minute, tzinfo=LONDON))
        return [name for name, _ in self.ringing()[before:]]

    async def test_a_repeating_alarm_rings_on_its_days(self):
        self.assertEqual(await self.say('Set an alarm for 7 AM every weekday'), 'Alarm set for 7 AM every weekday.')
        self.now += timedelta(minutes=1)
        self.assertEqual(await self.say('Set an alarm for 7 AM on weekdays'), 'There is already an alarm for 7 AM every weekday.')
        self.assertEqual(await self.say('Set an alarm for 7 AM tomorrow'), 'There is already an alarm for 7 AM every weekday.')
        self.assertEqual(await self.morning(24), ['7 AM alarm'])
        self.assertEqual(await self.morning(25), ['7 AM alarm'])
        self.assertEqual(await self.morning(26), [])
        self.assertEqual(await self.morning(27), [])
        self.assertEqual(await self.say('What alarms are set?'), 'There is an alarm set for 7 AM every weekday.')
        self.assertEqual(await self.morning(28), ['7 AM alarm'])
        self.assertEqual(await self.say('Cancel the weekday alarm'), 'Cancelled the alarm for 7 AM every weekday.')
        self.assertEqual(await self.morning(29), [])

    async def test_one_day_of_a_repeating_alarm_is_left_out(self):
        await self.say('Set an alarm for 7 AM every day')
        self.assertEqual(await self.say("Skip tomorrow's alarm"), 'The 7 AM alarm will not ring tomorrow. It rings again at 7 AM on Friday.')
        self.assertEqual(await self.say('What alarms are set?'), 'There is an alarm set for 7 AM every day, except tomorrow.')
        self.assertEqual(await self.say("Cancel Saturday's alarm"), 'The 7 AM alarm will not ring on Saturday.')
        self.assertEqual([await self.morning(d) for d in (24, 25, 26, 27)], [[], ['7 AM alarm'], [], ['7 AM alarm']])
        self.assertEqual(self.stored['alarms'][0]['skip'], ['2026-12-26'])
        await self.morning(28)
        self.assertEqual(self.stored['alarms'][0]['skip'], [])

    async def test_a_repeating_alarm_missed_while_away_is_kept(self):
        await self.say('Set an alarm for 7 AM every day')
        self.runtime.alarms.stop()
        again = self.start(self.runtime, self.stored)
        self.now = datetime(2026, 12, 26, 12, tzinfo=LONDON)
        with self.assertLogs(alarms._LOGGER, 'ERROR'):
            await again.async_start()
            for task in list(self.tasks):
                await task
        self.assertEqual(self.ringing(), [])
        self.assertEqual(await self.morning(27), ['7 AM alarm'])

    async def test_moving(self):
        self.assertEqual(await self.say('Move my alarm to 8'), 'There are no alarms set on this Echo.')
        await self.say('Set an alarm for 7 AM')
        self.assertEqual(await self.say('Move my alarm to 7:30'), 'Alarm moved to 7:30 AM tomorrow.')
        await self.say('Set an alarm for 11 AM every weekday')
        self.assertIn('Say which one to move', await self.say('Move my alarm to 8'))
        self.assertEqual(await self.say('Move the 11 AM alarm to one'), 'Alarm moved to 1 PM every weekday.')
        self.assertEqual(await self.say('Change the 7:30 alarm to 9 on Friday'), 'Alarm moved to 9 AM on Friday.')
        self.assertEqual(await self.say("Move tomorrow's alarm to 2 PM"), 'Alarm moved to 2 PM tomorrow.')
        self.assertEqual(await self.say('What alarms are set?'),
                         'There are 3 alarms set for 2 PM tomorrow, 9 AM on Friday and 1 PM every weekday, except tomorrow.')
        self.assertEqual(await self.say('Change the 9 AM alarm to 10 every Saturday'), 'Alarm moved to 10 AM every Saturday.')

    async def test_moving_one_day_and_by_a_length(self):
        await self.say('Set an alarm for 6:30 every morning')
        self.assertEqual(await self.say('Move the 6:30 alarm to 7 on Friday'), 'Alarm moved to 7 AM on Friday.')
        self.assertEqual(await self.say('What alarms are set?'), 'There are 2 alarms set for 6:30 AM every day, except on Friday, and 7 AM on Friday.')
        self.assertEqual(await self.say('Can you make my 6:30 alarm half an hour later?'), 'Alarm moved to 7 AM every day, except on Friday.')
        self.assertEqual([await self.morning(24), await self.morning(25), await self.morning(26)], [['7 AM alarm']] * 3)
        self.assertEqual(await self.say('Make my alarm 10 minutes earlier'), 'Alarm moved to 6:50 AM every day.')

    async def test_a_model_that_sets_each_day_by_itself(self):
        for day in ('Saturday', 'Sunday'):
            result = await self.tool('I need to get up at 9 on Saturdays and Sundays', operation='set', time='09:00', day=day)
            self.assertEqual(result['message'], 'Alarm set for 9 AM every Saturday and Sunday.')
        self.assertEqual(len(self.stored['alarms']), 1)

    async def test_snooze(self):
        self.assertEqual(await self.say('Snooze'), alarms.NO_SNOOZE)
        await self.say('Set an alarm for 7 AM every day')
        self.assertEqual(await self.morning(24), ['7 AM alarm'])
        self.runtime.dismiss = AsyncMock(return_value={'status': 'dismissed', 'timers': ['7 AM alarm']})
        self.kiosk(event_type='finished', name='7 AM alarm', total_seconds=1)
        self.assertEqual(await self.say('Snooze'), 'Snoozed until 7:10 AM.')
        self.runtime.dismiss.assert_awaited_once()
        self.runtime.ringing.clear()
        self.assertEqual(await self.morning(24, 7, 10), ['7:10 AM alarm'])
        self.assertEqual(await self.say('Snooze for five minutes'), 'Snoozed until 7:15 AM.')
        self.assertEqual(await self.say('Turn off the alarm'), 'Cancelled the alarm for 7:15 AM today.')
        self.assertEqual(await self.morning(24, 7, 45), [])
        self.assertEqual(await self.say('Snooze'), alarms.NO_SNOOZE, 'too long ago')
        self.assertEqual(await self.morning(25), ['7 AM alarm'])

    async def test_snooze_does_not_claim_silence(self):
        await self.say('Set an alarm for 7 AM')
        await self.morning(24)
        self.kiosk(event_type='finished', name='7 AM alarm', total_seconds=1)
        self.runtime.dismiss = AsyncMock(return_value={'status': 'unconfirmed', 'timers': ['7 AM alarm']})
        self.assertEqual(await self.say('Snooze'), alarms.SOUNDING)
        self.assertEqual(self.stored['alarms'], [])

    async def test_schedules_that_overlap_ring_once_and_none_is_lost(self):
        at = lambda day, hour=7, minute=0: EVENING.replace(day=day, hour=hour, minute=minute)
        self.assertEqual(await self.say('Set an alarm for 7 AM every day'), 'Alarm set for 7 AM every day.')
        self.now += timedelta(seconds=30)
        self.assertEqual(await self.say('Set an alarm for 7 AM every Thursday'), 'There is already an alarm for 7 AM every day.')
        self.assertEqual(await self.say('Skip my alarm tomorrow'), 'The 7 AM alarm will not ring tomorrow. It rings again at 7 AM on Friday.')
        self.now += timedelta(seconds=30)
        self.assertEqual(await self.say('Set an alarm for 7 AM every day'), 'There is already an alarm for 7 AM every day, except tomorrow.')
        await self.say('Cancel all alarms')
        await self.say('Set an alarm for 7 AM every weekday')
        await self.say('Set an alarm for 7 AM every Friday and Saturday')
        await self.pass_time(at(24))
        await self.pass_time(at(25))
        self.assertEqual(len(self.ringing()), 2, 'Thursday, and Friday once')
        self.assertEqual(len(self.stored['alarms']), 2)

    async def test_two_rooms_at_the_same_time_both_ring(self):
        """A task that runs at once takes its alarm out while the others are looked at."""
        def eager(coro, name):
            return asyncio.Task(coro, loop=asyncio.get_running_loop(), eager_start=True)
        self.runtime.start_alarm = AsyncMock()
        await self.say('Set an alarm for 7 AM')
        await self.say('Set an alarm in the bedroom for 7 AM every day')
        with patch.object(self.runtime.alarms.hass, 'async_create_background_task', eager):
            self.now = EVENING.replace(day=24, hour=7)
            self.runtime.alarms.schedule()
            await asyncio.sleep(0)
        self.assertEqual(sorted(c.args[1] for c in self.runtime.start_alarm.await_args_list), ['esp-bedroom', 'esp-kitchen'])

    async def test_moving_onto_another_leaves_one(self):
        await self.say('Set an alarm for 7 AM')
        await self.say('Set an alarm for 8 AM')
        self.assertEqual(await self.say('Move the 8 AM alarm to 7 AM'), 'Alarm moved to 7 AM tomorrow.')
        self.assertEqual(len(self.stored['alarms']), 1)

    async def test_moving_over_midnight(self):
        for set_to, move, answer in (
                ('11:50 PM tomorrow', 'Make my alarm 20 minutes later', '12:10 AM on Friday'), ('12:15 AM on Friday', 'Make my alarm 30 minutes earlier', '11:45 PM tomorrow'),
                ('11:30 PM tomorrow', 'Move my alarm to 12:30 AM', '12:30 AM on Friday'), ('11:30 PM tomorrow', 'Move my alarm to 1', '1 AM on Friday'),
                ('11 PM tomorrow', 'Move my alarm to midnight', 'midnight tomorrow night'), ('7 AM on Friday', 'Move my alarm to 10 PM', '10 PM on Friday'),
                ('11 AM tomorrow', 'Move my alarm to 1', '1 PM tomorrow'), ('11:50 PM every weekday', 'Make my alarm 20 minutes later', '12:10 AM every Tuesday, Wednesday, Thursday, Friday and Saturday'),
                ('7 AM every weekday', 'Move my alarm to 8', '8 AM every weekday')):
            with self.subTest(move=move, set_to=set_to):
                await self.say(f'Set an alarm for {set_to}')
                self.assertEqual(await self.say(move), f'Alarm moved to {answer}.')
                await self.say('Cancel all alarms')

    async def test_moving_leaves_the_other_days_alone(self):
        await self.say('Set an alarm for 7 AM every weekday')
        self.assertEqual(await self.say('Move my alarm to 9 on Saturday'), 'Alarm set for 9 AM on Saturday. The one for 7 AM every weekday stays.')
        await self.say('Cancel all alarms')
        await self.say('Set an alarm for 7 AM every day')
        await self.say('Skip my alarm tomorrow')
        self.assertEqual(await self.say('Move my alarm to 8 AM tomorrow'), 'Alarm set for 8 AM tomorrow. The one for 7 AM every day, except tomorrow stays.')
        await self.say("Cancel tomorrow's alarm")
        self.assertEqual(await self.say('Move my alarm to 8 AM every weekday'), 'Alarm moved to 8 AM every weekday, except tomorrow.')
        await self.say('Cancel all alarms')
        await self.say('Set an alarm for 7 AM every day')
        self.assertEqual(await self.say('Move my next alarm to 8'), 'Alarm moved to 8 AM tomorrow.')
        self.assertEqual(await self.say('What alarms do I have?'), 'There are 2 alarms set for 8 AM tomorrow and 7 AM every day, except tomorrow.')

    async def test_one_that_rang_does_not_ring_again_because_it_was_moved(self):
        await self.say('Set an alarm for 7 AM every day')
        await self.pass_time(EVENING.replace(day=24, hour=7, minute=0))
        self.now = EVENING.replace(day=24, hour=7, minute=20)
        self.assertEqual(await self.say('Move my alarm to 8 AM'), 'Alarm moved to 8 AM every day.')
        await self.pass_time(EVENING.replace(day=24, hour=8, minute=0))
        self.assertEqual(len(self.ringing()), 1)
        await self.pass_time(EVENING.replace(day=25, hour=8, minute=0))
        self.assertEqual(len(self.ringing()), 2)

    async def test_cancel_just_after_it_rang_keeps_the_next_days(self):
        await self.say('Set an alarm for 7 AM every day')
        await self.pass_time(EVENING.replace(day=24, hour=7, minute=0))
        self.runtime.ringing.clear()  # the wake word has silenced it
        self.assertEqual(await self.say('Cancel the alarm'), 'The alarm has stopped. The one for 7 AM every day is still set.')
        self.assertEqual(await self.say('Cancel the alarm'), 'Cancelled the alarm for 7 AM every day.')

    async def test_cancel_the_next_one_only(self):
        await self.say('Set an alarm for 7 AM every day')
        self.assertEqual(await self.say('Cancel my next alarm'), 'The 7 AM alarm will not ring tomorrow. It rings again at 7 AM on Friday.')

    async def test_cancel_all_of_one_day_and_all_while_one_sounds(self):
        await self.say('Set an alarm for 7 AM tomorrow')
        await self.say('Set an alarm for 8 AM every day')
        await self.say('Set an alarm for 9 AM on Friday')
        self.assertEqual(await self.say('Cancel all alarms for tomorrow'), 'Cancelled the alarms for 8 AM tomorrow and 7 AM tomorrow.')
        self.assertEqual(await self.say('What alarms do I have?'), 'There are 2 alarms set for 8 AM every day, except tomorrow, and 9 AM on Friday.')
        await self.pass_time(EVENING.replace(day=25, hour=8, minute=0))
        self.assertEqual(await self.say('Cancel all my alarms'), 'Cancelled the alarms for 9 AM today and 8 AM every day.')

    async def test_what_was_snoozed_goes_with_its_alarm(self):
        await self.say('Set an alarm for 7 AM every day')
        await self.pass_time(EVENING.replace(day=24, hour=7, minute=0))
        self.now = EVENING.replace(day=24, hour=7, minute=0, second=37)
        self.assertEqual(await self.say('Snooze'), 'Snoozed until 7:10 AM.')
        self.assertEqual(await self.say('Cancel the 7 AM alarm'), 'Cancelled the alarms for 7 AM every day and 7:10 AM today.')
        await self.say('Set an alarm for 7:01 AM')
        await self.pass_time(EVENING.replace(day=24, hour=7, minute=1, second=20))
        await self.say('Snooze')
        self.assertEqual(await self.say('Cancel the 7:11 AM alarm for today'), 'Cancelled the alarm for 7:11 AM today.')

    async def test_snooze_leaves_a_timer_alone(self):
        await self.say('Set an alarm for 7 AM')
        await self.pass_time(EVENING.replace(day=24, hour=7, minute=0))
        self.runtime.ringing[self.kitchen['id']] = {'x': {'id': 'x', 'name': 'pasta', 'finished_at': __import__('time').time()}}
        self.assertIn('A timer is sounding', await self.say('Snooze'))

    async def test_a_restart_while_it_rings_can_still_be_snoozed(self):
        await self.say('Set an alarm for 7 AM')
        await self.pass_time(EVENING.replace(day=24, hour=7, minute=0))
        self.assertEqual(self.stored['rung'], {'esp-kitchen': [self.now.timestamp(), 7, 0]})
        self.runtime.ringing.clear()
        again = self.start(self.runtime, self.stored)
        self.now = EVENING.replace(day=24, hour=7, minute=2)
        await again.async_start()
        self.assertEqual(await self.say('Snooze'), 'Snoozed until 7:12 AM.')

    async def test_back_after_days_away_rings_what_was_just_due(self):
        await self.say('Set an alarm for 7 AM every day')
        self.runtime.alarms.stop()
        again = self.start(self.runtime, self.stored)
        self.now = EVENING.replace(day=27, hour=7, minute=10)
        with self.assertLogs(level='ERROR'):
            await again.async_start()
            for _ in range(4):
                for task in list(self.tasks):
                    await task
        self.assertEqual(self.ringing(), [('7 AM alarm', 1.0)])

    async def test_one_waiting_for_its_echo_can_be_cancelled(self):
        await self.say('Set an alarm for 7 AM')
        self.runtime.alarms.stop()
        self.now = EVENING.replace(day=24, hour=7, minute=1)
        self.assertEqual(await self.say('What alarms do I have?'), 'Alarms are not available right now.')
        waiting = self.runtime.alarms
        waiting.closed = False
        self.assertEqual(await self.say('Cancel all alarms'), 'Cancelled the alarm for 7 AM today.')

    async def test_a_clock_time_that_does_not_exist_one_night(self):
        self.now = datetime(2027, 3, 27, 21, tzinfo=LONDON)
        self.assertEqual(await self.say('Set an alarm for 1:30 AM every day'), 'Alarm set for 1:30 AM every day.')
        self.assertEqual(await self.say('Cancel the 1:30 AM alarm'), 'Cancelled the alarm for 1:30 AM every day.')

    async def rung_on(self, *days, hour=7, minute=0):
        """The days of this list (of December, or January from 32 on) on which something rings at this time."""
        found = []
        for day in days:
            if await self.morning_of(datetime(2026, 12, 1, hour, minute, tzinfo=LONDON) + timedelta(days=day - 1)):
                found.append(day)
        return found

    async def morning_of(self, at):
        before = len(self.ringing())
        await self.pass_time(at)
        return self.ringing()[before:]

    async def test_a_snooze_and_the_next_minute_are_two(self):
        await self.say('Set an alarm for 7 AM every day')
        await self.say('Set an alarm for 7:11 AM')
        await self.pass_time(EVENING.replace(day=24, hour=7, minute=0))
        self.now = EVENING.replace(day=24, hour=7, minute=0, second=25)
        await self.say('Snooze')
        self.assertEqual(len(await self.morning_of(EVENING.replace(day=24, hour=7, minute=10, second=25))), 1)
        self.assertEqual(len(await self.morning_of(EVENING.replace(day=24, hour=7, minute=11))), 1)

    async def test_cancelling_tomorrows_keeps_todays_snooze(self):
        await self.say('Set an alarm for 7 AM')
        await self.say('Set an alarm for 7 AM on Friday')
        await self.pass_time(EVENING.replace(day=24, hour=7, minute=0))
        self.now = EVENING.replace(day=24, hour=7, minute=0, second=40)
        await self.say('Snooze')
        self.assertEqual(await self.say("Cancel tomorrow's 7 AM alarm"), 'Cancelled the alarm for 7 AM tomorrow.')
        self.assertEqual(await self.say('What alarms do I have?'), 'There is an alarm set for 7:10 AM today.')

    async def test_a_day_left_out_twice_leaves_next_week_alone(self):
        for again in ('Move my alarm to 8 AM on Friday', 'Skip my alarm on Friday'):
            with self.subTest(again=again):
                self.now = EVENING
                await self.say('Set an alarm for 7 AM every day')
                await self.say('Skip my alarm on Friday')
                await self.say(again)
                self.assertEqual(self.runtime.alarms.alarms[0]['skip'], ['2026-12-25'])
                await self.say('Cancel all alarms')

    async def test_one_that_waits_still_rings_when_tomorrow_is_left_out(self):
        await self.say('Set an alarm in the bedroom for 7 AM every day')
        self.runtime.start_alarm = AsyncMock(side_effect=ValueError('away'))
        self.now = EVENING.replace(day=24, hour=7, minute=1)
        self.runtime.alarms.schedule()
        await asyncio.sleep(0)
        self.assertEqual(await self.say('Skip my alarm in the bedroom tomorrow'), 'The 7 AM alarm will not ring tomorrow.')
        self.runtime.start_alarm = AsyncMock()
        for _ in range(4):
            for task in list(self.tasks):
                await task
        self.runtime.start_alarm.assert_awaited_once()
        self.assertEqual(describe(self.runtime.alarms.local(self.runtime.alarms.alarms[0]), self.now), '7 AM on Saturday')

    async def test_moved_twice_after_it_rang(self):
        await self.say('Set an alarm for 7 AM every day')
        await self.pass_time(EVENING.replace(day=24, hour=7, minute=0))
        for minute, to in ((5, 8), (10, 9)):
            self.now = EVENING.replace(day=24, hour=7, minute=minute)
            await self.say(f'Move my alarm to {to} AM')
        self.assertEqual(await self.say('Skip the 9 AM alarm on Saturday'), 'The 9 AM alarm will not ring on Saturday.')
        self.assertEqual(await self.rung_on(24, 25, hour=9), [25])
        await self.say('Cancel all alarms')
        self.now = EVENING.replace(day=25)
        await self.say('Set an alarm for 7 AM every day')
        await self.pass_time(EVENING.replace(day=26, hour=7, minute=0))
        self.now = EVENING.replace(day=26, hour=7, minute=45)
        await self.say('Set an alarm for 6 AM on Tuesday')
        await self.say('Move the 7 AM alarm to midnight')
        self.assertEqual(await self.rung_on(27, 28, hour=0), [28])

    async def test_leaving_out_a_day_that_two_schedules_share(self):
        await self.say('Set an alarm for 7 AM every weekday')
        await self.say('Set an alarm for 7 AM every Friday and Saturday')
        await self.pass_time(EVENING.replace(day=24, hour=7, minute=0))
        self.now = EVENING.replace(day=24)
        self.assertIn('will not ring tomorrow', await self.say('Cancel my next alarm'))
        self.assertEqual(await self.rung_on(25, 26, 27, 28), [26, 28])
        self.now = EVENING.replace(day=29)
        self.assertIn('will not ring on Friday', await self.say('Skip the 7 AM alarm on Friday'))
        self.assertEqual(await self.rung_on(30, 31, 32, 33), [30, 31, 33])

    async def test_days_left_out_when_setting(self):
        self.assertEqual(await self.say('Set an alarm for 7 AM every day except Sunday'), 'Alarm set for 7 AM every Monday, Tuesday, Wednesday, Thursday, Friday and Saturday.')
        await self.say('Cancel all alarms')
        self.assertEqual(await self.say('Set an alarm for 7 AM every day except Friday through Sunday'), 'Alarm set for 7 AM every Monday, Tuesday, Wednesday and Thursday.')
        self.assertEqual(await self.say('Set an alarm for 9 AM every day starting on Monday'), alarms.LIMITS)

    async def test_the_models_day_counts_when_a_day_was_said(self):
        await self.say('Set an alarm for 7 AM every day')
        said = await self.tool('Please leave out my alarm on December 26', operation='skip', day='2026-12-26')
        self.assertEqual(said['message'], 'The 7 AM alarm will not ring on Saturday.')
        said = await self.tool('I want to sleep in tomorrow so please change my alarm to 9', operation='move', day='tomorrow', new_time='09:00')
        self.assertEqual(said['message'], 'Alarm moved to 9 AM tomorrow.')
        await self.say('Cancel all alarms')
        await self.say('Set an alarm for 7 AM every day')
        said = await self.tool('Move my alarm the day after tomorrow to 8 AM', operation='move', day='2026-12-25', new_time='08:00')
        self.assertEqual(said['message'], 'Alarm moved to 8 AM on Friday.')
        said = await self.tool('Do I have an alarm?', operation='cancel')
        self.assertIn('There are 2 alarms set', said['message'])
        said = await self.tool("I want Friday's alarm to be at 8:40 instead", operation='set', time='08:40', day='tomorrow')
        self.assertEqual(said['message'], 'Alarm set for 8:40 AM on Friday.')
        await self.say('Cancel the 8:40 AM alarm')
        said = await self.tool('Can you get me out of bed at 6:20 tomorrow?', operation='set', time='06:20', day='tomorrow')
        self.assertEqual(said['message'], 'Alarm set for 6:20 AM tomorrow.')
        await self.say('Cancel the 6:20 AM alarm')
        said = await self.tool('I need to get up at 7 in the bedroom', operation='set', time='07:00')
        self.assertIn('in the bedroom', said['message'])
        with self.assertRaisesRegex(ValueError, 'not about an alarm'):
            await self.tool("Set the heating to 21 at six o'clock", operation='set', time='21')
        with self.assertRaisesRegex(ValueError, 'not about an alarm'):
            await self.tool('Turn the heating up at six', operation='set', time='06:00')
        await self.say('Cancel all alarms')
        await self.say('Set an alarm for 6 AM every day')
        said = await self.tool("I want Friday's 6 AM alarm to be at 8 instead", operation='move', time='08:00', day='2026-12-25')
        self.assertEqual(said['message'], 'Alarm moved to 8 AM on Friday.')
        await self.say('Cancel all alarms')
        await self.say('Set an alarm for 7 AM every day')
        # A day nobody said is the model's guess, and does not turn "every day" into one.
        said = await self.tool('I would rather have my 7 AM alarm at 6', operation='move', day='tomorrow', time='07:00', new_time='06:00')
        self.assertEqual(said['message'], 'Alarm moved to 6 AM every day.')

    async def test_an_alarm_for_another_room(self):
        self.assertEqual(await self.say('Set an alarm for 7 AM in the bedroom'), 'Alarm set in the bedroom for 7 AM tomorrow.')
        self.assertEqual(await self.say('What alarms are set?'), 'There are no alarms set on this Echo.')
        self.assertEqual(await self.say('What alarms are set in the bedroom?'), 'There is an alarm set in the bedroom for 7 AM tomorrow.')
        self.assertEqual(await self.say('Set an alarm for 7 AM in the hall'), 'There is no Echo in the hall that can ring.')
        await self.morning(24)
        self.assertEqual((self.ringing(), self.ringing('esp-bedroom')), ([], [('7 AM alarm', 1.0)]))
        await self.say('Set an alarm for 8 AM in the bedroom')
        self.assertEqual(await self.say('Cancel the bedroom alarm'), 'Cancelled the alarm in the bedroom for 8 AM today.')

    async def test_the_model_asks_for_the_new_things(self):
        result = await self.tool('I need waking at seven every weekday, set an alarm', operation='set', time='07:00', day='monday')
        self.assertEqual(result['message'], 'Alarm set for 7 AM every weekday.')
        result = await self.tool('I want to get up at half seven instead, change it', operation='move', new_time='07:30')
        self.assertEqual(result['message'], 'Alarm moved to 7:30 AM every weekday.')
        result = await self.tool("I'm having a lie in tomorrow so skip the alarm", operation='skip', day='tomorrow')
        self.assertIn('will not ring tomorrow', result['message'])
        with self.assertRaisesRegex(ValueError, alarms.NO_SNOOZE):
            await self.tool('Let me sleep a bit longer', operation='snooze', minutes=10)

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
                ('I want an alarm at 7 every other week', {'time': '07:00', 'day': 'monday'}, alarms.WHICH_DAYS),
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
