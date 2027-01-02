"""Device-scoped dashboard data, actions and Assist tools."""
import asyncio
import json
import math
import re
import logging
import secrets
import time
from datetime import timedelta
from pathlib import Path
from dataclasses import replace

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.components.intent.const import TIMER_DATA
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import callback, SupportsResponse
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import llm, entity_registry as er, issue_registry as ir
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.auth.permissions.const import POLICY_READ, POLICY_CONTROL
from homeassistant.util import dt as dt_util
from .music import resolve_music, resolve_other_kind, resolve_otherwise, artist_unsaid, library_station, playlist_args, artist_args, resolve_playlist, refusal
from .music_fallback import resolve_with_fallback
from .music_backend import MusicBackend
from .albums import album_args, resolve_latest
from .ducking import DuckingManager
from .recipes import Cookbook, NotDone as RecipeNotDone, OPERATIONS as RECIPE_OPERATIONS
from .core import validate_profiles, route_profile, convert, VIEWS, normalize_timer_name, match_timers, timer_words, spoken_seconds, apply_profile_options, identity, identities, match_identity, satellites, device_ids, runtime_overrides, input_satellites, volume_level, forecast_brief, not_now, DEFAULT_VOLUME_MAX, VOICE_AGENTS, part_number
from . import frontend, dashboard, native
from .stop_route import StopRoute, PLAYING
from .screen_hold import ScreenHold
from .timer_journal import TimerJournal
from . import alarms
from .timer_bridge import Timers, settle
from .relay import WakeCue
from .handoff import WakeHandoff
from .areas import AreaRouter
from .core import room_config, lighting_rules
from .voice.setup import room_services
from .voice import model
from .offline import Offline, unusable
from . import assist, brief, early, heating, lighting, music_meant, power, top_songs, tv
from .light_holds import LightHolds
from .kitchen_nlu import RoomPilot, setup_rooms
from .kitchen_telemetry import music_timing

DOMAIN='echo_experience'
EVENT='echo_experience_update'
# A finished alarm keeps sounding until dismissed; forget it after this long if the display never reports.
RINGING_TTL=3600
_LOGGER=logging.getLogger(__name__)

# A reply about the recipe reaches the display as an answer within this time of the recipe being shown.
RECIPE_SPOKEN=15

async def async_setup(hass, config):
    for command in (ws_state, ws_subscribe, ws_action, ws_resolve, ws_kitchen_nlu):websocket_api.async_register_command(hass,command)
    return True

def integration_version(hass):
    return json.loads((Path(__file__).parent/'manifest.json').read_text())['version']

async def async_setup_entry(hass, entry):
    def read():
        return room_config(json.loads(Path(hass.config.path('echo_experience.json')).read_text()),entry.options)
    config=await hass.async_add_executor_job(read)
    apply_profile_options(config['devices'],entry.options)
    runtime=Experience(hass,config)
    runtime.overrides=runtime_overrides(entry.options)
    # Native Kiosk Satellite identities come from the profile or the Kiosk ESPHome device; never fatal.
    native.derive_identities(hass,runtime.profiles)
    if config.get('area_routing'):
        runtime.router=AreaRouter(runtime,config['area_routing'],entry)
        runtime.router.start(entry)
    if config.get('lighting_holds'):
        runtime.holds=LightHolds(runtime,config['lighting_holds'])
        await runtime.holds.start(entry)
        runtime.pilot.register(entry)
        await setup_rooms(runtime,entry)
    hass.data[DOMAIN]=runtime
    version=await hass.async_add_executor_job(integration_version,hass)
    # The card, its resource, the dashboard and the stop route ship with the integration. A failure in one is a
    # visible repair issue and never stops the others; the issue clears when that feature next sets up cleanly.
    async def feature(name,coro):
        try:
            await coro
            ir.async_delete_issue(hass,DOMAIN,'setup_failed_'+name)
        except Exception as err:
            _LOGGER.exception('Echo Experience %s setup failed',name)
            ir.async_create_issue(hass,DOMAIN,'setup_failed_'+name,is_fixable=False,severity=ir.IssueSeverity.ERROR,translation_key='setup_failed_'+name,translation_placeholders={'error':str(err) or type(err).__name__})
    async def card():
        await frontend.async_register_static_path(hass)
        await frontend.async_ensure_resource(hass,version)
    await feature('frontend',card())
    await feature('dashboard',dashboard.async_manage(hass,runtime.profiles,version,entry.options.get('manage_dashboard',True)))
    runtime.stop_route=StopRoute(hass,runtime)
    await feature('stop_route',runtime.stop_route.async_start())
    entry.async_on_unload(runtime.stop_route.stop)
    runtime.screen_hold=ScreenHold(hass,runtime)
    await feature('screen_hold',runtime.screen_hold.async_start())
    entry.async_on_unload(runtime.screen_hold.stop)
    runtime.timer_journal=TimerJournal(hass,runtime)
    await feature('timer_journal',runtime.timer_journal.async_start())
    entry.async_on_unload(runtime.timer_journal.stop)
    runtime.alarms=alarms.Alarms(hass,runtime)
    await feature('alarms',runtime.alarms.async_start())
    entry.async_on_unload(runtime.alarms.stop)
    runtime.saved_options=dict(entry.options)
    entry.async_on_unload(entry.add_update_listener(async_options_updated))
    room_services(hass,entry,runtime)
    brief.install()
    async def reload(call):await hass.config_entries.async_reload(entry.entry_id)
    async_register_admin_service(hass,DOMAIN,'reload',reload)
    entry.async_on_unload(lambda:hass.services.async_remove(DOMAIN,'reload'))
    entry.async_on_unload(llm.async_register_api(hass,ExperienceAPI(hass,runtime)))
    entry.async_on_unload(hass.bus.async_listen('voice_satellite_chat',runtime.chat))
    entry.async_on_unload(hass.bus.async_listen('voice_satellite_timer',runtime.timer_event))
    entry.async_on_unload(hass.bus.async_listen(native.TIMER_EVENT,runtime.native_timer_event))
    runtime.turns=native.TurnWatcher(hass,runtime.show_reply)
    entry.async_on_unload(runtime.turns.close)
    async def dismiss_timer(call):
        return await dismiss_timer_service(hass,runtime,call)
    hass.services.async_register(DOMAIN,'dismiss_timer',dismiss_timer,schema=vol.Schema({vol.Required('device_id'):str,vol.Optional('name'):str}),supports_response=SupportsResponse.OPTIONAL)
    entry.async_on_unload(lambda:hass.services.async_remove(DOMAIN,'dismiss_timer'))
    runtime.wake_cue=WakeCue(hass,runtime)
    runtime.wake_cue.start()
    entry.async_on_unload(runtime.wake_cue.stop)
    runtime.wake_handoff=WakeHandoff(hass,runtime)
    runtime.wake_handoff.start()
    entry.async_on_unload(runtime.wake_handoff.stop)
    await hass.config_entries.async_forward_entry_setups(entry,['conversation'])
    runtime.ducking=DuckingManager(hass,runtime.profiles,voice_sensor=lambda p:native.voice_state_entity(hass,identity(p,'native')))
    await runtime.ducking.async_start()
    return True

async def dismiss_timer_service(hass,runtime,call):
    """A user context must be allowed to control the target Echo's satellite; automation/system contexts carry no user."""
    p=runtime.profile_for_device(call.data['device_id'])
    if not p:return {'status':'unknown_device'}
    if call.context.user_id:
        user=await hass.auth.async_get_user(call.context.user_id)
        satellite=(match_identity(p,device_id=call.data['device_id']) or {'satellite':p['satellite']})['satellite']
        if user is None or not user.permissions.check_entity(satellite,POLICY_CONTROL):
            raise Unauthorized(context=call.context,entity_id=satellite,permission=POLICY_CONTROL)
    return await runtime.dismiss_for_device(call.data['device_id'],call.data.get('name'))

async def async_options_updated(hass, entry):
    runtime=hass.data.get(DOMAIN)
    # A room's settings are taken over as they are saved: a reload would forget ringing alarms and lowered music.
    if runtime and runtime.router and runtime.saved_options==dict(entry.options):
        runtime.router.refresh()
        return
    await hass.config_entries.async_reload(entry.entry_id)

async def async_unload_entry(hass, entry):
    await hass.config_entries.async_unload_platforms(entry,['conversation'])
    runtime=hass.data.pop(DOMAIN,None)
    if runtime and getattr(runtime,'ducking',None):await runtime.ducking.async_close()
    return True

