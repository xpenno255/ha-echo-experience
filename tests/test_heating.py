"""The heating of a room, the hot water boost, "pause" with the TV on, and two requests in one."""
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

import test_experience  # noqa: F401 - bootstraps the package like the other suites
from custom_components.echo_experience import Experience, assist, heating
from custom_components.echo_experience.heating import Boost, Heat, request
from custom_components.echo_experience.kitchen_nlu import recognize
from custom_components.echo_experience.core import not_now
from custom_components.echo_experience.voice import twofold

AREAS = [('kitchen', 'kitchen'), ('bedroom', 'bedroom'), ('bedroom_2', 'spare room'), ('bedroom_2', 'bedroom 2')]


def climate(entity, name, target=18.9, state='heat'):
    return NS(entity_id=entity, state=state, attributes={'friendly_name': name, 'temperature': target, 'min_temp': 5.0, 'max_temp': 35.0})


def home(*extra, hidden=()):
    states = [climate('climate.a', 'Kitchen'), climate('climate.b', 'Bedroom', 15.6), climate('climate.c', 'Bedroom 2', None),
              climate('climate.old', 'Kitchen', 10), NS(entity_id='script.boost', state='off', attributes={'friendly_name': 'Boost Hot Water'}), *extra]
    return NS(states=NS(async_all=lambda domain: [s for s in states if s.entity_id.startswith(domain + '.')],
                        get={s.entity_id: s for s in states}.get),
              services=NS(async_call=AsyncMock())), lambda hass, assistant, entity: entity not in ('climate.old', *hidden)


class WordsTest(unittest.TestCase):
    def test_heating(self):
        for text, asked in {
            'Turn the heating up to twenty one.': Heat(None, 21), 'Alexa, set the heating to 20 degrees': Heat(None, 20),
            'Turn the heating down to 18.5': Heat(None, 18.5), 'Set the heating to nineteen and a half degrees': Heat(None, 19.5),
            'Can you set the kitchen heating to 19 please?': Heat('kitchen', 19), 'Set the temperature in the living room to 21 degrees': Heat('living room', 21),
            'Set the heating to 21 in the bedroom': Heat('bedroom', 21), 'Set the study to 20 degrees': Heat('study', 20),
            'Turn up the heating': Heat(None, by=1), 'Turn the heating down a bit': Heat(None, by=-1), 'Turn the bedroom heating up by two degrees': Heat('bedroom', by=2),
            'Turn down the heating in here': Heat(None, by=-1), "Turn the bedroom's radiator down": Heat('bedroom', by=-1),
            'Turn up the thermostat to 20': Heat(None, 20),
        }.items():
            with self.subTest(text=text):
                self.assertEqual(request(text), asked)
                self.assertEqual(recognize(text), ('heating.set', asked))

    def test_on_and_off_are_not_done(self):
        for text in ('Turn the heating off', 'Turn on the heating', 'Switch off the bedroom heating', 'Turn the heating in the study off'):
            self.assertEqual(request(text), Heat(None), text)

    def test_a_number_of_degrees_or_a_temperature(self):
        for text, heat in {
            'Turn the heating down five degrees': Heat(None, by=-5.0), 'Turn the heating up two degrees': Heat(None, by=2.0), 'Turn the heating up twenty one': Heat(None, to=21.0),
            'Turn the heating down to five degrees': Heat(None, to=5.0), 'Turn the heating up ten degrees': None, 'Set the heating 20': Heat(None, to=20.0),
        }.items():
            self.assertEqual(request(text), heat, text)

    def test_hot_water(self):
        for text, asked in {
            'Boost the hot water': Boost(), 'Boost the hot water for half an hour.': Boost(30), 'Turn on the hot water boost for an hour': Boost(60),
            'Boost the water for 20 minutes': Boost(20), 'Give the hot water a boost': Boost(), 'Cancel the hot water boost': Boost(on=False),
            'Turn the boost off': Boost(on=False), 'Start the hot water boost': Boost(),
            'Give me thirty minutes of hot water': Boost(30), 'Turn the hot water on for an hour': Boost(60), 'We need half an hour of hot water': Boost(30),
        }.items():
            with self.subTest(text=text):
                self.assertEqual(request(text), asked)

    def test_turning_up_nothing_in_particular(self):
        for text, bare in {'Turn it up.': True, 'Alexa, turn that down a bit please': True, 'Turn it up more': True, "It's cold in here": False, 'Turn the heating up': False, 'Make it warmer': False, '': False}.items():
            self.assertEqual(heating.of_what(text), bare, text)

    def test_something_else(self):
        for text in ('Is the heating on?', 'What is the heating set to?', "Don't turn the heating up", 'Set the volume to 20',
                     'Set the study to 20', 'Turn it up', 'Set the lights to 20 percent', 'Turn on the hot water', 'Give me a cup of hot water', 'Turn on the hot water for the bath', 'Is the hot water boost on?', 'Set a timer for 20 minutes',
                     'Turn the heating up and turn off the lights', 'Turn the TV up', 'Boost the volume', 'Turn the heating up to max', 'Set an alarm for 7', ''):
            with self.subTest(text=text):
                self.assertIsNone(request(text))


