"""Exercise the shipped Kitchen and Study profiles together without calling Home Assistant."""
import json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

import custom_components.echo_experience as ee
from custom_components.echo_experience import areas, dashboard, native, relay
from custom_components.echo_experience.core import room_config, validate_profiles, device_ids

ROOT = Path(__file__).resolve().parents[1]


def room_text(prompt, end):
    """The prompt's room setup, then this room's own text, which comes last so that rooms share the rest."""
    room = prompt.index('{% if here -%}')
    assert room > prompt.index(end)
    return prompt[prompt.index('{% set here'):prompt.index(end)] + prompt[room:prompt.index('Timers are not listed')]


class RoomTest(IsolatedAsyncioTestCase):
    def setUp(self):
        config = json.loads((ROOT / 'profiles.json').read_text())
        config.pop('lighting_overrides', None)  # Legacy rooms have no helper.
        config['devices'].append({
            **config.pop('area_routing'), 'id': 'study', 'device_id': 'dev_study', 'screenless': True,
            'satellite': 'assist_satellite.study', 'music_player': 'media_player.study_sonos_2',
            'native_players': ['media_player.study_sonos'], 'room_light': 'light.study',
        })
        validate_profiles(config)
        self.hass = NS(data={}, config_entries=NS(async_entries=lambda domain: []),
                       states=NS(get=Mock(return_value=NS(state='off', attributes={})), is_state=Mock(return_value=False)),
                       services=NS(async_call=AsyncMock()), bus=NS(async_fire=Mock()))
        self.runtime = ee.Experience(self.hass, config)
        self.kitchen = self.runtime.profile('echo_show_8')
        self.study = self.runtime.profile('study')
        self.device = self.study['device_id']
        self.satellite = NS(device_id=self.device, area_id='study')
        self.light = NS(entity_id='light.study', area_id='study')
        entities = {self.study['satellite']: self.satellite, self.light.entity_id: self.light}
        self.enterContext(patch.object(ee.er, 'async_get', return_value=NS(async_get=entities.get)))
        self.enterContext(patch.object(ee.er, 'async_get_effective_area_id', side_effect=lambda hass, entry: entry.area_id))
        self.expose = self.enterContext(patch.object(ee, 'async_should_expose', return_value=True))
        self.call = self.hass.services.async_call
        self.context = NS(context=NS(user_id=None), device_id=self.device)

    async def tools(self, device):
        instance = await ee.ExperienceAPI(self.hass, self.runtime).async_get_api_instance(NS(device_id=device))
        return {t.name: t for t in instance.tools}

    async def test_only_the_show_has_views_and_screen_tools(self):
        self.assertEqual(dashboard.build_views(self.runtime.profiles), dashboard.build_views([self.kitchen]))
        with patch.object(dashboard.ir, 'async_delete_issue'):
            self.assertEqual(await dashboard.async_manage(self.hass, [self.study], 'test'), 'disabled')
        self.assertIn('echo_show', await self.tools(self.kitchen['device_id']))
        self.assertNotIn('echo_show', await self.tools(self.device))
        self.assertEqual(await self.tools('unregistered'), {})
        with self.assertRaises(ValueError):
            await self.runtime.execute(self.study, 'show', {'view': 'home'})
        self.call.assert_not_awaited()

    async def test_music_allowlist_and_stop_are_per_room(self):
        route = ee.StopRoute(self.hass, self.runtime)
        route.owners = route.build_owners()
        self.assertEqual(route.owners[self.device], 'study')
        self.assertIsNone(self.runtime.profile_for_input(self.device, self.study['satellite']))
        self.assertEqual(self.runtime.speaker(self.kitchen, {}), 'media_player.kitchen_sonos_group_ma')
        with self.assertRaises(ValueError):
            await self.runtime.music(self.study, {'action': 'resume', 'speaker': 'Kitchen Sonos'})
        self.call.assert_not_awaited()
        await self.runtime.music(self.study, {'action': 'resume'})
        self.assertEqual(self.call.await_args.args[2]['entity_id'], 'media_player.study_sonos_2')
        self.assertNotIn(self.kitchen['id'], self.runtime.results)
        await route.answer(NS(text='Stop the music', device_id=self.device, context=None))
        self.assertEqual(self.call.await_args.args, ('media_player', 'media_stop', {'entity_id': ['media_player.study_sonos_2']}))

    async def test_study_dot_transcript_reaches_registered_stop_once(self):
        from hassil import Intents, recognize_all

        route = ee.StopRoute(self.hass, self.runtime)
        self.hass.states.get.return_value = NS(state='playing', attributes={})
        self.runtime.dismiss_for_device = AsyncMock(return_value={'status': 'not_ringing'})
        with patch.object(route, 'register') as register, patch.object(dashboard.ir, 'async_delete_issue'):
            self.assertTrue(await route.async_start())
        sentences, handler = register.call_args.args
        intents = Intents.from_dict({'language': 'en', 'intents': {'stop': {'data': [{'sentences': sentences}]}}})
        request = NS(text='Alexa, stop.', device_id=self.device, satellite_id=self.study['satellite'], context=None)
        match, = recognize_all(request.text, intents)
        self.assertEqual(await handler(request, match), 'Stopped.')
        self.call.assert_awaited_once_with('media_player', 'media_stop', {'entity_id': ['media_player.study_sonos_2']},
                                           blocking=True, context=None)
        self.call.reset_mock()
        self.runtime.dismiss_for_device.return_value = {'status': 'dismissed'}
        with patch.object(route, 'keep_playing'):
            self.assertEqual(await handler(request, match), 'Timer stopped.')
        self.call.assert_not_awaited()

    async def test_external_group_coordinator_is_not_a_study_target(self):
        self.hass.states.get.side_effect = lambda e: NS(
            state='idle' if e == self.study['music_player'] else 'playing',
            attributes={'group_members': ['media_player.kitchen_sonos', 'media_player.study_sonos']})
        self.assertEqual(self.runtime.playback_target(self.study), 'media_player.study_sonos')
        with self.assertRaisesRegex(ValueError, 'grouped'):
            await self.runtime.music(self.study, {'action': 'pause'})
        route = ee.StopRoute(self.hass, self.runtime)
        route.owners = route.build_owners()
        reply = await route.answer(NS(text='Stop the music', device_id=self.device, context=None))
        self.assertIn('grouped', reply)
        self.call.assert_not_awaited()

    async def test_lights_are_bound_to_the_asking_device(self):
        tool = (await self.tools(self.device))['echo_lights']
        for action in ['on', 'off']:
            result, error = await tool.run(NS(tool_args={'action': action}), self.context)
            self.assertFalse(error, result)
            self.assertEqual(self.call.await_args.args, ('light', 'turn_' + action, {'entity_id': 'light.study'}))
        await tool.run(NS(tool_args={'action': 'on', 'brightness_pct': 32}), self.context)
        self.assertEqual(self.call.await_args.args[2], {'entity_id': 'light.study', 'brightness_pct': 32})
        self.expose.assert_called_with(self.hass, 'conversation', 'light.study')

    async def test_wrong_room_missing_exposure_or_permission_cannot_control_lights(self):
        tool = (await self.tools(self.device))['echo_lights']
        request = NS(tool_args={'action': 'off'})
        self.assertTrue((await tool.run(NS(tool_args={'action': 'on', 'entity_id': 'light.kitchen'}), self.context))[1])
        self.assertTrue((await tool.run(request, NS(context=None, device_id='another')))[1])
        for area in [None, 'kitchen']:
            self.satellite.area_id = area
            self.assertTrue((await tool.run(request, self.context))[1])
        self.satellite.area_id = 'study'
        self.expose.return_value = False
        self.assertTrue((await tool.run(request, self.context))[1])
        self.expose.return_value = True
        self.context.context.user_id = 'denied'
        self.hass.auth = NS(async_get_user=AsyncMock(return_value=NS(permissions=NS(check_entity=Mock(return_value=False)))))
        self.assertTrue((await tool.run(request, self.context))[1])
        self.call.assert_not_awaited()

    async def test_timer_uses_the_dot_without_a_browser_or_kiosk(self):
        manager = NS(timers={})
        self.runtime.timer_manager = lambda: manager
        def start(hass, timers, device, h, m, s, name):
            self.assertEqual((device, h, m, s), (self.device, 0, 1, 0))
            timers.timers['one'] = NS(device_id=device, id='one', name=name, seconds_left=60,
                                      created_seconds=60, is_active=True)
        with patch.object(native, 'start_timer', start):
            await self.runtime.execute(self.study, 'timer', {'operation': 'start', 'seconds': 60}, origin=self.device)
        self.assertEqual(self.runtime.timers(self.kitchen), [])
        self.assertEqual(self.runtime.timers(self.study)[0]['runtime'], 'satellite')
        self.assertEqual(self.runtime.active_identity(self.study)['device_id'], self.device)
        self.call.assert_not_awaited()

    def test_reject_mixed_screenless_and_kiosk_profiles(self):
        for bad in [{'screenless': 'false'}, {'kiosk_hold': 'switch.a'}, {'input_satellites': ['assist_satellite.a']},
                    {'runtime': 'dashboard'}, {'room_light': 'switch.a'}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_profiles({'devices': [{**self.study, **bad}]})


class DiscoveryTest(IsolatedAsyncioTestCase):
    def setUp(self):
        self.devices = {}
        self.entities = {}
        self.hass = NS(data={}, services=NS(async_call=AsyncMock(), has_service=lambda *_: True),
                       bus=NS(async_fire=Mock()), states=NS(get=lambda _: NS(state='idle', attributes={}),is_state=lambda *_: False),
                       config_entries=NS(async_entries=lambda domain: []))
        self.enterContext(patch.object(areas.dr, 'async_get', return_value=NS(async_get=self.devices.get)))
        registry = NS(async_get=self.entities.get, entities=self.entities)
        self.enterContext(patch.object(areas.er, 'async_get', return_value=registry))
        self.enterContext(patch.object(areas.er, 'async_get_effective_area_id', side_effect=lambda h, e: e.area_id))
        self.enterContext(patch.object(ee, 'async_should_expose', return_value=True))
        config = validate_profiles(json.loads((ROOT / 'profiles.json').read_text()))
        config.pop('lighting_overrides', None)  # Exercise group discovery without a pinned light.
        self.runtime = ee.Experience(self.hass, config)
        self.router = areas.AreaRouter(self.runtime, config['area_routing'])
        self.ma = config['area_routing']['music_assistant_entry']
        self.kitchen = self.runtime.profiles[0]
        self.add(self.kitchen['input_satellites'][1], 'esphome', 'kitchen', 'relay')
        self.dot = self.add('assist_satellite.study', 'esphome', 'study', 'abc')
        self.sonos = self.add('media_player.amp', 'sonos', 'study', 'amp', 'RINCON_1')
        self.add('media_player.direct', 'music_assistant', None, 'direct', 'RINCON_1')
        self.add('media_player.proxy', 'music_assistant', None, 'proxy', 'media_player.amp')
        self.add('media_player.dot', 'music_assistant', None, 'sendspin', 'up123')
        self.devices['sendspin'].name = self.devices['abc'].name
        self.devices['sendspin'].model = 'Echo Dot 5 (hassmic)'

    def add(self, name, platform, area, device, uid=None):
        self.devices[device] = NS(id=device, name=device, name_by_user=None, disabled_by=None,
                                  model='echo-dot-5', manufacturer='hassmic')
        entry = NS(entity_id=name, device_id=device, domain=name.split('.')[0], platform=platform,
                   area_id=area, unique_id=uid, config_entry_id=self.ma, disabled_by=None)
        self.entities[name] = entry
        return entry

    async def test_move_refreshes_ownership_ducking_and_rejects_stale_tools(self):
        self.runtime.stop_route = ee.StopRoute(self.hass, self.runtime)
        self.runtime.ducking = Mock()
        self.router.refresh()
        self.assertEqual(len(self.runtime.profiles), 2)
        self.assertEqual(self.runtime.stop_route.owners['relay'], self.kitchen['id'])
        original = self.runtime.profile('dot_abc')
        self.assertEqual(original['music_player'], 'media_player.direct')
        self.assertEqual(original['ducking']['players'], ['media_player.amp'])
        self.runtime.music_players['dot_abc'] = 'media_player.direct'
        self.runtime.ringing[self.kitchen['id']] = {'a': {}}
        self.dot.area_id = 'office'
        self.router.refresh()
        self.assertEqual(self.runtime.profile('dot_abc')['music_player'], 'media_player.dot')
        self.assertNotIn('dot_abc', self.runtime.music_players)
        self.assertEqual(self.runtime.stop_route.owners['abc'], 'dot_abc')
        self.assertIn('a', self.runtime.ringing[self.kitchen['id']])
        self.assertEqual(self.runtime.ducking.update_profiles.call_count, 2)
        with self.assertRaises(ValueError):
            await self.runtime.music(original, {'action': 'pause'})
        self.hass.services.async_call.assert_not_awaited()
        self.dot.disabled_by = 'user'
        self.router.refresh()
        self.assertIsNone(self.runtime.profile('dot_abc'))
        self.assertNotIn('abc', self.runtime.stop_route.owners)

    async def test_unassigned_and_ambiguous_rooms_have_no_music_tool(self):
        self.add('media_player.second', 'sonos', 'study', 'second', 'RINCON_2')
        for area in ['study', None]:
            self.dot.area_id = area
            self.router.refresh()
            dot = self.runtime.profile('dot_abc')
            self.assertIsNone(dot['music_player'])
            api = await ee.ExperienceAPI(self.hass, self.runtime).async_get_api_instance(NS(device_id='abc'))
            self.assertNotIn('echo_music', [t.name for t in api.tools])
            with self.assertRaises(ValueError):
                await self.runtime.music(dot, {'action': 'resume'})

    async def test_single_group_beats_decorative_lights_and_multiple_groups_fail_closed(self):
        self.router.refresh()
        p = self.runtime.profile('dot_abc')
        self.add('light.tree', 'govee', 'study', 'tree')
        self.add('light.study', 'group', 'study', 'group')
        self.add('light.kitchen', 'group', 'kitchen', 'other')
        await self.runtime.room_lights(p, {'action': 'on'}, None, 'abc')
        self.assertEqual(self.hass.services.async_call.await_args.args[2], {'entity_id': 'light.study'})
        self.add('light.another', 'group', 'study', 'another')
        with self.assertRaises(ValueError):
            await self.runtime.room_lights(p, {'action': 'off'}, None, 'abc')
        self.hass.services.async_call.assert_awaited_once()

    def configure(self, options, assistants=()):
        raw = json.loads((ROOT / 'profiles.json').read_text())
        raw['area_routing']['assistants'] = list(assistants)
        raw['devices'][0]['native'] = {'satellite':'assist_satellite.show_native','device_id':'native','node':'show'}
        config = room_config(raw, options)
        self.runtime = ee.Experience(self.hass, config)
        self.hass.data[ee.DOMAIN] = self.runtime
        self.router = areas.AreaRouter(self.runtime, config['area_routing'])
        self.runtime.stop_route = ee.StopRoute(self.hass, self.runtime)
        self.router.refresh()
        self.runtime.timer_manager = lambda: self.manager
        self.manager = NS(timers={},cancel_timer=Mock())

    def request(self, device, satellite):
        return NS(device_id=device,satellite_id=satellite,language='en',text='Alexa, weather',
                  conversation_id='c1',context=NS(user_id=None))

    async def test_shared_display_tracks_actual_listener_and_room_music(self):
        other = self.add('assist_satellite.second','esphome','study','second')
        self.devices['second'].model = 'other'
        self.configure({'tablet_areas':['study']}, [other.entity_id])
        study = self.runtime.profile('area_study')
        self.assertEqual(set(device_ids(study)), {'abc','second'})
        self.assertEqual(study['music_player'],'media_player.direct')
        self.assertEqual([v['path'] for v in dashboard.build_views(self.runtime.profiles)],
                         ['echo_show_8','echo_show_8-screensaver','area_study','area_study-screensaver'])
        self.runtime.turns=Mock()
        def start(hass, timers, device, h, m, s, name):
            timers.timers[device]=NS(device_id=device,id=device,name=name,seconds_left=60,created_seconds=60,is_active=True)
        with patch.object(native,'start_timer',start):
            for origin in ('abc','second'):
                api = await ee.ExperienceAPI(self.hass,self.runtime).async_get_api_instance(NS(device_id=origin))
                self.assertIn('echo_show',[t.name for t in api.tools])
                self.assertEqual(self.runtime.turns.track.call_args.args[1]['device_id'],origin)
                await self.runtime.execute(study,'timer',{'operation':'start','seconds':60},origin=origin)
                self.assertIn(origin,self.manager.timers)
                event=self.hass.bus.async_fire.call_args.args[1]
                self.assertEqual((event['device'],len(event['timers'])),('area_study',len(self.manager.timers)))
        self.assertEqual(self.runtime.timers(self.runtime.profile('echo_show_8')),[])
        self.assertEqual(self.runtime.stop_route.owners['second'],'area_study')
        self.runtime.show_reply(study,'Time left?', 'One minute.', ['echo_timer'])
        self.assertEqual(self.runtime.snapshot(study)['result']['payload']['speech'],'One minute.')
        self.assertNotIn('echo_show_8',self.runtime.results)
        self.hass.services.async_call.assert_not_awaited()
        await self.runtime.execute(study,'music',{'action':'resume'},origin='second')
        self.assertEqual(self.hass.services.async_call.await_args.args[2]['entity_id'],'media_player.direct')

    async def test_touch_timer_requires_a_current_local_listener_and_permission(self):
        self.add('assist_satellite.second','esphome','study','second')
        self.configure({'tablet_areas':['study']})
        room=self.runtime.profile('area_study')
        args={'operation':'start','seconds':60}
        for invalid in ({},{'listener':'native'},{'listener':'relay'}):
            with self.assertRaises(ValueError):
                await self.runtime.execute(room,'timer',{**args,**invalid})
        with patch.object(native,'start_timer') as start:
            start.side_effect=lambda *a:self.manager.timers.update(t=NS(device_id=a[2],id='t',name='Timer',seconds_left=60,created_seconds=60,is_active=True))
            await self.runtime.execute(room,'timer',{**args,'listener':'second'})
            self.assertEqual(start.call_args.args[2],'second')
        connection=NS(user=NS(permissions=NS(check_entity=lambda s,p:s!=self.dot.entity_id)))
        with self.assertRaisesRegex(ValueError,'denied'):
            ee.access(self.hass,connection,room['id'],ee.POLICY_CONTROL)

    async def test_relay_switches_output_for_multiple_inputs_without_duplicate_speech(self):
        self.dot.area_id='kitchen'
        for output in ('screen','listener'):
            self.configure({'voice_output_echo_show_8':output})
            room=self.runtime.profile('echo_show_8')
            self.runtime.overrides={'echo_show_8':'native'}
            agent=relay.Relay(self.hass,self.runtime)
            with patch('homeassistant.components.conversation.async_converse',AsyncMock(return_value='response')) as converse:
                for request in (self.request('abc',self.dot.entity_id),self.request('relay',self.kitchen['input_satellites'][1])):
                    self.hass.services.async_call.reset_mock()
                    response=await agent.process(request)
                    if output=='screen':
                        converse.assert_not_awaited()
                        self.assertEqual(response.response.speech['plain']['speech'],'')
                        self.hass.services.async_call.assert_awaited_once()
                        self.assertEqual(self.hass.services.async_call.await_args.args[1],'show_vs_show')
                        self.assertEqual(self.runtime.timer_identity(room,'native')['device_id'],'native')
                    else:
                        self.hass.services.async_call.assert_not_awaited()
                        self.assertEqual(response,'response')
                        self.assertEqual(converse.await_args.kwargs['agent_id'],'conversation.echo_home')
                        self.assertEqual(converse.await_args.kwargs['device_id'],request.device_id)
                        self.assertEqual(self.runtime.timer_identity(room,request.device_id)['device_id'],request.device_id)
                    self.assertEqual(room['music_player'],'media_player.kitchen_sonos_group_ma')

    async def test_assistant_moves_between_displays_and_then_leaves(self):
        self.configure({'tablet_areas':['study','office']})
        old=self.runtime.profile('area_study')
        self.runtime.wake_cue=relay.WakeCue(self.hass,self.runtime)
        self.runtime.wake_handoff=ee.WakeHandoff(self.hass,self.runtime)
        event=NS(event_type=areas.dr.EVENT_DEVICE_REGISTRY_UPDATED)
        with patch.object(relay,'async_track_state_change_event',return_value=Mock()) as subscribe:
            for area in ['office','kitchen',None]:
                self.dot.area_id=area
                self.router.refresh(event)
                self.assertEqual(self.dot.entity_id in self.runtime.wake_cue.inputs,area=='kitchen')
                self.assertEqual(self.runtime.stop_route.owners['abc'],{'office':'area_office','kitchen':'echo_show_8',None:'dot_abc'}[area])
                with self.assertRaises(ValueError):
                    await self.runtime.execute(old,'show',{'view':'home'},origin='abc')
            self.assertTrue(subscribe.called)
        self.assertEqual(len(dashboard.build_views(self.runtime.profiles)),6)
        self.assertIsNone(self.runtime.active_identity(self.runtime.profile('area_study')))
        self.hass.services.async_call.assert_not_awaited()

    async def test_invalid_or_conflicting_displays_cannot_load(self):
        for overrides in ({'tablet_areas':['kitchen']},{'tablet_areas':['study','study']},{'tablet_areas':['bad path']}):
            with self.assertRaises(ValueError):
                self.configure(overrides)
        for output in ['screen','random']:
            with self.assertRaises(ValueError):
                room_config({'devices':[{'id':'study','area_id':'study','display_only':True,
                                         'voice_output':output,'weather':'weather.home'}]}, {})

    def test_echo_home_prompt_follows_enabled_areas_and_display_mapping(self):
        from jinja2 import Environment
        config = json.loads((ROOT / 'profiles.json').read_text())
        prompt = json.loads((ROOT / 'agent.json').read_text())['prompt']
        template = Environment().from_string(room_text(prompt, 'Answer in everyday English'))
        rooms = {f'dot_{area}': area for area in config['assist_areas']}
        displays = {'show': 'kitchen', 'native': 'kitchen'}
        for origin in [*rooms, *displays, 'spare', None]:
            with self.subTest(origin=origin):
                result = template.render(current_device_id=origin, area_id=rooms.get, area_name=rooms.get,
                                         state_attr=lambda e, k: displays, exposed_entities=[],
                                         integration_entities=lambda domain: [])
                enabled = (rooms.get(origin) or displays.get(origin)) in config['assist_areas']
                self.assertEqual('For any TV or light power' in result, enabled)
                self.assertEqual('For the latest, newest' in result, enabled)
                self.assertEqual('For TV power' in result, not enabled)

    def test_automation_rooms_have_no_direct_light_examples(self):
        from jinja2 import Environment
        config = json.loads((ROOT / 'profiles.json').read_text())
        prompt = json.loads((ROOT / 'agent.json').read_text())['prompt']
        template = Environment().from_string(room_text(prompt, 'Answer questions about'))
        for area in config['assist_areas']:
            group = 'light.' + area
            delegated = 'automation' in config['lighting_overrides'].get(area, {})
            for display in (True, False):
                with self.subTest(area=area, display=display):
                    result = template.render(
                        current_device_id='speaker', area_id=lambda k: None if display else area,
                        area_name=lambda k: None if display and k == 'speaker' else area,
                        state_attr=lambda e, k: {'speaker': area}, states=lambda k: 'off',
                        exposed_entities=[NS(entity_id=group)], integration_entities=lambda domain: [group])
                    self.assertIn('The lights here are ' + group, result)
                    self.assertEqual('Lights on:' in result, not delegated)
                    self.assertEqual('Lights off:' in result, not delegated)
                    self.assertEqual('For brightness with execute_services' in result, not delegated)
                    self.assertEqual('Never fall back to a direct service' in result, delegated)

    async def test_two_kiosks_use_their_own_relay_light_timer_and_prompt_area(self):
        from jinja2 import Environment
        from custom_components.echo_experience.conversation import EchoRelayAgent
        raw=json.loads((ROOT/'profiles.json').read_text())
        raw.pop('lighting_overrides', None)
        raw['devices'].append({
            'id':'study_show','area_id':'study','voice_output':'screen',
            'satellite':'assist_satellite.study_browser','device_id':'browser',
            'native':{'satellite':'assist_satellite.study_native','device_id':'native','node':'study'},
        })
        self.add('assist_satellite.study_native','esphome',None,'native')
        self.add('light.study','group','study','lights')
        self.add('light.kitchen','group','kitchen','lights_k')
        runtime=ee.Experience(self.hass,room_config(raw,{}))
        areas.AreaRouter(runtime,raw['area_routing']).refresh()
        study=runtime.profile('study_show')
        self.assertEqual(study['input_satellites'],[self.dot.entity_id])
        self.assertEqual(study['music_player'],'media_player.direct')
        agent=EchoRelayAgent(runtime,NS(entry_id='test'))
        await agent.async_process(self.request('abc',self.dot.entity_id))
        self.assertEqual(self.hass.services.async_call.await_args.args[1],'study_vs_show')
        self.assertEqual(runtime.timer_identity(study,'native')['device_id'],'native')
        await runtime.room_lights(study,{'action':'off'},None,'native')
        self.assertEqual(self.hass.services.async_call.await_args.args[2]['entity_id'],'light.study')
        prompt=json.loads((ROOT/'agent.json').read_text())['prompt']
        snippet=prompt[prompt.index('{% set here'):prompt.index('{% set targets')]
        template=Environment().from_string(snippet+'{{ here }}')
        for origin,expected in [('native','Study'),('browser','Study'),(self.kitchen['device_id'],'Kitchen'),('abc','Study'),('unknown','None')]:
            rendered=template.render(current_device_id=origin,area_name={'abc':'Study','study':'Study','kitchen':'Kitchen'}.get,
                                     state_attr=lambda e,k:agent.extra_state_attributes[k])
            self.assertEqual(rendered.strip(),expected)