class Experience:
    def __init__(self,hass,config):
        self.hass=hass
        self.profiles=config['devices']
        self.results={}
        self.forecasts={}
        self.locks={}
        self.holds=None
        self.lighting_rules=lighting_rules(config)
        self.assist_areas=set(config.get('assist_areas', []))
        self.pilots={area:RoomPilot(self,area) for area in self.assist_areas | {'kitchen'}}
        self.pilot=self.pilots['kitchen']
        self.televisions=config.get('televisions',{})
        self.tv=tv.Television(hass,self)
        self.christmas_light=config.get('christmas_light')
        self.music_players={}
        self.music_catalog_cache={}
        self.ringing={}
        self.dismissals={}
        self.dismiss_timeout=4
        self.screen_hold=None
        self.timer_journal=None
        self.alarms=None
        self.stop_route=None
        self.wake_cue=None
        self.wake_handoff=None
        # Profile id -> when a wake word on an input satellite ended the answer this Echo was speaking.
        self.hushed={}
        self.overrides={}
        self.ducking=None
        self.turns=None
        self.native_waiters=[]
        # Rooms set up by hand, {area: settings}, and what finds the devices of all of them.
        self.rooms={}
        self.router=None
        self.cookbook=Cookbook(hass,self)

    def profile(self,slug):
        return next((p for p in self.profiles if p['id']==slug),None)

    def pilot_for(self,p):
        pilot=self.pilots.get(p.get('area_id')) if p else None
        return pilot if pilot and pilot.owns(p) else None

    def device_of(self,entity_id):
        """Entity registry lookup, kept separate so tests can stand in for it."""
        entry=er.async_get(self.hass).async_get(entity_id)
        return entry.device_id if entry else None

    def profile_for_device(self,device_id):
        """The Echo profile that owns a voice device: its own satellite or one of its ducking companions. No fallback."""
        p=route_profile(self.profiles,device_id=device_id)
        if p or not device_id:return p
        matches=[p for p in self.profiles if any(self.device_of(s)==device_id for s in [*p.get('ducking',{}).get('additional_satellites',[]),*input_satellites(p)])]
        return matches[0] if len(matches)==1 else None

    def profile_for_input(self,device_id,satellite_id=None):
        """The Echo a relay input satellite feeds, by its explicit input_satellites entry only (not the ducking list)."""
        if not device_id and not satellite_id:return None
        matches=[p for p in self.profiles if any((not satellite_id or s==satellite_id) and
                 (not device_id or self.device_of(s)==device_id) for s in input_satellites(p))]
        return matches[0] if len(matches)==1 else None

    def forget(self,p,timer_ids):
        """Drop only the named ringing entries; anything that finished later keeps ringing."""
        entries=self.ringing.get(p['id'],{})
        popped=[entries.pop(i,None) for i in timer_ids]
        if not entries:self.ringing.pop(p['id'],None)
        if self.screen_hold:self.screen_hold.schedule(p)
        return any(t is not None for t in popped)

    def timer_manager(self):
        """Home Assistant's voice timers, from the intent component's timer manager and from the timer list entities
        of this integration's devices (2026.12 on), or None before either exists."""
        manager=self.hass.data.get(TIMER_DATA)
        devices=[i['device_id'] for p in self.profiles for i in identities(p)]
        bridge=Timers(self.hass,manager,devices)
        # Before the intent component has loaded there is nothing to ask, unless a device already has a timer list.
        if manager is None and not any(bridge.list_for(d) for d in bridge.device_ids):return None
        return bridge

    def timers(self,p):
        manager=self.timer_manager()
        if manager is None:return []
        owners={i['device_id']:i['runtime'] for i in identities(p)}
        return [{'id':t.id,'name':t.name or 'Timer','seconds_left':t.seconds_left,
                 'total_seconds':t.created_seconds,'is_active':t.is_active,'sampled_at':time.time(),'runtime':owners[t.device_id]}
                for t in manager.timers.values() if t.device_id in owners]

    def ringing_timers(self,p):
        """Finished timers whose alarm is sounding; core drops these from manager.timers before the FINISHED event."""
        entries=self.ringing.get(p['id'],{})
        for key in [k for k,t in entries.items() if time.time()-t['finished_at']>RINGING_TTL]:entries.pop(key)
        return sorted(entries.values(),key=lambda t:t['finished_at'])

    def active_identity(self,p):
        return native.active_identity(self.hass,p,self.overrides,self.timer_manager())

    def timer_identity(self,p,origin=None):
        """Where a new timer lives: a pinned runtime, else the asking satellite, else the active identity."""
        if p.get('voice_output')=='listener':
            if origin:
                found=match_identity(p,device_id=origin)
                if not found:raise ValueError('This assistant is no longer in this room')
                if found['runtime']=='satellite':return found
            elif p.get('listeners'):
                if len(p['listeners'])!=1:raise ValueError('Choose which assistant should ring')
                return p['listeners'][0]
            else:
                raise ValueError('No assistant in this room')
        if native.mode(p,self.overrides)=='auto' and origin:
            found=match_identity(p,device_id=origin)
            if found:return found
        return self.active_identity(p)

    async def start_alarm(self,p,device_id,name):
        """An alarm's time has come: a one second timer, so it sounds, shows and stops as a finished timer does."""
        manager=self.timer_manager()
        if manager is None:raise ValueError('Timer manager unavailable')
        target=self.timer_identity(p,device_id)
        if target['runtime'] in ('native','satellite'):
            await settle(native.start_timer(self.hass,manager,target['device_id'],0,0,1,name))
        else:
            await self.hass.services.async_call('voice_satellite','start_timer',{'entity_id':target['satellite'],'name':name,'hours':0,'minutes':0,'seconds':1},blocking=True)
        try:await self.publish(p,'timers')
        except Exception:_LOGGER.warning('Could not show the alarm on %s',p['id'],exc_info=True)

    def dot_ringing(self,p):
        """A Dot rings and stops by itself and reports only its Timer ringing sensor."""
        registry=er.async_get(self.hass)
        return any(e.domain=='binary_sensor' and e.entity_id.endswith('_timer_ringing') and self.hass.states.is_state(e.entity_id,'on')
                   for d in device_ids(p) if d for e in er.async_entries_for_device(registry,d))

    async def alarm(self,p,args,origin):
        """echo_alarm: the user's words decide where they are plain, the model's arguments only where they are not."""
        if not self.alarms:raise ValueError('Alarms are not available right now.')
        op,said=args['operation'],user_said()
        words,room=alarms.place(said,[label for _,label in assist.area_names(self.hass)],sure=True)
        p,origin,room=self.alarm_room(p,origin,room)
        heard=alarms.request(words) if said else None
        # What was plainly said counts, whatever the model made of it. Looking is never made into changing.
        if heard and (op!='list' or heard[0]=='list'):return await self.alarms.run(p,*heard,origin,room)
        if op=='list':return await self.alarms.run(p,op,None,origin,room)
        if op=='snooze':return await self.alarms.run(p,op,int(args.get('minutes') or alarms.SNOOZE),origin,room)
        days=alarms.split_days(words)[1]
        if op=='set':
            if said and not alarms.states_a_time(said):raise ValueError(alarms.NO_TIME)
            if said and not alarms.ABOUT.search(words):raise ValueError(alarms.NO_ALARM)
            when=alarms.from_model({**args,'day':''} if days else args,said)
            if when and not days and len(alarms.DAY.findall(words))==1 and (told:=alarms.said_day(args,words)) and when.day!=told.day:
                when=replace(when,day=told.day)  # Friday was said, whatever day the model gave
            return await self.alarms.run(p,op,when and replace(when,days=days),origin,room)
        if op!='set' and not alarms.SAYS_DAY.search(words):args={**args,'day':''}  # the model's guess, not a day that was said
        if op=='move':
            if not args.get('new_time'):args={**args,'new_time':args.get('time'),'time':None}
            new=alarms.from_model({'time':args.get('new_time')},'')
            if new is None:raise ValueError(alarms.NO_TIME)
            old=alarms.from_model(args,said) if args.get('time') else alarms.said_day(args,words)
            return await self.alarms.run(p,op,alarms.Move(old,new),origin,room)
        if said and not alarms.states_a_time(said):
            # The model fills in a time nobody said ("my alarm for tomorrow morning" became 00:00). The day counts.
            when=alarms.When(None,days=days) if days else alarms.said_day(args,words)
        else:
            when=alarms.from_model({**args,'day':''} if days else args,said)
            if when and days:when=replace(when,days=days)
        if when is None and op in ('cancel','skip'):when=alarms.said_day(args,words)
        if op=='cancel' and when is None and alarms.cancels_all(said):op='cancel_all'
        return await self.alarms.run(p,op,when,origin,room)

    def alarm_room(self,p,origin,room):
        """(profile, device, room name) for a request about alarms; the name is None in the room that was asked."""
        if not room:return p,origin,None
        area=next((area for area,label in assist.area_names(self.hass) if alarms.plain(label)==room),None)
        if area and area==p.get('area_id'):return p,origin,None
        chosen=self.rooms.get(area,{}).get('timers') if area else None  # the device picked for this room's timers
        if chosen and (device:=self.device_of(chosen)) and (owner:=self.profile_for_device(device)) and owner.get('area_id')==area:
            return owner,device,room
        other=next((q for q in self.profiles if area and q.get('area_id')==area and identities(q)),None)
        if other is None:raise ValueError(f'There is no Echo in the {room} that can ring.')
        return other,None,room

    def runtime_info(self,p):
        active=self.active_identity(p)
        return {'mode':native.mode(p,self.overrides),'active':active['runtime'] if active else None,
                'identities':[{k:v for k,v in i.items() if k!='node'} for i in identities(p)]}

    def snapshot(self,p):
        pilot=self.pilot_for(p)
        return {'profile':p,'hold_rooms':{k:v['light'] for k,v in self.holds.rooms.items()} if self.holds else {},'timers':self.timers(p),'ringing':self.ringing_timers(p),'result':self.results.get(p['id']),
                **({'nlu':pilot.status()} if pilot else {}),
                **({'kitchen_nlu':pilot.status()} if pilot is self.pilot else {}),
                'music_player':self.music_players.get(p['id'],p['music_player']),'recipe':self.cookbook.state(p),
                'forecast':self.forecasts.get(p['weather']),'runtime':self.runtime_info(p)}

    def refresh_display(self,p):
        self.hass.bus.async_fire(EVENT,{'device':p['id'],'refresh':True})

    async def publish(self,p,view,payload=None,wake=True):
        if p.get('area_id') and self.profile(p['id'])!=p:raise ValueError('Room changed, please try again')
        result={'view':view,'payload':payload or {},'timestamp':time.time()}
        self.results[p['id']]=result
        # Store first so a new/reloaded dashboard can recover the requested view.
        event={'device':p['id'],'result':result}
        if 'recipe' in result['payload']:event['recipe']=result['payload']['recipe']
        if view=='timers' and p.get('listeners'):
            event.update(timers=self.timers(p),ringing=self.ringing_timers(p))
            if self.screen_hold:self.screen_hold.schedule(p)
            if self.timer_journal:self.timer_journal.schedule()
        self.hass.bus.async_fire(EVENT,event)
        if wake:
            # The view is already stored and sent. A Kiosk that cannot be woken must not turn an action that was
            # carried out (a timer started, music playing) into a failed one.
            for key in ('kiosk_now_playing','kiosk_screensaver'):
                eid=p.get(key)
                if eid and self.hass.states.is_state(eid,'on'):
                    try:
                        await self.hass.services.async_call('switch','turn_off',{'entity_id':eid},blocking=True)
                    except Exception: _LOGGER.warning('Could not turn off %s to show the dashboard of %s',eid,p['id'],exc_info=True)
            nav=p.get('kiosk_navigation')
            if nav and not self.hass.states.is_state(nav,p['dashboard']):
                try:
                    await self.hass.services.async_call('select','select_option',{'entity_id':nav,'option':p['dashboard']},blocking=True)
                except Exception: _LOGGER.warning('Could not navigate %s to its dashboard',p['id'],exc_info=True)
        return result

    @callback
    def timer_event(self,event):
        p=route_profile(self.profiles,satellite=event.data.get('entity_id'))
        if p and identity(p,'dashboard') and p['satellite']==event.data.get('entity_id'):
            data=event.data
            if data.get('event_type')=='finished' and data.get('timer_id'):
                self.ringing.setdefault(p['id'],{})[data['timer_id']]={'id':data['timer_id'],'name':data.get('name') or 'Timer','total_seconds':data.get('total_seconds'),'finished_at':time.time(),'runtime':'dashboard'}
            if pilot:=self.pilot_for(p):pilot.timer_event(p,p['device_id'],data)
            # Native Voice Satellite owns audio and completion/dismissal; no duplicate alarm.
            self.hass.bus.async_fire(EVENT,{'device':p['id'],'timers':self.timers(p),'ringing':self.ringing_timers(p),'timer_event':dict(data)})
            if self.screen_hold:self.screen_hold.schedule(p)
            if self.timer_journal:self.timer_journal.schedule()

    @callback
    def native_timer_event(self,event):
        """esphome.kiosk_satellite_timer from the native runtime: same fields as voice_satellite_timer, plus dismissed."""
        data=event.data
        p=route_profile(self.profiles,device_id=data.get('device_id'))
        ident=match_identity(p,device_id=data.get('device_id')) if p else None
        if not ident or ident['runtime']!='native':return
        kind,timer_id=data.get('event_type'),data.get('timer_id')
        if kind=='finished' and timer_id:
            self.ringing.setdefault(p['id'],{})[timer_id]={'id':timer_id,'name':data.get('name') or 'Timer','total_seconds':data.get('total_seconds'),'finished_at':time.time(),'runtime':'native'}
        if pilot:=self.pilot_for(p):pilot.timer_event(p,ident['device_id'],data)
        if kind=='dismissed' and timer_id:
            # Silenced on the Kiosk (tap, stop word or vs_cancel): the device's own report, never a guess.
            self.forget(p,[timer_id])
            for waiter in self.native_waiters:
                if waiter['profile']==p['id']:
                    waiter['ids'].discard(timer_id)
                    if not waiter['ids'] and not waiter['future'].done():waiter['future'].set_result(True)
        self.hass.bus.async_fire(EVENT,{'device':p['id'],'timers':self.timers(p),'ringing':self.ringing_timers(p),'timer_event':dict(data)})
        if self.screen_hold:self.screen_hold.schedule(p)
        if self.timer_journal:self.timer_journal.schedule()

    async def dismiss(self,p,ringing):
        """Silence ringing alarms where they ring: the browser runtime through the Echo's dashboard, the native one
        through the Kiosk itself. A mixed list (runtime switched while ringing) is handled per runtime."""
        browser=[t for t in ringing if t.get('runtime','dashboard')!='native']
        kiosk=[t for t in ringing if t.get('runtime')=='native']
        if not kiosk:return await self.dismiss_dashboard(p,browser)
        if not browser:return await self.dismiss_native(p,kiosk)
        results=[await self.dismiss_dashboard(p,browser),await self.dismiss_native(p,kiosk)]
        statuses={r['status'] for r in results}
        status=next((s for s in ('failed','unconfirmed') if s in statuses),'not_ringing' if statuses=={'not_ringing'} else 'dismissed')
        return {'status':status,'timers':[t['name'] for t in ringing]}

    async def dismiss_native(self,p,ringing):
        """Ask the Kiosk what rings, silence it with vs_cancel and wait for its dismissed events. vs_cancel silences
        every ringing timer on the Kiosk at once; only a confirmed report counts as success."""
        ident=identity(p,'native')
        ids=[t['id'] for t in ringing]
        names=[t['name'] for t in ringing]
        finished=await native.list_ringing(self.hass,ident,self.dismiss_timeout)
        if finished is None:return {'status':'unconfirmed','timers':names}
        wanted={i for i in ids if i in finished}
        if not wanted:
            self.forget(p,ids)
            return {'status':'not_ringing','timers':names}
        others=[t['name'] for t in self.ringing_timers(p) if t['id'] in finished and t['id'] not in wanted]
        waiter={'profile':p['id'],'ids':set(wanted),'future':asyncio.get_running_loop().create_future()}
        self.native_waiters.append(waiter)
        try:
            if not await native.cancel_alert(self.hass,ident):return {'status':'unconfirmed','timers':names}
            try:
                async with asyncio.timeout(self.dismiss_timeout):await waiter['future']
            except TimeoutError:
                # The events may have been missed; only the Kiosk's own list may say the alert is gone.
                again=await native.list_ringing(self.hass,ident,self.dismiss_timeout)
                if again is None or wanted&again:return {'status':'unconfirmed','timers':names}
        finally:self.native_waiters.remove(waiter)
        self.forget(p,ids)
        result={'status':'dismissed','timers':names}
        if others:result['others']=others
        return result

    async def dismiss_dashboard(self,p,ringing):
        """Ask this Echo's dashboard to trigger Voice Satellite's own dismissal and report what happened."""
        token=secrets.token_hex(8)
        ids=[t['id'] for t in ringing]
        future=asyncio.get_running_loop().create_future()
        # Bound to this profile and these timers: a report from another Echo's card, or for another request, is ignored.
        self.dismissals[token]={'future':future,'profile':p['id'],'timers':ids}
        self.hass.bus.async_fire(EVENT,{'device':p['id'],'dismiss':{'request':token,'timers':[{'id':t['id'],'name':t['name']} for t in ringing]}})
        try:
            async with asyncio.timeout(self.dismiss_timeout):report=await future
        except TimeoutError:
            return {'status':'unconfirmed','timers':[t['name'] for t in ringing]}
        finally:self.dismissals.pop(token,None)
        if report.get('unknown'):
            # The display could not tell whether anything is ringing; say so rather than guess either way.
            return {'status':'unconfirmed','timers':[t['name'] for t in ringing]}
        if report.get('dismissed') or not report.get('present'):
            self.forget(p,ids)
            return {'status':'dismissed' if report.get('dismissed') else 'not_ringing','timers':[t['name'] for t in ringing]}
        return {'status':'failed','timers':[t['name'] for t in ringing]}

    async def dismiss_for_device(self,device_id,name=None,profile=None):
        """Silence this device's ringing alarm, never another Echo's. Callers with a validated owner map pass the profile."""
        p=profile or self.profile_for_device(device_id)
        if not p:return {'status':'unknown_device'}
        ringing=match_timers(name,self.ringing_timers(p),lambda t:t['name'],lambda t:t.get('total_seconds'))
        if not ringing:return {'status':'not_ringing'}
        result=await self.dismiss(p,ringing)
        if result['status']=='dismissed':await self.publish(p,'timers')
        return result

    def display_report(self,p,args):
        """The Echo's own dashboard reports a dismissal outcome or a device-side silence. Never an LLM-visible operation."""
        token=str(args.get('request') or '')
        ids=[i for i in (args.get('timers') or []) if isinstance(i,str)]
        if token:
            entry=self.dismissals.get(token)
            if not entry or entry['profile']!=p['id']:return {'status':'ignored'}
            if not entry['future'].done():entry['future'].set_result({'dismissed':bool(args.get('dismissed')),'present':bool(args.get('present')),'unknown':bool(args.get('unknown'))})
            return {'status':'recorded'}
        if not args.get('present') and self.forget(p,ids):
            # Silenced on the device itself (tap or stop word); keep the server's view honest for just those alarms.
            self.hass.bus.async_fire(EVENT,{'device':p['id'],'timers':self.timers(p),'ringing':self.ringing_timers(p)})
        return {'status':'recorded'}

    @callback
    def chat(self,event):
        """voice_satellite_chat from the browser runtime."""
        p=route_profile(self.profiles,satellite=event.data.get('entity_id'))
        if not p:return
        data=event.data
        self.show_reply(p,data.get('stt_text',''),data.get('tts_text',''),[t.get('name') for t in data.get('tool_calls',[])])

    @callback
    def show_reply(self,p,question,speech,tool_names):
        """Add a turn's spoken answer to the display (browser chat event or native conversation turn)."""
        if self.profile(p['id'])!=p:return
        names={(n or '').split('__')[-1] for n in tool_names}
        recent=self.results.get(p['id'])
        # The step that was just read out is on the screen already, and stays there instead of the same words as an answer.
        if recent and (recent['view']=='recipe' or 'recipe' in recent['payload']) and time.time()-recent['timestamp']<RECIPE_SPOKEN:return
        if recent and time.time()-recent['timestamp']<90 and names.intersection({'query_home_documents','echo_guide','echo_convert','echo_weather','echo_music','echo_show','echo_timer'}):
            updated={**recent,'payload':{**recent['payload'],'speech':speech or '','question':question or ''}}
            self.results[p['id']]=updated
            self.hass.bus.async_fire(EVENT,{'device':p['id'],'result':updated})
        elif speech and not any('timer' in (n or '').lower() for n in names):
            # Display the actual answer. Never execute actions by matching spoken prose.
            self.hass.async_create_task(self.publish(p,'answer',{'speech':speech,'question':question or ''}))

    async def forecast(self,p):
        entity=p['weather']
        async with self.locks.setdefault(entity,asyncio.Lock()):
            cached=self.forecasts.get(entity)
            if cached and time.time()-cached['fetched_at']<600:return cached
            state=self.hass.states.get(entity)
            if not state or state.state in ('unavailable','unknown'):raise ValueError('The weather provider is unavailable')
            result={'entity_id':entity,'source':state.attributes.get('friendly_name',entity),'fetched_at':time.time(),
                    'condition':state.state,'temperature':state.attributes.get('temperature'),
                    'temperature_unit':state.attributes.get('temperature_unit','°C'),
                    'wind_speed_unit':state.attributes.get('wind_speed_unit'),'hourly':[],'daily':[]}
            for kind in ('hourly','daily'):
                try:
                    response=await self.hass.services.async_call('weather','get_forecasts',{'entity_id':entity,'type':kind},blocking=True,return_response=True)
                    result[kind]=(response or {}).get(entity,{}).get('forecast',[])[:72 if kind=='hourly' else 7]
                except Exception:
                    result[kind+'_error']='Forecast unavailable'
            if not result['hourly'] and not result['daily']:raise ValueError('No forecast is available from this provider')
            self.forecasts[entity]=result
            return result

    async def weather(self,p,args):
        forecast=await self.forecast(p)
        period=args.get('period','today')
        now=dt_util.now()
        chosen=[]
        source=forecast['daily'] if period=='week' else forecast['hourly']
        for item in source:
            stamp=dt_util.parse_datetime(item.get('datetime',''))
            if not stamp:continue
            local=dt_util.as_local(stamp)
            if period=='week' or (period=='today' and local.date()==now.date() and local>=now-timedelta(hours=1)) or (period=='tomorrow' and local.date()==(now+timedelta(days=1)).date()) or (period=='next_hours' and now-timedelta(hours=1)<=local<=now+timedelta(hours=12)):
                chosen.append((local.strftime('%a %d') if period=='week' else local.strftime('%H:%M'),item))
        await self.publish(p,'weather',{'period':period})
        # Short lines, not the provider's rows: the model reads the whole result before it answers (core.forecast_brief).
        return {'source':forecast['source'],'temperature_unit':forecast['temperature_unit'],'current_temperature':forecast['temperature'],'period':period,
                **forecast_brief(chosen,daily=period=='week',wind_unit=forecast.get('wind_speed_unit')),'note':'Summarise only the requested period. An empty rain_mm is unknown, not zero.'}

    def speaker(self,p,args):
        if not p['music_player']:raise ValueError('No unambiguous speaker for this room')
        requested=args.get('speaker')
        if requested:
            match=[x['entity_id'] for x in p['speakers'] if requested.casefold() in (x['entity_id'].casefold(),x['name'].casefold())]
            if len(match)!=1:raise ValueError('Choose a configured speaker: '+', '.join(x['name'] for x in p['speakers']))
            return match[0]
        return self.music_players.get(p['id'],p['music_player'])

    def playback_target(self,p):
        """The entity actually carrying this Echo's music: the selected player when it is active, else a playing
        native member's group coordinator (Sonos app, Spotify Connect, AirPlay). The card applies the same rule."""
        if not p['music_player']:return None
        selected=self.speaker(p,{})
        def state(e):return getattr(self.hass.states.get(e),'state',None)
        for wanted in ('playing','paused'):
            if state(selected)==wanted:return selected
            for e in p.get('native_players',[]):
                if state(e)!=wanted:continue
                members=(getattr(self.hass.states.get(e),'attributes',None) or {}).get('group_members') or []
                return members[0] if members and members[0] in p['native_players'] and state(members[0])==wanted else e
        return selected

    def volume_players(self,p,speaker=None):
        """The speakers a louder or quieter request moves. Each of the room's own speakers that is playing, else all
        of them: every one moves by the same step, so the balance between them is kept, and ducking holds its
        levels per speaker. A named speaker, or a room without native players, is that one player."""
        selected=self.speaker(p,{'speaker':speaker} if speaker else {})
        def state(e):return getattr(self.hass.states.get(e),'state',None)
        if not speaker:
            room=[e for e in p.get('native_players',[]) if volume_level(self.hass.states.get(e)) is not None]
            playing=[e for e in room if state(e) in PLAYING]
            if playing:return playing
            if room and selected==p['music_player']:return room
        return [selected]

    def music_playing(self,p):
        if not p['music_player']:return False
        return any(getattr(self.hass.states.get(e),'state',None) in PLAYING for e in [*self.volume_players(p),self.playback_target(p)])

    async def step_volume(self,p,direction,speaker=None,context=None,*,steps=1,points=None):
        """Louder (direction 1) or quieter (-1) on this room's speakers: steps of the profile's volume_step ("a lot
        louder" is three), or points out of 100 ("up by 10"). Every speaker moves by the same amount.

        Going up stops at the profile's volume_max; a speaker already above it (set from the Sonos app) stays where
        it is. A speaker ducked for the voice turn making this request reads a tenth of its level, so the change
        goes on the level it will return to; ducking then brings it back there. status is at_limit when no speaker
        moved because each was already as loud or as quiet as a request takes it."""
        delta=direction*(points/100 if points is not None else steps*p['volume_step'])
        top=p.get('volume_max',DEFAULT_VOLUME_MAX)
        def level(before):
            moved=round(before+delta,2)
            return max(0.0,moved) if delta<0 else min(max(top,before),moved)
        changed,playing,capped=await self._move_volume(p,level,speaker,context)
        return {'status':'completed' if changed else 'at_limit','direction':'up' if direction>0 else 'down','playing':playing,
                'capped':capped and direction>0}

    async def set_volume(self,p,level,speaker=None,context=None):
        """This room's speakers (the ones a step moves) all to one level between 0 and 1, at most the profile's
        volume_max. During a duck the level is the one the music comes back at when the turn ends."""
        if isinstance(level,bool) or not isinstance(level,(int,float)) or not math.isfinite(level) or not 0<=level<=1:
            raise ValueError('Volume must be between 0 and 100')
        top=p.get('volume_max',DEFAULT_VOLUME_MAX)
        target=round(min(level,top),2)
        changed,playing,_=await self._move_volume(p,lambda before:target,speaker,context)
        return {'status':'completed','volume':round(target*100),'capped':level>top+1e-9,'changed':changed,'playing':playing}

    async def _move_volume(self,p,level,speaker,context):
        """Apply level(before) -> after to each speaker; (any changed, music playing, any held at volume_max)."""
        self.check_room_speakers(p)
        players=[e for e in self.volume_players(p,speaker) if volume_level(self.hass.states.get(e)) is not None]
        if not players:raise unusable(self.hass,next(iter(self.volume_players(p,speaker)),None),'That speaker is unavailable')
        playing=self.music_playing(p)
        top=p.get('volume_max',DEFAULT_VOLUME_MAX)
        changed=capped=False
        for player in players:
            # The room or its Sonos group can change while earlier speakers are written.
            self.check_room_speakers(p)
            lease=self.ducking.leases.get(player) if self.ducking else None
            before=lease['original'] if lease else None
            after=await self.ducking.set(player,level(before)) if lease else None
            if after is None:
                # Not ducked, or the duck ended while this waited: the speaker's own level is the one to move.
                before=volume_level(self.hass.states.get(player))
                if before is None:continue
                after=level(before)
                if after!=before:await self.hass.services.async_call('media_player','volume_set',{'entity_id':player,'volume_level':after},blocking=True,context=context)
            changed=changed or after!=before
            capped=capped or abs(after-max(top,before))<1e-9
        return changed,playing,capped

    def check_room_speakers(self,p):
        if (p.get('screenless') or p.get('voice_output')) and self.profile(p['id'])!=p:
            raise ValueError('Room changed, please try again')
        if not (p.get('screenless') or p.get('auto_music')):return
        # Sonos can forward a transport command on a member to the whole group.
        allowed={*p['native_players'],*(speaker['entity_id'] for speaker in p['speakers'])}
        for player in allowed:
            attrs=getattr(self.hass.states.get(player),'attributes',None) or {}
            if set(attrs.get('group_members') or [])-allowed:
                raise ValueError('This speaker is grouped with another room')

    async def music(self,p,args,context=None,*,on_write=None,timing=None,origin=None):
        if timing is not None:
            # The room pilot times its own turn; on_write runs before the first service call that changes anything.
            return await self._music(p,args,context,timing,on_write)
        with music_timing(self.pilot_for(p)) as timing:
            try:return await self._music(p,args,context,timing,on_write,origin)
            except ValueError as err:
                timing.fields['refused']=refusal(err)
                raise

    async def play_media(self,p,data,context,timing):
        """Common dispatch boundary for resolved radio and the conversation tool."""
        self.check_room_speakers(p)
        timing.watch_playback(self,p,data['entity_id'])
        try:
            with timing.stage('play_media'):
                await self.hass.services.async_call('music_assistant','play_media',data,blocking=True,context=context)
        except BaseException:
            if timing.observer and timing.observer.playback and timing.observer.playback[0] is timing:
                timing.observer.end_playback('unconfirmed')
            raise
        timing.mark('accepted')

    async def _music(self,p,args,context,timing,on_write=None,origin=None):
        """origin is the voice device of a model's tool call: a play that is slow to start is then answered early."""
        self.check_room_speakers(p)
        spoken=user_said() if args.get('action','play') in ('play','search','shuffle') else ''
        args=playlist_args(args,spoken)
        top=None if on_write else top_songs.asked(spoken,args)
        if top:args={**args,'action':'search' if args.get('action')=='search' else 'play'}
        player=self.speaker(p,args)
        action=args.get('action','play')
        # The pilot only ever plays; a request rewritten into anything else stops here, before any write.
        if on_write and action!='play':on_write(None)
        if action in ('volume_up','volume_down'):
            steps=args.get('steps') or 1
            result=await self.step_volume(p,1 if action=='volume_up' else -1,args.get('speaker'),context,steps=steps)
            await self.publish(p,'music',{'player':player})
            limit='maximum' if action=='volume_up' else 'minimum'
            moved='one step' if steps==1 else f'{steps} steps'
            result['note']=f"The volume went {result['direction']} {moved}. Confirm in two or three words." if result['status']=='completed' else f'The volume is already at its {limit}; nothing changed. Say so.'
            return result
        if action=='volume':
            # The same speakers and limit as a spoken level the relay sets itself: all the room's speakers to it.
            result=await self.set_volume(p,float(args['volume'])/100,args.get('speaker'),context)
            await self.publish(p,'music',{'player':player})
            result['note']=(f"Volume {result['volume']} is the highest allowed; it was set to that. Say so in a few words." if result['capped']
                            else f"The volume is now {result['volume']} percent. Confirm in two or three words.")
            return result
        # Transport controls follow what is actually playing unless a speaker was named.
        target=player if args.get('speaker') or action in ('play','search','select','volume') else self.playback_target(p)
        if not self.hass.states.get(target) or self.hass.states.is_state(target,'unavailable'):raise unusable(self.hass,target,'That speaker is unavailable')
        if action=='select':
            self.music_players[p['id']]=player
            return await self.publish(p,'music',{'player':player})
        resolution=None
        if action in ('play','search'):
            recent=False
            if top:args={**args,'media_type':'artist','query':top_songs.performer(args,top[0]),'artist':'','album':''}
            elif p.get('area_id') in self.assist_areas and args.get('media_type')!='playlist':
                args,recent=album_args(args,spoken)
            args=artist_args(args)
            query=args.get('query','').strip()
            if not query:raise ValueError('A track, artist, playlist or station is required')
            data={'entity_id':player,'media_id':query,'enqueue':'replace'}
            if args.get('media_type'):data['media_type']=args['media_type']
            if args.get('artist'):data['artist']=args['artist']
            if args.get('album'):data['album']=args['album']
            kind=args.get('media_type')
            entry=p.get('music_assistant_entry')
            async def search(fields):
                with timing.stage('library_search' if fields.get('library_only') else 'provider_search'):
                    return await self.hass.services.async_call('music_assistant','search',
                        {'config_entry_id':entry,**fields},blocking=True,return_response=True,context=context)
            async def saved_station():
                # A station saved in the library, by its exact name. Failing to look is never fatal: the request
                # then goes on exactly as it would have without this.
                if not entry:return None
                try:
                    async with asyncio.timeout(4):return await library_station(search,query)
                except Exception:
                    _LOGGER.warning('Library radio lookup failed for %r',query,exc_info=True)
                    return None
            if kind in ('track','artist','album','playlist') or not kind:
                if not entry:raise ValueError('Music Assistant is not configured for this Echo')
                # The room pilot only plays the kind it has read itself and leaves the rest to the model.
                said='' if on_write else spoken
                backend=MusicBackend(self.hass,entry,p.get('music_resolver_agent'),context,self.music_catalog_cache,timing)
                async with asyncio.timeout(25):
                    guess=None
                    if kind in ('track','album') and args.get('artist') and not args.get('album') and artist_unsaid(said,query):
                        # The model named an artist nobody said. What the library has by that title comes first.
                        guess=await resolve_music(search,query,kind,'','',args.get('version',''))
                        if guess['status']=='not_found':guess=await resolve_other_kind(search,query,kind,said,version=args.get('version',''))
                    if top:
                        resolution=await top_songs.resolve(search,backend,query,top[1])
                    elif guess and guess['status']=='matched':
                        resolution=guess
                    elif kind=='playlist':
                        resolution=await resolve_playlist(search,query)
                    elif recent:
                        resolution=await resolve_latest(search,backend,args['artist'],dt_util.now().date())
                    elif p.get('music_resolver_agent') or model.page(self.hass) is not None:
                        resolution=await resolve_with_fallback(search,backend.catalog,backend.advise,query,kind,args.get('artist',''),args.get('album',''),args.get('version',''),said)
                    else:
                        resolution=await resolve_music(search,query,kind,args.get('artist',''),args.get('album',''),args.get('version',''))
                        if resolution['status']=='not_found':
                            resolution=await resolve_otherwise(search,query,kind,said,args.get('artist',''),args.get('album',''),args.get('version','')) or resolution
                    if resolution['status']=='not_found' and not top and (top:=top_songs.request(said,greatest=True)):
                        # "Queen's greatest hits" without an album of that name.
                        resolution=await top_songs.resolve(search,backend,top_songs.performer(args,top[0]),top[1])
                        if resolution['status']!='matched':top=None
                if action=='search':return resolution
                if kind!='playlist' and resolution['status']=='not_found' and not args.get('artist') and not top:
                    # The model often calls a station a track ("play Smooth Relax"): a saved station of that
                    # exact name is what was meant.
                    station=await saved_station()
                    if station:resolution={'status':'matched','match':station,'media_type':'radio'}
                if resolution['status']=='not_found' and kind in music_meant.KINDS and said and not top and not recent and (other:=model.asks_about_music(self.hass)):
                    with timing.stage('meant'):
                        resolution=await music_meant.resolve(self.hass,search,other,said,context,self.music_catalog_cache) or resolution
                if resolution['status']!='matched':
                    # The pilot hands an unmatched request to the model untouched; only the model's call shows it.
                    if not on_write:await self.publish(p,'answer',{'question':query,'speech':resolution.get('question') or resolution.get('message')})
                    return resolution
                data={'entity_id':player,'media_id':resolution['match']['uri'],'enqueue':'replace','media_type':resolution.get('media_type',kind)}
                kind=resolution.get('media_type',kind)
                if resolution.get('tracks'):data.update(media_id=resolution['tracks'],media_type='track')
            elif action=='search':
                raise ValueError('Search supports tracks, artists, albums and playlists')
            elif kind=='radio':
                # The saved station plays at once; a name Music Assistant has to look up online (TuneIn) can take
                # long enough for the voice turn to time out while the music starts anyway.
                station=await saved_station()
                timing.fields['saved_radio']=bool(station)
                if station:
                    resolution={'status':'matched','match':station,'media_type':'radio'}
                    data={'entity_id':player,'media_id':station['uri'],'enqueue':'replace','media_type':'radio'}
            self.check_room_speakers(p)
            if on_write:on_write(kind)
            # Every play sets the queue's shuffle explicitly so an earlier shuffle never scrambles an album:
            # artists shuffle unless told otherwise, everything else plays in order.
            if kind not in ('radio','podcast'):
                with timing.stage('shuffle'):
                    await self.set_shuffle(player,top[2] if top else args.get('shuffle',kind=='artist'),context)
        elif action=='shuffle':
            await self.set_shuffle(target,args.get('shuffle',True),context,force=True)
            await self.publish(p,'music',{'player':player})
            state=self.hass.states.get(target)
            return {'status':'request_accepted','player':target,'shuffle':state.attributes.get('shuffle'),'note':'Confirm shuffle on or off only if the shuffle field matches the request.'}
        else:
            service={'pause':'media_pause','resume':'media_play','next':'media_next_track','previous':'media_previous_track','stop':'media_stop'}.get(action)
            if not service:raise ValueError('Unsupported music action')
            # A pause or stop asked for here is meant: the stop route must not undo it as an outside pause.
            if action in ('pause','stop') and self.stop_route:self.stop_route.release(p['id'])
            domain,data='media_player',{'entity_id':target}
        self.check_room_speakers(p)
        if on_write:on_write(kind if action=='play' else None)
        # Worked out from a description or a mishearing: what is played is said, as it may not be what was meant.
        named={'say':resolution['say']} if resolution and resolution.get('say') else {}
        async def accepted():
            self.music_players[p['id']]=player
            with timing.stage('publish'):
                await self.publish(p,'music',{'player':player})
        if action=='play' and origin and not on_write:
            async def play():
                await self.play_media(p,data,context,timing)
                if timing.fields.get('early_ack') and self.profile(p['id'])==p:await accepted()
            timing.fields['early_ack']=not await early.finish(self,p,origin,play(),limit=25,late="I couldn't confirm that music.",context=context)
            if timing.fields['early_ack']:
                # The speaker still reports whatever it played before, so neither its state nor its title is passed on.
                return {**named,'match':resolution.get('match') if resolution else None,'status':'request_accepted','player':target,
                    'note':'Keep the acknowledgement to one or two words. The request was accepted and playback is starting.'}
        elif action=='play':
            await self.play_media(p,data,context,timing)
        else:
            with timing.stage('control'):
                await self.hass.services.async_call(domain,service,data,blocking=True,context=context)
        if (p.get('screenless') or p.get('area_id')) and self.profile(p['id'])!=p:raise ValueError('Room changed during playback')
        await accepted()
        state=self.hass.states.get(target)
        result={**named,'match':resolution.get('match') if resolution else None,'status':'request_accepted','player':target,'state':state.state,'title':state.attributes.get('media_title'),'note':'The request was accepted; report playback as started only if state is playing.'}
        if action=='play':
            result['shuffle']=state.attributes.get('shuffle')
            result['note']='Keep the acknowledgement to one or two words. The request was accepted, playback may still be starting.'
        return result

    async def set_shuffle(self,entity_id,shuffle,context,force=False):
        state=self.hass.states.get(entity_id)
        attrs=getattr(state,'attributes',None) or {}
        if not attrs.get('supported_features',0)&32768:  # MediaPlayerEntityFeature.SHUFFLE_SET
            if force:raise ValueError('That speaker cannot shuffle')
            return
        if not force and attrs.get('shuffle')==bool(shuffle):return
        try:await self.hass.services.async_call('media_player','shuffle_set',{'entity_id':entity_id,'shuffle':bool(shuffle)},blocking=True,context=context)
        except Exception:
            if force:raise
            # Playback still goes ahead; the result reports the queue's real shuffle state.
            _LOGGER.warning('Could not set shuffle on %s',entity_id,exc_info=True)

    def relay_control(self,p,origin):
        """A configured input may control its room directly when the screen is down."""
        if (not origin or not p or p.get('area_id') not in self.assist_areas
                or p.get('relay',{}).get('fallback_agent') not in VOICE_AGENTS
                or self.profile_for_input(origin)!=p):
            return None
        matches=[s for s in input_satellites(p) if self.device_of(s)==origin]
        if len(matches)!=1:return None
        entry=er.async_get(self.hass).async_get(matches[0])
        if not entry or er.async_get_effective_area_id(self.hass,entry)!=p['area_id']:
            return None
        return matches[0]

    def voice_area(self,p,origin,*,require_area=True):
        ident=match_identity(p,device_id=origin)
        if not ident and (source:=self.relay_control(p,origin)):
            ident={'satellite':source}
        if not ident or self.profile(p['id'])!=p:
            raise ValueError('Unknown satellite or room')
        registry=er.async_get(self.hass)
        satellite=registry.async_get(ident['satellite'])
        if not satellite or satellite.device_id!=origin:
            raise ValueError('Check the satellite in Home Assistant')
        area=er.async_get_effective_area_id(self.hass,satellite)
        if p.get('voice_output'):
            if area and area!=p['area_id']:raise ValueError('This satellite is assigned to another room')
            area=p['area_id']
        if require_area and not area:raise ValueError('Assign this satellite to a room')
        if p.get('area_id') and p['area_id']!=area:raise ValueError('This satellite has moved')
        return area

    def resolve_light(self,area,pinned):
        registry=er.async_get(self.hass)
        if pinned:
            light=registry.async_get(pinned)
        else:
            matches=[e for e in registry.entities.values() if e.domain=='light' and not e.disabled_by
                     and er.async_get_effective_area_id(self.hass,e)==area and async_should_expose(self.hass,'conversation',e.entity_id)]
            groups=[e for e in matches if e.platform=='group']
            if groups:matches=groups
            if len(matches)!=1:raise ValueError('Name the light to control in this room')
            light=matches[0]
        if not light or getattr(light,'disabled_by',None) or area!=er.async_get_effective_area_id(self.hass,light):
            raise ValueError('The satellite and light must be in the same area')
        if not async_should_expose(self.hass,'conversation',light.entity_id):
            raise ValueError('This light is not exposed to Assist')
        state=self.hass.states.get(light.entity_id)
        if not state or state.state in ('unknown','unavailable'):
            raise unusable(self.hass,light.entity_id,'The room lights are unavailable')
        return light.entity_id

    def assist_route(self,p,origin,text,**kwargs):
        area=self.voice_area(p,origin)
        if area not in self.assist_areas:
            raise ValueError('Assist routing is not enabled for this room')
        return assist.resolve(self,area,text,async_should_expose,**kwargs)

    async def assist_power(self,p,args,context,origin,*,pilot_route=None,utterance=None):
        text=self.power_said(lambda said:self.assist_route(p,origin,said,requested=args.get('room'))) if utterance is None else utterance
        brightness=args.get('brightness_pct')
        def resolve():
            return self.assist_route(p,origin,text,brightness=brightness,requested=args.get('room'))
        route=resolve()
        if pilot_route is not None and route!=pilot_route:
            raise ValueError('Device changed, please try again')
        rule=self.lighting_rules[route.area] if route.override else None
        def check_route():
            if resolve()!=route:raise ValueError('Device changed, please try again')
        async with self.locks.setdefault('lights:'+str(route.area),asyncio.Lock()):
            if context and context.user_id:
                user=await self.hass.auth.async_get_user(context.user_id)
                if not user or not user.permissions.check_entity(route.entity,POLICY_CONTROL):
                    raise ValueError('No permission to control this device')
                if rule and any(not user.permissions.check_entity(rule[k],POLICY_CONTROL)
                                for k in ('helper','automation') if k in rule):
                    raise ValueError('No permission to control the room lighting')
            check_route()
            if self.holds:
                await self.holds.replace_for_power(route.entity)
            if route.entity.startswith('media_player.'):
                service=await self.tv_power(p,origin,route.entity,route.action,context)
                return {'status':'request_accepted','entity_id':route.entity,'service':service}
            service=await lighting.apply(self.hass,route.area,rule,route.entity,route.action,brightness,context,check_route)
            return {'status':'request_accepted','entity_id':route.entity,'service':service}

    @staticmethod
    def power_said(resolve):
        """What was said, or the one part of it that names a device to switch: "turn off the lights and tell me a joke"."""
        text=user_said()
        try:
            resolve(text)
        except ValueError:
            from .voice import twofold
            found={}
            for part in twofold.power_parts(text):
                try:found[resolve(part)]=part
                except ValueError:continue
            if len(found)==1:return next(iter(found.values()))
        return text

    async def device_power(self,p,context,origin):
        local=self.voice_area(p,origin,require_area=False)
        text=self.power_said(lambda said:power.resolve(self.hass,self.televisions,self.christmas_light,local,said))
        entity,action=power.resolve(self.hass,self.televisions,self.christmas_light,local,text)
        if context and context.user_id:
            user=await self.hass.auth.async_get_user(context.user_id)
            if not user or not user.permissions.check_entity(entity,POLICY_CONTROL):
                raise ValueError('No permission to control this device')
            if self.voice_area(p,origin,require_area=False)!=local or power.resolve(self.hass,self.televisions,self.christmas_light,local,text)!=(entity,action):
                raise ValueError('Room changed, please try again')
        if not async_should_expose(self.hass,'conversation',entity):
            raise ValueError('This device is not exposed to Assist')
        power.check_target(self.hass,entity,action)
        service=await self.tv_power(p,origin,entity,action,context)
        return {'status':'request_accepted','entity_id':entity,'service':service}

    def said_room(self,p,origin,room):
        """The room the model gave, when that is the room that was asked or one that was named; else the one that was."""
        plain=alarms.plain  # numbers as digits: "bedroom two" is Bedroom 2
        words=f' {plain(user_said())} '
        if re.search(r' here | this room ',words):return None
        if room and f' {plain(room)} ' in words:return room
        labels=list(assist.area_names(self.hass))
        heard=[(area,label) for area,label in labels if f' {plain(label)} ' in words]
        # "Bedroom" is not named by "Bedroom 2".
        heard=[(area,label) for area,label in heard if not any(plain(label)!=plain(o) and f' {plain(label)} ' in f' {plain(o)} ' for _,o in heard)]
        named={area for area,_ in heard}
        meant={area for area,label in labels if label==room}
        if room is None or not named and meant=={self.voice_area(p,origin,require_area=False)}:
            if not named:return room
        elif meant & named:return room
        if len(named)==1:return heard[0][1]
        raise ValueError('Name one room that has heating.')

    def heating_target(self,p,asked,origin):
        """(entity, new setting or None, what to say) for a heating.Heat or heating.Boost. Looks only."""
        if isinstance(asked,heating.Boost):
            entity,said=heating.boost(self.hass,async_should_expose,asked)
            return entity,None,said
        if asked.to is None and not asked.by:raise Offline(heating.ONLY_DEGREES)
        entity,room=heating.zone(self.hass,async_should_expose,self.voice_area(p,origin,require_area=False),asked.room)
        target=heating.wanted(self.hass,entity,asked)
        return entity,target,f'{room[0].upper()}{room[1:]} heating set to {heating.degrees(target)}.'

    async def heating_plan(self,p,asked,context,origin):
        """(the call that does it, what to say). Everything that can be refused is refused here."""
        entity,target,said=self.heating_target(p,asked,origin)
        if context and context.user_id:
            user=await self.hass.auth.async_get_user(context.user_id)
            if not user or not user.permissions.check_entity(entity,POLICY_CONTROL):
                raise ValueError('No permission to control this device')
            if self.heating_target(p,asked,origin)[0]!=entity:raise ValueError('Room changed, please try again')
        # Without a length the heating keeps a new setting until its own next change.
        service,data=('turn_on',{}) if target is None else ('set_temperature',{'temperature':target})
        async def send():
            await self.hass.services.async_call(entity.split('.')[0],service,{'entity_id':entity,**data},blocking=True,context=context)
        return send,said

    async def tv_target(self,p,ask,context,origin):
        """The TV that is meant. Everything that can be refused is refused here, before anything is sent."""
        def find():
            entity=self.tv.find(ask,self.voice_area(p,origin,require_area=False))
            if not async_should_expose(self.hass,'conversation',entity):raise ValueError('This device is not exposed to Assist')
            return entity
        entity=find()
        if context and context.user_id:
            user=await self.hass.auth.async_get_user(context.user_id)
            if not user or not user.permissions.check_entity(entity,POLICY_CONTROL):
                raise ValueError('No permission to control this device')
            if find()!=entity:raise ValueError('Room changed, please try again')
        if not self.hass.states.get(entity) or self.hass.states.get(entity).state=='unavailable':
            raise unusable(self.hass,entity,'The requested device is unavailable.')
        if ask.action=='open':self.tv.check_open(entity,ask.thing)
        else:self.tv.check_on(entity)
        return entity

    async def tv_control(self,p,ask,context,origin):
        """An app or input, pause, play or the sound of a TV; ask is what tv.request or tv.from_model read."""
        entity=await self.tv_target(p,ask,context,origin)
        if ask.action=='open':
            work=self.tv.open(entity,ask.thing,context)
            if origin:
                await early.finish(self,p,origin,work,limit=tv.ON_WAIT+20,late=f"I couldn't put {ask.thing} on {self.tv.name(entity)}.",context=context)
            else:await work
        else:
            await (self.tv.hold if ask.action in ('pause','play') else self.tv.sound)(entity,ask.action,context)
        return {'status':'request_accepted','entity_id':entity,'action':ask.action,'thing':ask.thing}

    async def tv_power(self,p,origin,entity,action,context):
        """Switch a TV or the tree. Turning a TV on waits for its wake-up automation, which can wait for the TV."""
        domain,service=entity.split('.')[0],'turn_'+action
        tv_on=(domain,action)==('media_player','on')
        work=self.tv.turn_on(entity,context) if tv_on else self.hass.services.async_call(domain,service,{'entity_id':entity},blocking=True,context=context)
        if origin and tv_on:
            await early.finish(self,p,origin,work,limit=40,late="I couldn't confirm that the TV turned on.",context=context)
        else:await work
        return service

    async def room_lights(self,p,args,context,origin):
        text=user_said()
        if self.christmas_light and power.TREE.search(power.normalize(text)):
            return await self.device_power(p,context,origin)
        local=self.voice_area(p,origin)
        area=lighting.target_area(self.hass,self.lighting_rules,local,args.get('room'),text)
        rule=self.lighting_rules.get(area)
        pinned=p.get('room_light') if local==area else None
        if rule:
            pins={q['room_light'] for q in self.profiles if q.get('area_id')==area and q.get('room_light')}
            if rule.get('light'):pins.add(rule['light'])
            if pinned:pins.add(pinned)
            if len(pins)>1:raise ValueError('Conflicting room lights')
            pinned=next(iter(pins),None)
        action='off' if args.get('brightness_pct')==0 else args['action']
        if action not in ('on','off'):raise ValueError('Invalid light action')
        async with self.locks.setdefault('lights:'+area,asyncio.Lock()):
            light=self.resolve_light(area,pinned)
            if context and context.user_id:
                user=await self.hass.auth.async_get_user(context.user_id)
                if not user or not user.permissions.check_entity(light,POLICY_CONTROL):
                    raise ValueError('No permission to control this light')
                if rule and any(not user.permissions.check_entity(rule[k],POLICY_CONTROL)
                                for k in ('helper','automation') if k in rule):
                    raise ValueError('No permission to control the room lighting')
            def check_route():
                if self.voice_area(p,origin)!=local or self.resolve_light(area,pinned)!=light:
                    raise ValueError('Room changed, please try again')
            check_route()
            if self.holds:
                await self.holds.replace_for_power(light)
            service=await lighting.apply(self.hass,area,rule,light,action,args.get('brightness_pct'),context,check_route)
            return {'status':'request_accepted','entity_id':light,'service':service}

    async def execute(self,p,action,args,context=None,origin=None,*,pilot_repeat=False,pilot_music=None,recipe_step=False):
        if action=='recipe':
            try:return await self.cookbook.from_args(p,args,context,origin,user_said())
            except RecipeNotDone as err:
                if args.get('operation')=='read':raise ValueError('No recipe is open. Answer from what you know.') from err
                raise Offline(str(err)) from err
        if action=='heating':
            asked=heating.request(user_said())
            if not isinstance(asked,heating.Heat):
                if not_now(user_said()):raise ValueError(NOT_NOW_SAID)
                if heating.of_what(user_said()):raise Offline(heating.OF_WHAT)
                room=assist.name(str(args.get('room') or '')).removesuffix(' heating') or None
                if (args.get('temperature') is None)==(args.get('change') is None):raise ValueError('Say a temperature, like set the heating to 20 degrees.')
                asked=heating.Heat(self.said_room(p,origin,room),args.get('temperature'),args.get('change') or 0.0)
            send,said=await self.heating_plan(p,asked,context,origin)
            await send()
            return {'status':'request_accepted','message':said,'note':'Answer with the message, unchanged.'}
        if action=='tv' or action=='power' and self.televisions and tv.request(user_said()):
            asked=tv.request(user_said())
            if not asked and not_now(user_said()):raise ValueError(NOT_NOW_SAID)
            return await self.tv_control(p,asked or tv.from_model(args),context,origin)
        if action in ('power','lights') and self.relay_control(p,origin):
            return await self.assist_power(p,args,context,origin)
        if p.get('voice_output') and (self.profile(p['id'])!=p or (origin and origin not in device_ids(p))):
            raise ValueError('Room changed, please try again')
        if action in ('power','lights') and p.get('area_id') in self.assist_areas:
            return await self.assist_power(p,args,context,origin)
        if action=='power':return await self.device_power(p,context,origin)
        if action=='lights':return await self.room_lights(p,args,context,origin)
        if action=='weather':return await self.weather(p,args)
        # Only the room pilot passes pilot_music: its write hook and timing, never a model or card argument.
        if action=='music':return await self.music(p,args,context,**(pilot_music or {'origin':origin}))
        if action=='convert':
            result=convert(args['value'],args['from_unit'],args['to_unit'],said=user_said())
            await self.publish(p,'answer',result)
            return result
        if action=='show':
            if p.get('screenless'):raise ValueError('This satellite has no screen')
            if args.get('view') not in VIEWS:raise ValueError('Unknown view')
            return await self.publish(p,args['view'],{'asked':True})
        if action=='timer':
            manager=self.timer_manager()
            if not manager:raise ValueError('Timer manager unavailable')
            op=args.get('operation','start')
            if op not in ('status','start','pause','resume','cancel','dismiss','add'):raise ValueError('Unsupported timer operation')
            extra={}
            if op=='status':
                return {'timers':self.timers(p),'ringing':self.ringing_timers(p)}
            if op=='start':
                seconds=int(args.get('seconds',0))
                if not 1<=seconds<=86400:raise ValueError('Choose 1 second to 24 hours')
                # The model supplies a length even when none was said ("set a party timer", a mishearing of
                # "five minute", became an hour). A spoken request has to name one; the card sends no words.
                said=user_said()
                if pilot_repeat:
                    # Only the pilot can supply this keyword, never a model or card argument.
                    pilot=self.pilot_for(p)
                    if not pilot or not pilot.consume_repeat(p,origin,seconds):raise ValueError(NO_LENGTH)
                elif said and not recipe_step and not states_a_length(said):raise ValueError(NO_LENGTH)
                before=set(manager.timers)
                hours,remainder=divmod(seconds,3600)
                minutes,secs=divmod(remainder,60)
                name=normalize_timer_name(args.get('name'))
                # The model sends "None" or "null" as text for a timer without a name.
                name=('Timer' if name in ('','none','null') else name)[:80]
                if not origin and args.get('listener'):
                    if not any(i['device_id']==args['listener'] for i in p.get('listeners',())):
                        raise ValueError('Choose an assistant in this room')
                    origin=args['listener']
                target=self.timer_identity(p,origin)
                if target['runtime'] in ('native','satellite'):
                    await settle(native.start_timer(self.hass,manager,target['device_id'],hours,minutes,secs,name))
                else:
                    await self.hass.services.async_call('voice_satellite','start_timer',{'entity_id':target['satellite'],'name':name,'hours':hours,'minutes':minutes,'seconds':secs},blocking=True,context=context)
                if not any(key not in before and timer.device_id==target['device_id'] for key,timer in manager.timers.items()):
                    raise ValueError('Home Assistant did not create the timer. Check the satellite connection.')
            else:
                wanted=normalize_timer_name(args.get('name'))
                requested=args.get('timer_id')
                ringing=[t for t in self.ringing_timers(p) if t['id']==requested] if requested else match_timers(args.get('name'),self.ringing_timers(p),lambda t:t['name'],lambda t:t.get('total_seconds'))
                if ringing and op in ('cancel','dismiss'):
                    result=await self.dismiss(p,ringing)
                    if result['status']=='dismissed':
                        await self.publish(p,'timers')
                        reply={'timers':self.timers(p),'ringing':self.ringing_timers(p),'status':'dismissed','dismissed':result['timers'],'note':'The alarm has been silenced. Confirm briefly.'}
                        if result.get('others'):reply['also_silenced']=result['others'];reply['note']='The Echo silences every ringing alarm at once; these were silenced too. Confirm briefly.'
                        return reply
                    if result['status']!='not_ringing':raise ValueError('The Echo display did not confirm the alarm was silenced. Tap the alert or say stop again.')
                    if not any(t.device_id in device_ids(p) for t in manager.timers.values()):
                        return {'timers':[],'ringing':[],'status':'already_silenced','note':'That alarm had already been silenced on the Echo; nothing is running.'}
                    ringing=[]
                elif ringing:raise ValueError('The '+ringing[0]['name']+' timer has finished and its alarm is sounding; dismiss it instead')
                if op=='dismiss':
                    others=', '.join(t['name'] for t in self.ringing_timers(p))
                    running=len(self.timers(p))
                    raise ValueError(('No timer alarm is sounding on this Echo' if not others else f'No ringing timer matches; ringing: {others}')+(f'; {running} timer(s) are still running' if running else ''))
                timer=manager.timers.get(requested)
                if timer is None and not requested:
                    own=[t for t in manager.timers.values() if t.device_id in device_ids(p)]
                    matches=match_timers(args.get('name'),own,lambda t:t.name,set_for)
                    # "Add 30 seconds" arrives from the model as name "30 seconds", seconds 30: a name that is just the
                    # amount being added, and that no timer answers to, is the amount again and not a name.
                    if op=='add' and not matches and spoken_seconds(timer_words(args.get('name')))==int(args.get('seconds') or 60):matches=own
                    if not matches:raise ValueError(timer_mismatch(wanted,own))
                    if len(matches)>1:raise ValueError('Several timers match: '+describe_timers(matches)+'. '+SAY_AGAIN)
                    timer=matches[0]
                if timer is None or timer.device_id not in device_ids(p):raise ValueError('This timer does not belong to this Echo')
                if op=='cancel':await settle(manager.cancel_timer(timer.id))
                elif op=='pause':await settle(manager.pause_timer(timer.id))
                elif op=='resume':await settle(manager.unpause_timer(timer.id))
                elif op=='add':
                    # The amount asked for; a bare "add time" is a minute.
                    added=int(args.get('seconds') or 60)
                    await settle(manager.add_time(timer.id,added))
                    extra={'added_seconds':added,'note':'Say how much was added, in the words of this amount.'}
                else:raise ValueError('Unsupported timer operation')
            await self.publish(p,'timers')
            return {'timers':self.timers(p),'ringing':self.ringing_timers(p),'status':'completed',**extra}
        if action=='alarm':return await self.alarm(p,args,origin)
        raise ValueError('Unsupported action')