class HouseTest(unittest.IsolatedAsyncioTestCase):
    def runtime(self, hass, exposed, room='kitchen'):
        self.enterContext(patch.object(assist, 'area_names', return_value=AREAS))
        self.enterContext(patch('custom_components.echo_experience.async_should_expose', exposed))
        self.enterContext(patch.object(assist.er, 'async_get', return_value=NS(async_get=lambda e: None)))
        r = object.__new__(Experience)
        r.hass, r.voice_area = hass, Mock(return_value=room)
        return r

    async def do(self, r, asked):
        r.hass.services.async_call.reset_mock()
        send, said = await r.heating_plan({}, asked, None, 'dev')
        r.hass.services.async_call.assert_not_awaited()
        await send()
        domain, service, data = r.hass.services.async_call.await_args.args
        return said, f'{domain}.{service}', data

    async def test_the_right_room(self):
        r = self.runtime(*home())
        self.assertEqual(await self.do(r, Heat(None, 21.0)), ('Kitchen heating set to 21 degrees.', 'climate.set_temperature', {'entity_id': 'climate.a', 'temperature': 21.0}))
        self.assertEqual(await self.do(r, Heat('bedroom', by=1)), ('Bedroom heating set to 16.5 degrees.', 'climate.set_temperature', {'entity_id': 'climate.b', 'temperature': 16.5}))
        self.assertEqual((await self.do(r, Heat('spare room', 17.5)))[2]['entity_id'], 'climate.c')
        for asked in (Heat('oven', 20), Heat('hot water', 20), Heat('spare room', by=1)):
            with self.assertRaises(ValueError):
                await self.do(r, asked)
        with self.assertRaisesRegex(heating.Offline, 'only set the heating'):
            await self.do(r, Heat(None))
        with self.assertRaisesRegex(heating.Offline, 'from 5 to 35 degrees'):
            await self.do(r, Heat(None, 70.0))

    async def test_the_room_that_was_said_counts(self):
        r = self.runtime(*home())
        labels = [('bedroom', 'bedroom'), ('two', 'bedroom 2'), ('kitchen', 'kitchen')]
        with patch.object(assist, 'area_names', return_value=labels):
            for said, model, room in (('Warm up bedroom two to 20 degrees', 'bedroom 2', 'bedroom 2'), ('Warm up bedroom two to 20 degrees', None, 'bedroom 2'),
                                      ('Warm up the bedroom to 20', 'kitchen', 'bedroom'), ('Make it 20', 'kitchen', 'kitchen'), ('Make it 20 in here', None, None), ('Make it warmer in here, the bedroom is warm enough already', 'kitchen', None)):
                with patch('custom_components.echo_experience.user_said', return_value=said):
                    self.assertEqual(r.said_room({}, 'dev', model), room, (said, model))
            with patch('custom_components.echo_experience.user_said', return_value='Make it 20'), self.assertRaises(ValueError):
                r.said_room({}, 'dev', 'bedroom')

    async def test_offline_heating_is_said(self):
        hass, exposed = home()
        hass.states.get('climate.a').state = 'unavailable'
        with self.assertRaisesRegex(heating.Offline, 'unavailable') as caught:
            await self.do(self.runtime(hass, exposed), Heat(None, 20))
        self.assertEqual(caught.exception.spoken, 'The Kitchen heating is offline.')

    async def test_boost_lengths(self):
        r = self.runtime(*home())
        hour = "The boost runs for an hour. I've started it."
        for minutes, said in ((None, 'OK.'), (60, 'OK.'), (30, hour), (120, hour)):
            self.assertEqual(await self.do(r, Boost(minutes)), (said, 'script.turn_on', {'entity_id': 'script.boost'}))
        with self.assertRaises(ValueError):
            await self.do(r, Boost(on=False))

    async def test_a_short_boost_where_there_is_one(self):
        more = [NS(entity_id=f'script.{n}', state='off', attributes={'friendly_name': name}) for n, name in (('short', 'Short boost Hot water'), ('end', 'Cancel Hot Water Boost'))]
        r = self.runtime(*home(*more))
        self.assertEqual([(await self.do(r, Boost(m)))[2]['entity_id'] for m in (None, 30, 60, 20)], ['script.boost', 'script.short', 'script.boost', 'script.short'])
        self.assertEqual((await self.do(r, Boost(20)))[0], "The short boost runs for half an hour. I've started it.")
        self.assertEqual((await self.do(r, Boost(on=False)))[2]['entity_id'], 'script.end')


