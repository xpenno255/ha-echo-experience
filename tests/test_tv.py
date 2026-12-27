"""Apps, inputs, pause and sound of a TV, from the words that were said to the calls that are sent."""
import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import custom_components.echo_experience as ee
from custom_components.echo_experience import power
from custom_components.echo_experience.kitchen_nlu import recognize
from custom_components.echo_experience.tv import Ask, listed, pick, request
from homeassistant.components.conversation.chat_log import current_chat_log
from homeassistant.components.media_player import MediaPlayerEntityFeature as F
from test_power import LIVING, STUDY, PowerTest

LG = ['Apple TV', 'BBC iPlayer', 'Channel 4', 'Disney+', 'HDMI 4', 'ITVX', 'LG Channels', 'Live TV', 'Netflix',
      'Nintendo Switch Game Console', 'Plex', 'Prime Video', 'SHIELD Game Console', 'Web Browser', 'YouTube']
SAMSUNG = ['TV', 'HDMI', 'BBC iPlayer', 'ITVX - fresh, free streaming.', 'Plex', 'YouTube']
SHIELD = 'media_player.shield_remote'


class TvTest(PowerTest):
    def setUp(self):
        super().setUp()
        features = int(F.SELECT_SOURCE | F.PAUSE | F.PLAY | F.VOLUME_STEP | F.VOLUME_MUTE | F.TURN_ON | F.TURN_OFF)
        for entity in (STUDY, LIVING):
            self.states[entity].attributes['supported_features'] = features
        self.states[SHIELD] = NS(state='off', attributes={'supported_features': int(F.PAUSE | F.PLAY | F.TURN_ON)})
        self.entities[SHIELD] = NS(entity_id=SHIELD, area_id='living_room', platform='androidtv_remote', disabled_by=None, aliases=[])
        for entity, entry in self.entities.items():
            entry.entity_id = entity
            entry.platform = getattr(entry, 'platform', '')
        self.time = 0
        async def nap(seconds):
            self.time += seconds
            await asyncio.sleep(0)
        self.runtime.tv.sleep, self.runtime.tv.clock = nap, lambda: self.time
        self.sent = []
        self.call.side_effect = self.act

    def turn_on(self, entity, sources, source=None):
        self.states[entity].state = 'on'
        self.states[entity].attributes.update(source_list=sources, **({'source': source} if source else {}))

    async def act(self, domain, service, data, **_):
        entity = data['entity_id']
        self.sent.append((service, entity, *[v for k, v in data.items() if k != 'entity_id']))
        if service == 'turn_on':
            self.turn_on(entity, LG if entity == LIVING else SAMSUNG, 'YouTube' if entity == LIVING else None)
        if service == 'select_source' and entity == LIVING:
            self.states[entity].attributes['source'] = data['source']

    async def say(self, text, device='living_room', tool='echo_power', **args):
        self.sent.clear()
        ctx = NS(device_id=device, context=self.context)
        with current_chat_log.set(NS(content=[NS(role='user', content=text)])):
            api = await ee.ExperienceAPI(self.hass, self.runtime).async_get_api_instance(ctx)
            result, failed = await next(t for t in api.tools if t.name == tool).run(NS(tool_args=args), ctx)
        for _ in range(400):
            await asyncio.sleep(0)
        return result.get('say') or result.get('error') if failed else list(self.sent)

    def test_words(self):
        for text, ask in {
            'Put YouTube on.': Ask('open', None, 'YouTube'), 'Alexa, open Netflix on the TV': Ask('open', 'tv', 'Netflix'),
            'Put BBC iPlayer on the living room TV please': Ask('open', 'living room tv', 'BBC iPlayer'),
            'Put iPlayer on in the living room': Ask('open', 'living room tv', 'BBC iPlayer'), 'Put Netflix on in here': Ask('open', None, 'Netflix'),
            'Switch the TV to HDMI 1': Ask('open', 'tv', 'HDMI 1'), 'Change the study TV to HDMI two.': Ask('open', 'study tv', 'HDMI 2'),
            'Switch the TV to the Switch': Ask('open', 'tv', 'the Nintendo Switch'), 'Switch to the SHIELD': Ask('open', None, 'the SHIELD'),
            'Could you put Disney+ on the TV?': Ask('open', 'tv', 'Disney Plus'), 'Watch Channel 4': Ask('open', None, 'Channel 4'),
            'Put the telly on YouTube': Ask('open', 'tv', 'YouTube'), 'Play YouTube on the TV in the study': Ask('open', 'tv in the study', 'YouTube'),
            'Pause the TV': Ask('pause', 'tv'), 'Pause the film': Ask('pause'), 'Resume Netflix': Ask('play'), 'Pause Apple TV': Ask('pause'),
            'Unpause the study television': Ask('play', 'study tv'), 'Stop the film': Ask('pause'), 'Play the TV': Ask('play', 'tv'),
            'Turn the TV up': Ask('up', 'tv'), 'Turn down the TV a bit': Ask('down', 'tv'), 'Turn the TV volume down': Ask('down', 'tv'),
            'Mute the TV': Ask('mute', 'tv'), 'Unmute the study TV': Ask('unmute', 'study tv'), 'TV louder': Ask('up', 'tv'),
        }.items():
            with self.subTest(text=text):
                self.assertEqual(request(text), ask)
                self.assertEqual(recognize(text, 'living room'), ('tv.control', ask))

    def test_words_that_are_something_else(self):
        for text in ('Turn on the TV', 'Turn the TV off', 'Turn on the TV in the study', 'Turn on the switch in the hall', 'Turn on the switch',
                     'Play Radio 4', 'Play Spotify', 'Play some music', 'Pause', 'Pause the music', 'Turn it up', 'Play Prime by X',
                     "Don't put YouTube on", 'Is YouTube on?', 'Play Television by Dave', 'Play Queen on YouTube', 'Play the album Netflix',
                     'What is on Channel 4 tonight?', 'Put YouTube on and turn off the lights', 'Turn the lights down', 'Stop', ''):
            with self.subTest(text=text):
                self.assertIsNone(request(text))

    def test_the_tvs_own_names(self):
        for thing, source in {'the SHIELD': 'SHIELD Game Console', 'the Nintendo Switch': 'Nintendo Switch Game Console', 'Disney Plus': 'Disney+',
                              'HDMI 4': 'HDMI 4', 'HDMI': 'HDMI 4', 'HDMI 1': None, 'live TV': 'Live TV', 'the web browser': 'Web Browser'}.items():
            self.assertEqual(pick(LG, thing), source, thing)
        self.assertEqual(pick(SAMSUNG, 'ITVX'), 'ITVX - fresh, free streaming.')
        self.assertEqual(pick(SAMSUNG, 'HDMI'), 'HDMI')
        self.assertEqual(listed('Gallery'), 'Gallery')

    async def test_an_app_on_a_tv_that_is_on(self):
        self.turn_on(LIVING, LG, 'YouTube')
        self.assertEqual(await self.say('Put iPlayer on'), [('select_source', LIVING, 'BBC iPlayer')])
        self.assertEqual(await self.say('Put iPlayer on'), [], 'it is there already')
        self.assertEqual(await self.say('Put Channel 5 on'), 'There is no Channel 5 on the Living Room TV.'.replace('Living Room', 'living room'))
        self.assertEqual(self.sent, [])

    async def test_a_tv_that_is_off_is_turned_on_first(self):
        self.assertEqual(await self.say('Put Netflix on the TV'), [('turn_on', LIVING), ('select_source', LIVING, 'Netflix')])
        self.assertEqual(await self.say('Put YouTube on the study TV'), [('turn_on', STUDY), ('select_source', STUDY, 'YouTube')])
        self.states[STUDY].state = 'off'
        self.states[STUDY].attributes.pop('source_list')
        self.assertEqual(await self.say('Put Netflix on the study TV'), 'There is no Netflix on the study TV.')
        self.assertEqual(self.sent, [], 'what it offers is remembered, so it stays off')

    async def test_the_shield_is_woken_with_its_input_and_paused_itself(self):
        self.turn_on(LIVING, LG, 'YouTube')
        self.assertEqual(await self.say('Switch the TV to the SHIELD'), [('turn_on', SHIELD), ('select_source', LIVING, 'SHIELD Game Console')])
        self.assertEqual(await self.say('Pause the TV'), [('media_pause', SHIELD)])
        self.states[LIVING].attributes['source'] = 'Netflix'
        self.assertEqual(await self.say('Pause the film'), [('media_pause', LIVING)])
        self.assertEqual(await self.say('Resume the film'), [('media_play', LIVING)])

    async def test_a_tv_that_goes_its_own_way_is_told_twice(self):
        self.turn_on(LIVING, LG, 'YouTube')
        tries = []
        async def stubborn(domain, service, data, **_):
            tries.append((service, data.get('source') or data.get('message')))
            if len(tries) == 2:
                self.states[LIVING].attributes['source'] = 'Netflix'
        self.call.side_effect = stubborn
        await self.say('Put Netflix on')
        self.assertEqual(tries, [('select_source', 'Netflix')] * 2)
        tries.clear()
        self.call.side_effect = AsyncMock(side_effect=lambda *a, **k: tries.append((a[1], a[2].get('source'))))
        self.assertEqual(await self.say('Put Plex on'), 'The TV shows something else')
        self.assertEqual(tries, [('select_source', 'Plex')] * 2)

    def slow_start(self, ready=2, misses=0, returns=False):
        """The LG as it starts: it answers after a while, on its home screen, and only when it is looked for."""
        lg, self.looked, self.told = self.states[LIVING], 0, []
        async def refresh():
            self.looked += 1
            if self.time >= ready and lg.state == 'off':
                lg.state = 'on'
                lg.attributes.update(source_list=LG, app_id='com.webos.app.home')
        self.hass.config_entries.async_get_entry = lambda entry: NS(runtime_data=NS(async_refresh=refresh)) if entry == 'living_room' else None
        async def act(domain, service, data, **_):
            if service == 'select_source':
                self.told.append(round(self.time, 1))
                if len(self.told) > misses:
                    lg.attributes['source'] = data['source']
                    if returns and len(self.told) == 1:
                        asyncio.ensure_future(go_home())
        async def go_home():
            since = self.time
            while self.time < since + 1:
                await asyncio.sleep(0)
            lg.attributes['source'] = None
        self.call.side_effect = act

    async def open_lg(self):
        await self.runtime.tv.open(LIVING, 'Netflix', self.context)
        return self.told

    async def test_a_tv_just_switched_on_is_looked_for_at_once(self):
        self.slow_start()
        told = await self.open_lg()
        self.assertEqual(len(told), 1)
        self.assertLess(told[0], 3)
        looked = self.looked
        await asyncio.sleep(0)
        self.assertEqual(self.looked, looked, 'no more looking once it is on')

    async def test_a_starting_tv_that_misses_the_request_is_told_again(self):
        self.slow_start(misses=1)
        self.assertEqual(len(await self.open_lg()), 2)
        self.states[LIVING].state, self.time = 'off', 0
        self.states[LIVING].attributes['source'] = None
        self.slow_start(misses=9)
        with self.assertRaisesRegex(ValueError, 'something else'):
            await self.open_lg()

    async def test_a_starting_tv_that_goes_back_home_is_told_again(self):
        self.slow_start(returns=True)
        self.assertEqual(len(await self.open_lg()), 2)
        self.assertEqual(self.states[LIVING].attributes['source'], 'Netflix')

    async def test_turning_a_tv_on_looks_for_it_and_gives_up_in_the_end(self):
        self.slow_start(ready=5)
        await self.runtime.tv.turn_on(LIVING, self.context)
        await self.runtime.tv.looks[LIVING]
        self.assertEqual(self.states[LIVING].state, 'on')
        self.states[LIVING].state, self.time = 'off', 0
        self.slow_start(ready=999)
        await self.runtime.tv.turn_on(LIVING, self.context)
        await self.runtime.tv.looks[LIVING]
        self.assertLess(self.time, 35)
        self.call.side_effect = ValueError('no such service')
        with self.assertRaises(ValueError):
            await self.runtime.tv.turn_on(LIVING, self.context)
        await asyncio.sleep(0)
        self.assertTrue(self.runtime.tv.looks[LIVING].cancelled())

    async def test_which_tv(self):
        self.assertEqual(await self.say('Put YouTube on', 'studio'), 'Say which TV, like put YouTube on the living room TV.')
        self.assertEqual(await self.say('Put YouTube on the kitchen TV', 'studio'), "I don't know that TV.")
        self.assertEqual(await self.say('Pause the TV'), 'The living room TV is off.')

    async def test_sound(self):
        self.turn_on(STUDY, SAMSUNG)
        self.assertEqual(await self.say('Turn the TV up', 'study'), [('volume_up', STUDY)] * 3)
        self.assertEqual(await self.say('Mute the TV', 'study'), [('volume_mute', STUDY, True)])
        self.states[STUDY].attributes.update(volume_level=0.2, supported_features=self.states[STUDY].attributes['supported_features'] | int(F.VOLUME_SET))
        self.assertEqual(await self.say('Turn the TV down', 'study'), [('volume_set', STUDY, 0.15)])
        self.turn_on(LIVING, LG, 'YouTube')
        self.states[LIVING].attributes['sound_output'] = 'external_optical'
        room = self.runtime.profile('living_room')
        room['music_player'] = 'media_player.playbar'
        self.runtime.step_volume = AsyncMock()
        self.runtime.volume_players = Mock(return_value=['media_player.playbar'])
        self.assertEqual(await self.say('Turn the TV up'), [])
        self.runtime.step_volume.assert_awaited_once_with(room, 1, None, self.context)
        self.assertEqual(await self.say('Mute the TV'), [('volume_mute', 'media_player.playbar', True)])

    async def test_a_question_or_later_is_not_done_now(self):
        self.turn_on(LIVING, LG, 'YouTube')
        for said in ('Is Netflix on?', "Don't open Netflix", 'Open Netflix tomorrow', 'Put Netflix on at 8'):
            self.assertIn('Nothing was done', await self.say(said, tool='echo_tv', action='open', app='Netflix'), said)

    async def test_other_wordings_through_the_model(self):
        self.turn_on(LIVING, LG, 'YouTube')
        self.assertEqual(await self.say('I fancy watching something on Netflix', tool='echo_tv', action='open', app='Netflix'), [('select_source', LIVING, 'Netflix')])
        self.assertEqual(await self.say('Get me the gallery up', 'study', tool='echo_tv', action='open', app='LG channels', tv='living room'),
                         [('select_source', LIVING, 'LG Channels')])
        self.assertIn('Say what to put on', await self.say('Do something with the telly', tool='echo_tv', action='open'))

    async def test_offline_and_unexposed(self):
        self.states[LIVING].state = 'unavailable'
        self.assertEqual(await self.say('Put YouTube on'), 'The LG webOS Smart TV is offline.')
        self.states[LIVING].state = 'on'
        self.exposed.return_value = False
        self.assertIn('not exposed', await self.say('Put YouTube on'))


for name in [n for n in dir(PowerTest) if n.startswith('test_') and n not in TvTest.__dict__]:
    setattr(TvTest, name, None)
del PowerTest