def set_for(timer):
    """The length a timer was started with. Adding time moves Home Assistant's created_seconds, so "the two minute
    timer" is told by the hours, minutes and seconds it was asked for, which never change."""
    asked=[getattr(timer,k,None) for k in ('start_hours','start_minutes','start_seconds')]
    if any(v is not None for v in asked):return (asked[0] or 0)*3600+(asked[1] or 0)*60+(asked[2] or 0)
    return getattr(timer,'created_seconds',None)

def describe_timers(timers):
    """Speakable list for the model: name and time left, e.g. "'Pasta' (4 min 10 s left), an unnamed timer (55 s left)"."""
    def left(seconds):
        minutes,secs=divmod(max(0,int(seconds or 0)),60)
        return f'{minutes} min {secs} s' if minutes else f'{secs} s'
    def one(t):
        name=(t.name or '').strip()
        label=f"'{name}'" if name and normalize_timer_name(name)!=normalize_timer_name('timer') else 'an unnamed timer'
        return f'{label} ({left(t.seconds_left)} left'+(', paused)' if not t.is_active else ')')
    return ', '.join(one(t) for t in timers)

# Nothing can hear an answer to a question (a reply needs the wake word, which starts a new conversation), so a
# request the tool cannot place is answered with what exists and how to say it again.
SAY_AGAIN='Do not ask a question. Tell the user which timers there are and that they can say the request again with one of those names.'