class PauseTest(unittest.TestCase):
    def meant(self, action, tv='on', **players):
        from custom_components.echo_experience import tv as module
        now = datetime(2026, 12, 26, 20)
        states = {'media_player.tv': NS(state=tv, last_changed=now, attributes={})}
        for name, (state, source, ago) in players.items():
            states['media_player.' + name] = NS(state=state, last_changed=now - timedelta(minutes=ago), attributes={'source': source})
        runtime = NS(televisions={'media_player.tv': []}, volume_players=lambda p: [e for e in states if e != 'media_player.tv'], playback_target=lambda p: None)
        with patch.object(module, 'televisions', return_value=['media_player.tv']):
            return module.Television(NS(states=NS(get=states.get)), runtime).meant({'music_player': 'x'}, 'living_room', action)

    def test_pause_and_play(self):
        self.assertTrue(self.meant('pause', sonos=('playing', 'TV', 5)), 'the speakers play the sound of the TV')
        self.assertTrue(self.meant('pause', sonos=('playing', 'TV', 5), ma=('playing', 'Queue', 5)))
        self.assertFalse(self.meant('pause', sonos=('playing', None, 5)), 'music, with the TV on beside it')
        self.assertTrue(self.meant('pause', sonos=('idle', None, 5)))
        self.assertFalse(self.meant('pause', tv='off', sonos=('idle', None, 5)))
        self.assertTrue(self.meant('play', sonos=('paused', None, 5)), 'the TV was touched last')
        self.assertFalse(self.meant('play', sonos=('paused', None, -5)), 'the music was paused last')