def timer_mismatch(wanted,own):
    """Tool error for a timer request that matched nothing. It names what does exist and the next step,
    so the model can act on the request (often a misheard name) or ask, without having to puzzle it out."""
    if not own:return 'No timer is running or ringing on this Echo'+(f' named {wanted}' if wanted else '')+'. Tell the user there is no timer.'
    if len(own)==1:
        return (f'No timer named {wanted}. The only timer on this Echo is {describe_timers(own)}. The name was probably misheard: '
                'if the request fits this timer, call echo_timer again with the same operation and no name; otherwise say there is no timer of that name and name this one. Do not ask a question.')
    return f'No timer named {wanted}. Timers on this Echo: {describe_timers(own)}. '+SAY_AGAIN

LENGTH_WORDS=re.compile(r'\b(seconds?|secs?|minutes?|mins?|hours?|hrs?)\b')
NO_LENGTH=('No length was heard for this timer, so none was started. Do not start one and do not ask a question. '
           'Tell the user to say how long, for example: set a five minute timer.')

def states_a_length(text):
    """Whether a request says how long: any unit of time ("five-minute", "half an hour", "90 seconds")."""
    return bool(LENGTH_WORDS.search(re.sub(r'[^a-z0-9]+',' ',(text or '').casefold())))

NOT_NOW_SAID='Nothing was done. That was a question or is meant for later, and this can only be done at once. Say so, or answer the question.'

def user_said():
    """The user's latest words in the conversation this tool call belongs to, or '' outside one.

    The small model drops qualifiers such as "US" from tool arguments ("1 US cup" arrives as from_unit "cup"), so a tool
    that must honour them reads the request itself. Home Assistant keeps the active chat log in a context variable.
    """
    try:
        from homeassistant.components.conversation.chat_log import current_chat_log
        log=current_chat_log.get()
        if log is None:return ''
        return next((c.content for c in reversed(log.content) if getattr(c,'role',None)=='user'),'') or ''
    except Exception:
        _LOGGER.debug('No chat log for this tool call',exc_info=True)
        return ''


def tool_result(data,error=False):
    """Home Assistant 2026.10+ expects an llm.ToolResult; older cores take the plain dict."""
    return llm.ToolResult(data=data,error=error) if hasattr(llm,'ToolResult') else data

# Words models use for ending a timer that the timer tool does not declare. cancel silences a ringing alarm first and
# otherwise cancels the running timer, so it is right for "stop" either way (Gemma 4 12B sent operation "stop").
TIMER_OPERATION_ALIASES={'stop':'cancel','end':'cancel','delete':'cancel','remove':'cancel','clear':'cancel'}
# Gemma 4 12B sometimes calls the operation "action" (2026-11-30: add with action=add was refused twice).
TIMER_ARGUMENT_ALIASES={'action':'operation','command':'operation','op':'operation','duration':'seconds'}