class TwoTest(unittest.TestCase):
    def test_split(self):
        known = {'turn off the lights', 'stop the music', 'turn off the tv', 'turn on the study lights', 'turn off the bedroom lights', 'turn off the hall lights',
                 'turn off landing lights', 'set a timer for ten minutes', 'play absolute radio', 'turn the lights off', 'turn the tv off', 'set the study heating to 20',
                 'set bedroom heating to 20', 'turn off the landing lights', 'turn off lights', 'turn off the kitchen lights', "what's the time"}
        for text, parts in {
            'Turn off the lights and stop the music.': ['Turn off the lights', 'stop the music'],
            'Turn off the lights and the TV': ['Turn off the lights', 'Turn off the TV'],
            'Turn on the study lights and turn off the bedroom lights': ['Turn on the study lights', 'turn off the bedroom lights'],
            'Turn off the hall and landing lights.': ['Turn off the hall lights', 'Turn off landing lights'],
            'Turn the lights and the TV off': ['Turn the lights off', 'Turn the TV off'],
            'Set the study and bedroom heating to 20': ['Set the study heating to 20', 'Set bedroom heating to 20'],
            'Set a timer for ten minutes and then play Absolute Radio': ['Set a timer for ten minutes', 'play Absolute Radio'],
            'Turn off the lights, turn off the TV and stop the music': ['Turn off the lights', 'turn off the TV', 'stop the music'],
            'Turn off the lights and lock the door': None, 'Play Simon and Garfunkel': None, 'Turn off the lights': None,
            "Turn off the lights and don't stop the music": None, 'And': None, '': None,
        }.items():
            with self.subTest(text=text):
                found = twofold.split(text, lambda part: part.casefold() in known)
                self.assertEqual(found and [p.casefold() for p in found], parts and [p.casefold() for p in parts])

    def test_the_part_that_switches_something(self):
        for text, parts in {
            'Alexa, turn off the lights and tell me a joke.': ['turn off the lights'],
            'Turn off the lights, set a timer for twelve minutes and stop the music': ['Turn off the lights'],
            "What's the weather tomorrow and turn on the study lights": ['turn on the study lights'],
            'Turn on the study lights and turn off the bedroom lights': ['Turn on the study lights', 'turn off the bedroom lights'],
            'Turn off the lights': [],  # The whole request was already tried.
            'In ten minutes, turn off the lights': [], 'Turn off the lights and the TV in ten minutes': [], 'When the film ends, turn off the lights': [],
            'At ten, turn off the lights and lock the door': [], "Don't play music and turn off the lights": [], 'Turn off the lights and lock up tonight': [],
            "Tell me a joke and don't turn off the lights": [], 'If it is dark, turn on the lights': [],
        }.items():
            with self.subTest(text=text):
                self.assertEqual(twofold.power_parts(text), parts)

    def test_more_than_the_switching(self):
        for text in ('Should I close the curtains and turn off the TV?', 'What happens if I say, turn off the TV?', 'On Friday, turn off the TV',
                     'Can you remind me tomorrow, turn off the TV?', 'At twenty past seven, turn off the TV', 'Turn off the lights, please', 'OK, turn off the lights', 'Turn off the lights, thank you', 'Turn off the lights, will you?', 'Turn off the lights, is that OK?', "Turn the TV off, when you're ready"):
            self.assertEqual(twofold.power_parts(text), [], text)
            self.assertFalse(twofold.more(text, 1), text)
        for text in ('Turn off the lights and tell me a joke', 'Set the bedroom heating to 19 and add milk to my shopping list'):
            self.assertTrue(twofold.more(text, 1), text)
        for text in ('Play Simon and Garfunkel', 'Play Wake Up and Make Love With Me', 'Set an alarm for 7', 'Turn off the lights and tell me a joke, please'):
            self.assertFalse(twofold.more(text, 2 if 'joke' in text else 1), text)

    def test_not_now(self):
        for text in ('Is the bedroom heating set to 21?', "Don't set the bedroom heating to 21", 'Set the bedroom heating to 21 tomorrow', 'Set the heating to 21 at six o\'clock',
                     'Set the heating to 21 when I get home', 'Put the heating on 22 for an hour', 'Put Netflix on at 8', 'Is Netflix on?', 'Open Netflix tomorrow',
                     'Put Netflix on in half an hour', 'At twenty past seven, turn off the TV', 'Turn it up at ten minutes to eight', 'Set the heating to 20 at half past six', 'Open Netflix on Friday', 'What is the heating set to?'):
            self.assertTrue(not_now(text), text)
        for text in ('I fancy some Netflix', 'Set the bedroom at 21 degrees', 'Make it 19 in here', 'Warm up the study to twenty one', 'Could you put Netflix on for the kids',
                     'How about some Netflix', "I'm cold", "Turn the heating up, it's not warm enough in here", "I'm freezing, put the heating up a couple of degrees, but not too much", "I don't feel warm, turn it up", 'Heat the study by two degrees', 'Do something with the telly', 'Get me BBC One up'):
            self.assertFalse(not_now(text), text)

    def test_with_the_real_rules(self):
        """Half a request can be one that the rules cannot read; the next way to split is then tried."""
        runtime, pilot = Mock(), Mock(room='study', local_music=True)
        runtime.music_playing.return_value = False
        pilot.reachable.return_value = True
        can = twofold.able(runtime, {'id': 'study'}, pilot, 'dot')
        for text, parts in {
            'turn off the lights, set a timer for ten minutes and stop the music': ['turn off the lights', 'set a timer for ten minutes', 'stop the music'],
            'turn off the lights and stop the music': ['turn off the lights', 'stop the music'],
            'what is one kilogram in pounds and then set a three minute timer': None,
            'what is fifteen percent of two hundred and forty plus six': None,
            'set a timer for one hour and thirty minutes': None,
            'set an alarm for 7 and stop the music in the bedroom': None, 'set an alarm for 8 and stop the music in ten minutes': None,
            'set an alarm for 7 AM every day and set an alarm for 8 AM every monday': ['set an alarm for 7 AM every day', 'set an alarm for 8 AM every monday'],
        }.items():
            with self.subTest(text=text):
                self.assertEqual(twofold.split(text, can), parts)