class ActionTool(llm.Tool):
    def __init__(self,runtime,p,name,description,schema,aliases=None,value_aliases=None):
        self.runtime,self.profile=runtime,p
        self.name,self.description,self.parameters=name,description,vol.Schema(schema)
        # Undeclared argument names models copy from similar tools, mapped onto the declared ones before validation.
        self.aliases=aliases or {}
        # Undeclared values a model uses for a declared argument ({'operation': {'stop': 'cancel'}}), mapped the same
        # way. Like the name aliases they are accepted, never advertised in the schema.
        self.value_aliases=value_aliases or {}
        # HA 2026.10+ wants every tool to name its integration (reported, then enforced in 2027.10).
        self.integration=DOMAIN
    def unalias(self,args):
        if not (self.aliases or self.value_aliases) or not isinstance(args,dict):return args
        args=dict(args)
        for alias,name in self.aliases.items():
            if alias in args:
                value=args.pop(alias)
                args.setdefault(name,value)  # the declared name wins when both are sent
        for name,mapping in self.value_aliases.items():
            value=args.get(name)
            if isinstance(value,str) and (key:=' '.join(value.lower().split())) in mapping:args[name]=mapping[key]
        return args
    async def async_call(self,hass,tool_input,llm_context):
        return tool_result(*await self.run(tool_input,llm_context))
    async def run(self,tool_input,llm_context):
        args=self.unalias(tool_input.tool_args)
        # Models send null for an optional argument they mean to leave out (the agent's schema marks optional
        # fields nullable). voluptuous rejects None for str/int/bool, so drop it as if omitted.
        if isinstance(args,dict):args={k:v for k,v in args.items() if v is not None}
        if self.name=='echo_lights' and isinstance(args,dict):
            # Some model calls include literal double quotes inside the JSON strings.
            # Unwrap one simple token only, then apply the original schema and target checks.
            for key,pattern in (('action',r'"(?:on|off)"'),('room',r'"[a-z0-9_]+"'),('brightness_pct',r'"[0-9]{1,3}"')):
                value=args.get(key)
                if isinstance(value,str) and re.fullmatch(pattern,value):
                    args[key]=value[1:-1]
        if self.name=='echo_convert' and isinstance(args,dict) and isinstance(args.get('value'),str):
            args['value']=part_number(args['value'])
        try:args=self.parameters(args)
        except vol.Invalid as err:
            # Field names only: the values are the household's words.
            _LOGGER.warning('%s was called with arguments it does not accept: %s',self.name,
                ', '.join(sorted({'.'.join(map(str,e.path)) or 'request' for e in getattr(err,'errors',[err])})))
            return {'error':'Invalid arguments: '+str(err),'retryable':False},True
        try:return await self.runtime.execute(self.profile,self.name.removeprefix('echo_'),args,llm_context.context,origin=getattr(llm_context,'device_id',None)),False
        except Offline as err:return {'error':str(err),'say':err.spoken,'retryable':False},True
        except (ValueError,KeyError) as err:return {'error':str(err),'retryable':False},True
        except Exception:
            _LOGGER.exception('Echo tool failed: %s',self.name)
            return {'error':'The requested action could not be completed. Do not claim success.','retryable':False},True

class GuideTool(llm.Tool):
    def __init__(self,original,runtime,p,appliances=()):
        self.original,self.runtime,self.profile,self.integration=original,runtime,p,DOMAIN
        self.appliances=appliances
        self.name,self.description,self.parameters='echo_guide',original.description,original.parameters
    async def async_call(self,hass,tool_input,llm_context):
        result=await self.original.async_call(hass,tool_input,llm_context)
        # HomeGuide may still answer with a plain dict; the wrapper reports it either way.
        data=getattr(result,'data',result)
        if self.profile:
            await self.runtime.publish(self.profile,'guide',{'appliance_id':tool_input.tool_args['appliance_id'],'question':tool_input.tool_args['query'],'guide':data})
        return tool_result(data,getattr(result,'error',False))

def tv_tool(runtime,p):
    return ActionTool(runtime,p,'echo_tv',
        'What a TV shows or plays: open an app or an input on it (YouTube, BBC iPlayer, Netflix, HDMI 1, the SHIELD), pause, play, up and down '
        'for its volume, mute, unmute. It turns the TV on first when needed. app is only for open. tv is the room of the TV when one was '
        'said. Only for a request about a TV, a film or a TV app, never for music. To turn a TV on or off use echo_power.',
        {vol.Required('action'):vol.In(tv.ACTIONS),vol.Optional('app'):str,vol.Optional('tv'):str})

def heating_tool(runtime,p):
    return ActionTool(runtime,p,'echo_heating',
        'Set the heating of this room, or of the room in room when one was said. temperature in degrees, or change for warmer (1) or '
        'cooler (-1) without a number. It cannot turn the heating on or off. Never for questions, and not for hot water.',
        {vol.Optional('temperature'):vol.All(vol.Coerce(float),vol.Range(min=1,max=40)),
         vol.Optional('change'):vol.All(vol.Coerce(float),vol.Range(min=-5,max=5)),vol.Optional('room'):str})

def recipe_tool(runtime,p):
    return ActionTool(runtime,p,'echo_recipe',
        'Only open or list saved recipes when the user explicitly asks for a recipe. For appliance questions use echo_guide. '
        'open needs name, only for a saved recipe. While cooking: read gives the whole '
        'recipe, for a question about it ("can I use butter instead", "what temperature"); amount needs name, the ingredient; step and servings need '
        'number; heat gives the oven or hob setting; overview, ingredients, method and notes turn to that page of it; repeat reads the step out; back returns from a linked recipe to the one it is for; timer starts one for the time in this step. list may have an ingredient in name. Answer with the message when there is one. For a new '
        'recipe idea use search_web.',
        {vol.Required('operation'):vol.In([o for o in RECIPE_OPERATIONS if o not in ('where','scroll')]),vol.Optional('name'):str,vol.Optional('number'):vol.All(vol.Coerce(float),vol.Range(min=0.25,max=200))})

class ExperienceAPI(llm.API):
    def __init__(self,hass,runtime):
        super().__init__(hass=hass,id=DOMAIN,name='Echo Experience')
        self.runtime=runtime
    async def async_get_api_instance(self,context):
        p=route_profile(self.runtime.profiles,device_id=context.device_id)
        if p and not p.get('screenless') and self.runtime.turns is not None:
            # Native turns are not described by any Voice Satellite chat event: follow this conversation's chat log.
            try:self.runtime.turns.track(p,match_identity(p,device_id=context.device_id))
            except Exception:_LOGGER.exception('Echo Experience could not follow this conversation')
        tools=[]
        for entry in self.hass.config_entries.async_entries('homeguide'):
            # Its server may be down or still starting. That costs the manuals only, never this Echo's own tools.
            if getattr(entry,'state',None) is not ConfigEntryState.LOADED:continue
            try:
                from custom_components.homeguide.api import HomeGuideAPI
                original=await HomeGuideAPI(self.hass,entry).async_get_api_instance(context)
                data=getattr(getattr(entry,'runtime_data',None),'data',None) or {}
                appliances=data.get('catalog',{}).get('appliances',())
                tools.extend(GuideTool(t,self.runtime,p,appliances) for t in original.tools)
            except Exception:_LOGGER.exception('HomeGuide tools are unavailable for this request')
        if p:
            speakers=', '.join(x['name'] for x in p['speakers'])
            tools.extend([
                ActionTool(self.runtime,p,'echo_timer','Manage native voice timers on THIS Echo only. Start a named timer with a duration in seconds; status lists running timers with remaining seconds plus any ringing (finished) alarms. Pause, resume or cancel a timer using its name (omit only if exactly one exists). add puts more time on a running timer: seconds is the amount to add (60 when the user gives no amount) and name is only for a timer the user named, never the amount; never start a new timer for "add 30 seconds". A finished timer whose alarm is sounding is no longer running: "stop", "stop the timer", "dismiss" or "cancel" while it rings means dismiss. cancel silences a ringing alarm first and otherwise cancels the running timer; dismiss only silences alarms. Never create or guess timer.* entities.',{vol.Required('operation'):vol.In(['start','status','pause','resume','cancel','dismiss','add']),vol.Optional('name'):str,vol.Optional('seconds'):vol.All(vol.Coerce(int),vol.Range(min=1,max=86400))},aliases=TIMER_ARGUMENT_ALIASES,value_aliases={'operation':TIMER_OPERATION_ALIASES}),
                ActionTool(self.runtime,p,'echo_alarm','Alarms at a time of day on THIS Echo ("set an alarm for 7 AM", "wake me at 6:30 tomorrow"). set needs time, and day if one was said; the days of a repeating alarm ("every weekday") are taken from the request itself. list says which alarms are set. cancel removes one, by its time if several are set, or all of them. skip leaves out one day of a repeating alarm ("I have Tuesday off, so no alarm that day"): day is that day. move changes an alarm to new_time (time is the alarm meant, if one was said). snooze lets the alarm that just rang ring again after minutes. A room named in the request is understood. For a length of time ("in 20 minutes") use echo_timer. Answer with the message in the result.',{vol.Required('operation'):vol.In(['set','list','cancel','skip','move','snooze']),vol.Optional('time',description='24 hour clock, HH:MM'):str,vol.Optional('day',description='today, tomorrow, a weekday, or YYYY-MM-DD. Leave out if none was said.'):str,vol.Optional('new_time',description='for move: 24 hour clock, HH:MM'):str,vol.Optional('minutes',description='for snooze'):vol.All(vol.Coerce(int),vol.Range(min=1,max=120))},aliases={'action':'operation','command':'operation','op':'operation','date':'day'},value_aliases={'operation':{'start':'set','create':'set','add':'set','status':'list','stop':'cancel','delete':'cancel','remove':'cancel','dismiss':'cancel'}}),
                ActionTool(self.runtime,p,'echo_weather','Get the forecast for THIS home and display it on THIS Echo. Use for weather, wind and rain questions, also about outside, that name no other place: it knows no other town, city or country, so for one of those use search_web and never give this forecast as the answer. Choose today, tomorrow, next_hours (12 hours), or week.',{vol.Optional('period',default='today'):vol.In(['today','tomorrow','next_hours','week'])}),
                ActionTool(self.runtime,p,'echo_convert','Calculate a unit conversion exactly and display the result. Arguments: value (the number to convert), from_unit and to_unit. Use for temperatures, weights (including stone), volumes (including teaspoons, tablespoons and gallons), speeds (mph, km/h) and length/distance (millimetres, centimetres, metres, kilometres, inches, feet, yards, miles). Both singular and plural unit names are accepted. Plain cups, pints, fluid ounces, quarts and gallons are taken as metric cup, UK pint, UK fl oz, UK quart and UK gallon unless a standard is stated; the note in the result says which, so say it. Never assume ingredient density.',{vol.Required('value'):vol.Coerce(float),vol.Required('from_unit'):str,vol.Required('to_unit'):str},aliases={'amount':'value'}),
                ActionTool(self.runtime,p,'echo_music','Play music/radio or control playback on this Echo. Default is its selected music speaker. Optional speaker must be one of: '+speakers+'. Always set media_type for play/search: track for a song, album for an album, artist only when query is the band/artist name. The artist field is a separate filter; naming a performer does not make a song an artist request. Put only the title in query and the performer in artist. For album requests use query for the album title and omit the album field; album is only a filter for a track. Only set version if the user explicitly requests one. Standard studio releases are preferred automatically; do not ask about remasters or editions before calling this tool. Search resolves a title without playing. Play resolves tracks/artists/albums/playlists before queuing. For "shuffle my X playlist" use action play, media_type playlist, query X, shuffle true. For someone\'s top, best or most popular songs use media_type artist, query X. "Play songs by X", "play some X", "play music by X" and "shuffle songs by X" are artist requests: media_type artist, query X. Every play sets shuffle: artists shuffle by default, songs/albums/playlists play in order; pass shuffle true or false only when the user says so (e.g. "shuffle the album Y" is play, album, shuffle true). For "shuffle this", "shuffle on" or "stop shuffling" use action shuffle with shuffle true/false and no query. This controls the current queue. Report shuffle only from the returned shuffle field. Pause/resume/next/previous/stop/shuffle act on whatever is currently playing on this Echo speaker, including music started from the Sonos app. If status is needs_clarification or not_found, ask a short question using the result; nothing has played. Never guess a URI. For louder or quieter with no number said ("turn it up", "turn the music down", "louder", "a bit quieter") use action volume_up or volume_down with no volume: each call moves one step; for "a lot louder" or "much quieter" pass steps 3. Use action volume, 0–100, only when the user says a number; the number is a percentage as said ("volume 5" is 5). "Full volume" or "max" is volume 100 and "right down" is volume 0; the integration limits the level and the result says what was set. "Mute" means pause and "unmute" means resume.',{vol.Required('action'):vol.In(['play','search','pause','resume','next','previous','stop','volume','volume_up','volume_down','shuffle']),vol.Optional('shuffle'):bool,vol.Optional('query'):str,vol.Optional('media_type'):vol.In(['track','artist','album','playlist','radio','podcast']),vol.Optional('artist'):str,vol.Optional('album'):str,vol.Optional('version'):str,vol.Optional('speaker'):str,vol.Optional('volume'):vol.All(vol.Coerce(float),vol.Range(min=0,max=100)),vol.Optional('steps'):vol.All(vol.Coerce(int),vol.Range(min=1,max=3))},value_aliases={'action':{'skip':'next'}}),
            ])
            if not p['music_player']:
                tools=[t for t in tools if t.name!='echo_music']
            trial=p.get('area_id') in self.runtime.assist_areas
            if trial:
                for tool in tools:
                    if tool.name=='echo_music':
                        tool.description+=' For the latest album by an artist use media_type album, query latest and artist. Preserve release qualifiers.'
            if trial:
                tools.append(ActionTool(self.runtime,p,'echo_power',
                    'Use for on/off requests by Assist name or alias for any TV or light. No arguments. Never for questions.',{}))
            elif self.runtime.televisions or self.runtime.christmas_light:
                tools.append(ActionTool(self.runtime,p,'echo_power',
                    'Turn a TV or Christmas lights (Xmas lights, Christmas tree lights, Xmas tree lights) on or off. '
                    'Use for local and named TVs. The spoken request supplies the action and target. No arguments. Never for questions.',{}))
            if self.runtime.televisions:tools.append(tv_tool(self.runtime,p))
            if (cookbook:=getattr(self.runtime,'cookbook',None)) and cookbook.offered():tools.append(recipe_tool(self.runtime,p))
            try:heated=bool(heating.zones(self.hass,async_should_expose))
            except Exception:  # costs the heating only, never this Echo's other tools
                _LOGGER.debug('Could not look for heating',exc_info=True)
                heated=False
            if heated:tools.append(heating_tool(self.runtime,p))
            if p.get('screenless') or p.get('room_light') or p.get('voice_output'):
                schema={vol.Required('action'):vol.In(['on','off']),vol.Optional('brightness_pct'):vol.All(vol.Coerce(int),vol.Range(min=0,max=100))}
                description='Control the lights here for on, off or brightness. Never use for questions. Omit room for local commands.'
                if self.runtime.lighting_rules:
                    rooms=list(self.runtime.lighting_rules)
                    schema[vol.Optional('room')]=vol.In(rooms)
                    description+=' For an explicitly named room in this list use its room ID: '+', '.join(rooms)+'.'
                if trial:description+=' Includes individual exposed light names and area aliases. Omit room for an alias.'
                tools.append(ActionTool(self.runtime,p,'echo_lights',description,schema))
            if not p.get('screenless'):
                tools.append(ActionTool(self.runtime,p,'echo_show','Open a view on THIS Echo when asked to show the home screen, timers, music, weather, guides or home controls.',{vol.Required('view'):vol.In(VIEWS)}))
        elif getattr(context,'agent_id',None) in VOICE_AGENTS and context.device_id:
            # Direct fallback on an input Dot keeps timers and screen tools with the Show.
            room=self.runtime.profile_for_input(context.device_id)
            if self.runtime.relay_control(room,context.device_id):
                tools.extend([
                    ActionTool(self.runtime,room,'echo_power','Switch a TV or light on or off by Assist name or room. No arguments.',{}),
                    ActionTool(self.runtime,room,'echo_lights','Set light power or brightness in this or a named room.',{
                        vol.Required('action'):vol.In(['on','off']),
                        vol.Optional('brightness_pct'):vol.All(vol.Coerce(int),vol.Range(min=0,max=100)),
                        vol.Optional('room'):vol.In(list(self.runtime.lighting_rules))}),
                    *([tv_tool(self.runtime,room)] if self.runtime.televisions else ()),
                ])
        return llm.APIInstance(api=self,api_prompt='Use Echo tools for this satellite\'s weather, music and conversions. Use echo_timer for timers and native Assist intents for home commands. A finished timer whose alarm is sounding is listed under ringing, not timers: for stop, dismiss, silence or cancel while it rings use echo_timer operation cancel or dismiss (naming it if given) and confirm only when the result status is dismissed. Use echo_guide for appliance instructions. Never substitute guessed manual instructions or forecast data.',llm_context=context,tools=tools)

def access(hass,connection,slug,policy):
    runtime=hass.data.get(DOMAIN)
    p=runtime.profile(slug) if runtime else None
    if not p:raise ValueError('Unknown Echo profile')
    permitted=connection.user.permissions.check_entity
    if not satellites(p) or not any(permitted(s,policy) for s in satellites(p)):raise ValueError('Access denied')
    if any(not permitted(i['satellite'],policy) for i in p.get('listeners',())):raise ValueError('Access denied')
    if p.get('listeners') and not p.get('display_only') and not permitted(p['satellite'],policy):raise ValueError('Access denied')
    return runtime,p

@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required('type'):'echo_experience/resolve',vol.Required('device'):str,
    vol.Required('text'):vol.All(str,vol.Length(min=1,max=300)),vol.Optional('lookup',default=False):bool})
@callback
def ws_resolve(hass,connection,msg):
    """Preview a name or power command without executing services or writing state."""
    try:
        runtime,p=access(hass,connection,msg['device'],POLICY_READ)
        origin=next(iter(device_ids(p)),None)
        route=runtime.assist_route(p,origin,msg['text'],lookup=msg['lookup'])
        if not connection.user.permissions.check_entity(route.entity,POLICY_READ):
            raise ValueError('Access denied')
        connection.send_result(msg['id'],{'entity_id':route.entity,'area':route.area,'action':route.action,
            'matched_by':route.via,'override':route.override})
    except ValueError as err:connection.send_error(msg['id'],'echo_error',str(err))

@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required('type'):'echo_experience/kitchen_nlu',vol.Optional('device',default='echo_show_8'):str,vol.Optional('limit',default=50):vol.All(int,vol.Range(min=1,max=256))})
@callback
def ws_kitchen_nlu(hass,connection,msg):
    """Return the pilot's timing history only to an administrator."""
    try:
        runtime,profile=access(hass,connection,msg.get('device','echo_show_8'),POLICY_READ)
        pilot=runtime.pilot_for(profile)
        if not pilot:raise ValueError('Room NLU unavailable')
        connection.send_result(msg['id'],{**pilot.status(),'recent':pilot.telemetry.recent(msg['limit'])})
    except ValueError as err:connection.send_error(msg['id'],'echo_error',str(err))

@websocket_api.websocket_command({vol.Required('type'):'echo_experience/state',vol.Required('device'):str,vol.Optional('forecast',default=False):bool})
@websocket_api.async_response
async def ws_state(hass,connection,msg):
    try:
        runtime,p=access(hass,connection,msg['device'],POLICY_READ)
        if msg['forecast']:await runtime.forecast(p)
        runtime,p=access(hass,connection,msg['device'],POLICY_READ)
        connection.send_result(msg['id'],runtime.snapshot(p))
    except Exception as err:connection.send_error(msg['id'],'echo_error',str(err))

@websocket_api.websocket_command({vol.Required('type'):'echo_experience/subscribe',vol.Required('device'):str})
@websocket_api.async_response
async def ws_subscribe(hass,connection,msg):
    try:runtime,p=access(hass,connection,msg['device'],POLICY_READ)
    except ValueError as err:
        connection.send_error(msg['id'],'echo_error',str(err));return
    @callback
    def event(ev):
        if ev.data.get('device')!=p['id']:return
        try:access(hass,connection,p['id'],POLICY_READ)
        except ValueError:
            connection.send_event(msg['id'],{'device':p['id'],'revoked':True})
            return
        connection.send_event(msg['id'],dict(ev.data))
    connection.subscriptions[msg['id']]=hass.bus.async_listen(EVENT,event)
    connection.send_result(msg['id'])

@websocket_api.websocket_command({vol.Required('type'):'echo_experience/action',vol.Required('device'):str,vol.Required('action'):vol.In(['weather','music','convert','show','timer','lighting_hold','recipe']),vol.Optional('args',default={}):dict})
@websocket_api.async_response
async def ws_action(hass,connection,msg):
    try:
        runtime,p=access(hass,connection,msg['device'],POLICY_CONTROL)
        if msg['action']=='lighting_hold' and runtime.holds:
            args=msg['args']
            minutes=args.get('minutes')
            op=args.get('operation')
            if minutes is not None and (type(minutes)!=int or not 1<=minutes<=525600):
                raise ValueError('Enter a positive number of minutes.')
            end=minutes*60 if minutes else None
            if end and op in ('on','off'):end+=time.time()
            result={'message':await runtime.holds.run(args['room'],op,end,connection.context(msg))}
        elif msg['action']=='timer' and msg['args'].get('operation')=='dismissed':result=runtime.display_report(p,msg['args'])
        else:result=await runtime.execute(p,msg['action'],msg['args'],connection.context(msg))
        connection.send_result(msg['id'],result)
    except Exception as err:
        connection.send_error(msg['id'],'echo_error',str(err))
