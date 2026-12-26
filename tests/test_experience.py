import asyncio
import json
import copy
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import llm
import voluptuous as vol
import time
import unittest

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('custom_components.echo_experience',ROOT/'custom_components/echo_experience/__init__.py',submodule_search_locations=[str(ROOT/'custom_components/echo_experience')])
module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
from custom_components.echo_experience.core import convert, part_number,route_profile,validate_profiles,normalize_timer_name,apply_profile_options,MUSIC_STYLES,DEFAULT_MUSIC_STYLE
from custom_components.echo_experience import Experience, TIMER_DATA

def profiles():
 return [{'id':name,'name':name,'satellite':'assist_satellite.'+name,'device_id':'device-'+name,'music_player':'media_player.'+name,'weather':'weather.home','dashboard':'echo-home/'+name} for name in ['kitchen','bedroom']]

class CoreTest(unittest.TestCase):
 def test_profiles_are_independent(self):
  p=validate_profiles({'devices':profiles()})['devices']
  self.assertEqual(route_profile(p,device_id='device-bedroom')['id'],'bedroom')
  self.assertIsNone(route_profile(p,device_id='unknown'))
  self.assertIsNone(route_profile(p))
  self.assertIsNone(route_profile(p,device_id='device-bedroom',satellite='assist_satellite.kitchen'))
 def test_music_style_defaults_and_is_independent_per_profile(self):
  self.assertEqual(MUSIC_STYLES,('wash','colour','bleed'));self.assertEqual(DEFAULT_MUSIC_STYLE,'wash')
  for options in [{},None,{'music_styles':'bleed'},{'music_styles':None}]:
   with self.subTest(options=options):
    p=apply_profile_options(validate_profiles({'devices':profiles()})['devices'],options)
    self.assertEqual([x['music_style'] for x in p],['wash','wash'])
  p=apply_profile_options(validate_profiles({'devices':profiles()})['devices'],{'manage_dashboard':False,'music_styles':{'bedroom':'bleed','kitchen':'neon','gone':'colour'}})
  self.assertEqual({x['id']:x['music_style'] for x in p},{'kitchen':'wash','bedroom':'bleed'},'invalid falls back; unknown ids ignored')
  p=apply_profile_options(validate_profiles({'devices':profiles()})['devices'],{'music_styles':{'kitchen':'colour'}})
  self.assertEqual({x['id']:x['music_style'] for x in p},{'kitchen':'colour','bedroom':'wash'})
 def test_timer_name_suffix(self):
  self.assertEqual(normalize_timer_name(' Check Timer '),normalize_timer_name('check'))
  self.assertNotEqual(normalize_timer_name('tea'),normalize_timer_name('steak'))
 def test_duplicate_device_rejected(self):
  p=profiles();p[1]['device_id']=p[0]['device_id']
  with self.assertRaises(ValueError):validate_profiles({'devices':p})
 def test_conversions(self):
  self.assertAlmostEqual(convert(70,'kilograms','stone')['result'],11.0231,places=4)
  self.assertEqual(convert(2,'tablespoons','ml')['result'],30)
  self.assertNotIn('note',convert(2,'tablespoons','ml'))
  self.assertAlmostEqual(convert(1,'tablespoon','ml',said='an American tablespoon in ml')['result'],14.7868,places=4)
  self.assertAlmostEqual(convert(1,'gallon','litres')['result'],4.54609)
  self.assertIn('uk gallon',convert(1,'gallon','litres')['note'])
  self.assertAlmostEqual(convert(1,'gallon','litres',said='How many litres in a US gallon')['result'],3.785411784)
  self.assertAlmostEqual(convert(60,'miles per hour','kph')['result'],96.56064)
  self.assertEqual([part_number(x) for x in ('3/4','1 1/2','"70"','2.5','x/2')],[.75,1.5,'70','2.5','x/2'])
  self.assertAlmostEqual(convert(350,'fahrenheit','celsius')['result'],176.6666667,places=5)
  self.assertEqual(convert(.5,'l','ml')['result'],500)
  self.assertAlmostEqual(convert(250,'g','oz')['result'],8.81849,places=4)
  self.assertNotEqual(convert(1,'uk pint','ml')['result'],convert(1,'us pint','ml')['result'])
 def test_distance_voice_aliases(self):
  self.assertAlmostEqual(convert(5.5,'km','mile')['result'],3.4175415573,places=9)
  for a,b in [('millimetre','millimeters'),('centimetre','centimeters'),('metre','meters'),('kilometre','kilometers'),('inch','inches'),('foot','feet'),('yard','yards'),('mile','miles')]:
   with self.subTest(unit=a):self.assertEqual(convert(1,a,b)['result'],1)
  self.assertEqual(convert(1,' Metre ','cm')['result'],100)
  self.assertAlmostEqual(convert(1,'us_cup','ml')['result'],236.5882365)
 def test_unstated_cup_pint_fluid_ounce_use_uk_measures_and_say_so(self):
  for unit,wanted,standard in [('cups',500,'metric cup'),('pint',1136.5225,'uk pint'),('fluid_ounce',56.826125,'uk fl oz')]:
   with self.subTest(unit=unit):
    out=convert(2,unit,'ml')
    self.assertAlmostEqual(out['result'],wanted)
    self.assertEqual(out['from_unit'],standard)
    self.assertIn(standard,out['note'])
  # The model drops "US" from the unit; the user's own words still pick the US measure, and the note says so.
  for said,unit,wanted in [('Convert 1 US cup to millilitres.','cup',236.5882365),('How many millilitres in an American pint?','pint',473.176473),('4 U.S. fluid ounces in ml','fluid ounces',118.29411825)]:
   with self.subTest(said=said):
    out=convert(1 if 'fluid' not in unit else 4,unit,'ml',said=said)
    self.assertAlmostEqual(out['result'],wanted)
    self.assertIn('us ',out['note'])
  # Lower-case "us" is the pronoun, not the country.
  self.assertEqual(convert(1,'cup','ml',said='Tell us how many millilitres in a cup')['result'],250)
  # A stated standard needs no note; a "UK cup" is the metric cup British recipes use.
  self.assertNotIn('note',convert(1,'us pint','ml'))
  self.assertEqual(convert(2,'uk cup','ml')['result'],500)
  self.assertAlmostEqual(convert(4,'us fluid ounces','ml')['result'],118.29411825)
 def test_unknown_unit_error_identifies_missing_unit(self):
  with self.assertRaisesRegex(ValueError,'Unsupported or ambiguous unit: furlong'):
   convert(1,'furlong','mile')
 def test_ambiguous_unsafe_conversions(self):
  for args in [(1,'cup','g'),(1,'ml','g'),(float('nan'),'g','oz'),(-274,'c','f')]:
   with self.assertRaises(ValueError):convert(*args)

class RuntimeTest(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.profiles=validate_profiles({'devices':profiles()})['devices']
  self.hass=NS(data={},states=NS(get=Mock(return_value=NS(state='idle',attributes={})),is_state=Mock(return_value=False)),bus=NS(async_fire=Mock()),services=NS(async_call=AsyncMock()))
  self.runtime=Experience(self.hass,{'devices':self.profiles})
 async def test_display_event_is_scoped(self):
  await self.runtime.publish(self.profiles[1],'answer',{'equation':'2+2=4'},wake=False)
  self.assertNotIn('kitchen',self.runtime.results)
  self.assertEqual(self.hass.bus.async_fire.call_args.args[1]['device'],'bedroom')
 async def test_foreign_timer_cannot_be_cancelled(self):
  manager=NS(timers={'timer-bedroom':NS(device_id='device-bedroom')},cancel_timer=Mock())
  self.hass.data[TIMER_DATA]=manager
  with self.assertRaises(ValueError):await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel','timer_id':'timer-bedroom'})
  manager.cancel_timer.assert_not_called()
 async def test_timer_snapshot_uses_actual_paused_state(self):
  def timer(dev,active,sec):return NS(id=dev,name='Pasta',device_id=dev,seconds_left=sec,created_seconds=600,is_active=active)
  self.hass.data[TIMER_DATA]=NS(timers={'a':timer('device-kitchen',False,417),'b':timer('device-bedroom',True,10)})
  result=self.runtime.timers(self.profiles[0])
  self.assertEqual(len(result),1);self.assertEqual(result[0]['seconds_left'],417);self.assertFalse(result[0]['is_active'])
 async def test_timer_duration_uses_service_units_and_checks_creation(self):
  manager=NS(timers={})
  self.hass.data[TIMER_DATA]=manager
  with self.assertRaisesRegex(ValueError,'did not create'):
   await self.runtime.execute(self.profiles[0],'timer',{'operation':'start','name':'Pasta','seconds':3723})
  data=self.hass.services.async_call.call_args.args[2]
  self.assertEqual((data['hours'],data['minutes'],data['seconds']),(1,2,3))
 async def test_namespaced_tool_keeps_guide_view(self):
  import time
  self.runtime.results['kitchen']={'view':'guide','payload':{'appliance_id':'microwave'},'timestamp':time.time()}
  self.runtime.chat(NS(data={'entity_id':'assist_satellite.kitchen','tts_text':'Verified answer','tool_calls':[{'name':'echo-experience__query_home_documents'}]}))
  self.assertEqual(self.runtime.results['kitchen']['view'],'guide')
  self.assertEqual(self.runtime.results['kitchen']['payload']['speech'],'Verified answer')
 async def test_music_speaker_whitelist(self):
  with self.assertRaises(ValueError):await self.runtime.music(self.profiles[0],{'action':'pause','speaker':'media_player.bedroom'})
  self.hass.services.async_call.assert_not_called()
 async def test_foreign_chat_ignored(self):
  self.runtime.chat(NS(data={'entity_id':'assist_satellite.unknown','tts_text':'hello'}))
  self.hass.bus.async_fire.assert_not_called()
 async def test_conversion_event_does_not_leak(self):
  await self.runtime.execute(self.profiles[0],'convert',{'value':1,'from_unit':'kg','to_unit':'g'})
  self.assertNotIn('bedroom',self.runtime.results)
  self.assertEqual(self.runtime.results['kitchen']['payload']['result'],1000)
 def finish(self,name='Pasta',timer_id='t1',device='kitchen'):
  # Core pops the timer from manager.timers before Voice Satellite fires its FINISHED bus event.
  self.hass.data.setdefault(TIMER_DATA,NS(timers={},cancel_timer=Mock()))
  self.runtime.timer_event(NS(data={'entity_id':'assist_satellite.'+device,'event_type':'finished','timer_id':timer_id,'name':name,'total_seconds':60,'seconds_left':0,'is_active':True}))
 def report(self,dismissed,present=True,profile=0):
  # Stand in for the Echo's dashboard: answer the dismissal request once it appears on the event bus.
  async def answer():
   for _ in range(50):
    await asyncio.sleep(0)
    requests=[c.args[1]['dismiss']['request'] for c in self.hass.bus.async_fire.call_args_list if 'dismiss' in c.args[1]]
    if requests:
     self.runtime.display_report(self.profiles[profile],{'operation':'dismissed','request':requests[-1],'present':present,'dismissed':dismissed});return
   raise AssertionError('no dismissal request was published')
  self.reporter=asyncio.ensure_future(answer())
 async def test_finished_timer_is_tracked_as_ringing_per_echo(self):
  self.finish()
  self.assertEqual([t['name'] for t in self.runtime.ringing_timers(self.profiles[0])],['Pasta'])
  self.assertEqual(self.runtime.ringing_timers(self.profiles[1]),[])
  self.assertEqual(self.hass.bus.async_fire.call_args.args[1]['ringing'][0]['id'],'t1')
  status=await self.runtime.execute(self.profiles[0],'timer',{'operation':'status'})
  self.assertEqual(status['ringing'][0]['name'],'Pasta');self.assertEqual(status['timers'],[])
 async def test_cancel_while_ringing_dismisses_via_display(self):
  self.finish();self.report(dismissed=True)
  result=await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel','name':'pasta timer'})
  self.assertEqual(result['status'],'dismissed');self.assertEqual(result['dismissed'],['Pasta'])
  self.assertEqual(self.runtime.ringing_timers(self.profiles[0]),[])
  self.hass.data[TIMER_DATA].cancel_timer.assert_not_called()
  self.assertEqual(self.hass.bus.async_fire.call_args_list[1].args[1]['dismiss']['timers'],[{'id':'t1','name':'Pasta'}])
 async def test_bare_dismiss_without_name_covers_all_ringing_on_this_echo_only(self):
  self.finish('Pasta','t1');self.finish('Eggs','t2');self.finish('Bedroom','t3',device='bedroom');self.report(dismissed=True)
  result=await self.runtime.execute(self.profiles[0],'timer',{'operation':'dismiss'})
  self.assertEqual(sorted(result['dismissed']),['Eggs','Pasta'])
  self.assertEqual([t['name'] for t in self.runtime.ringing_timers(self.profiles[1])],['Bedroom'])
 async def test_unconfirmed_dismissal_is_reported_not_claimed(self):
  self.runtime.dismiss_timeout=0.05
  self.finish()
  with self.assertRaisesRegex(ValueError,'did not confirm'):await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel'})
  self.assertEqual([t['id'] for t in self.runtime.ringing_timers(self.profiles[0])],['t1'])
  self.assertEqual(self.runtime.dismissals,{})
 async def test_unknown_display_state_is_unconfirmed_not_silenced(self):
  # Voice Satellite 2026.9.10 renders native Kiosk alerts with no DOM element; a card that cannot ask the session must not guess.
  self.finish()
  async def answer():
   for _ in range(50):
    await asyncio.sleep(0)
    requests=[c.args[1]['dismiss']['request'] for c in self.hass.bus.async_fire.call_args_list if 'dismiss' in c.args[1]]
    if requests:
     self.runtime.display_report(self.profiles[0],{'operation':'dismissed','request':requests[-1],'timers':[],'present':False,'dismissed':False,'unknown':True});return
  asyncio.ensure_future(answer())
  with self.assertRaisesRegex(ValueError,'did not confirm'):await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel'})
  self.assertEqual([t['id'] for t in self.runtime.ringing_timers(self.profiles[0])],['t1'],'ringing state kept until a real answer')
 async def test_alert_already_gone_clears_ringing_state(self):
  self.finish();self.report(dismissed=False,present=False)
  result=await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel'})
  self.assertEqual(result['status'],'already_silenced');self.assertEqual(self.runtime.ringing_timers(self.profiles[0]),[])
 async def test_device_side_silence_report_clears_only_listed_ringing(self):
  self.finish('Pasta','t1');self.finish('Eggs','t2')
  self.runtime.display_report(self.profiles[0],{'operation':'dismissed','timers':['t1'],'present':False,'dismissed':False})
  self.assertEqual([t['id'] for t in self.runtime.ringing_timers(self.profiles[0])],['t2'])
  self.assertEqual([t['id'] for t in self.hass.bus.async_fire.call_args.args[1]['ringing']],['t2'])
  fired=self.hass.bus.async_fire.call_count
  self.runtime.display_report(self.profiles[0],{'operation':'dismissed','timers':['t1'],'present':False,'dismissed':False})
  self.assertEqual(self.hass.bus.async_fire.call_count,fired,'an already-forgotten id changes nothing')
 async def test_cross_profile_and_unknown_tokens_are_ignored(self):
  self.runtime.dismiss_timeout=0.05
  self.finish();self.report(dismissed=True,profile=1)
  with self.assertRaisesRegex(ValueError,'did not confirm'):await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel'})
  self.assertEqual([t['id'] for t in self.runtime.ringing_timers(self.profiles[0])],['t1'],'the bedroom card cannot confirm a kitchen dismissal')
  self.assertEqual(self.runtime.display_report(self.profiles[0],{'operation':'dismissed','request':'nope','present':False,'dismissed':True}),{'status':'ignored'})
  self.assertEqual([t['id'] for t in self.runtime.ringing_timers(self.profiles[0])],['t1'])
 async def test_acknowledgment_clears_only_requested_ids(self):
  self.finish('Pasta','t1')
  async def answer():
   for _ in range(50):
    await asyncio.sleep(0)
    requests=[c.args[1]['dismiss'] for c in self.hass.bus.async_fire.call_args_list if 'dismiss' in c.args[1]]
    if requests:
     self.finish('Eggs','t2')  # finished after the request went out
     self.assertEqual([t['id'] for t in requests[-1]['timers']],['t1'])
     self.runtime.display_report(self.profiles[0],{'operation':'dismissed','request':requests[-1]['request'],'timers':['t1'],'present':True,'dismissed':True});return
   raise AssertionError('no dismissal request was published')
  reporter=asyncio.ensure_future(answer())
  result=await self.runtime.execute(self.profiles[0],'timer',{'operation':'dismiss'})
  await reporter
  self.assertEqual(result['dismissed'],['Pasta'])
  self.assertEqual([t['id'] for t in self.runtime.ringing_timers(self.profiles[0])],['t2'])
 async def test_dismissed_is_not_an_llm_operation(self):
  self.finish()
  with self.assertRaisesRegex(ValueError,'Unsupported timer operation'):await self.runtime.execute(self.profiles[0],'timer',{'operation':'dismissed','present':False,'dismissed':True})
  tool=next(t for t in await self.tools() if t.name=='echo_timer')
  result=await tool.async_call(self.hass,NS(tool_name='echo_timer',tool_args={'operation':'dismissed','present':False,'dismissed':True}),NS(context=None))
  self.assertIsInstance(result,llm.ToolResult);self.assertTrue(result.error)
  self.assertIn('Invalid arguments',result.data['error']);self.assertFalse(result.data['retryable'])
  result=await tool.async_call(self.hass,NS(tool_name='echo_timer',tool_args={'operation':'start','seconds':'soon'}),NS(context=None))
  self.assertIn('Invalid arguments',result.data['error']);self.hass.services.async_call.assert_not_called()
  self.assertEqual([t['id'] for t in self.runtime.ringing_timers(self.profiles[0])],['t1'])
 async def test_null_optional_arguments_count_as_omitted(self):
  running=NS(id='r1',name='Timer',device_id='device-kitchen',seconds_left=100,created_seconds=120,is_active=True)
  self.hass.data[TIMER_DATA]=NS(timers={'r1':running},cancel_timer=Mock())
  tool=next(t for t in await self.tools() if t.name=='echo_timer')
  result=await tool.async_call(self.hass,NS(tool_name='echo_timer',tool_args={'operation':'cancel','name':None,'seconds':None}),NS(context=None,device_id=None))
  self.assertFalse(result.error,result.data)
  self.assertEqual(result.data['status'],'completed')
  self.hass.data[TIMER_DATA].cancel_timer.assert_called_once_with('r1')
  result=await tool.async_call(self.hass,NS(tool_name='echo_timer',tool_args={'operation':None}),NS(context=None,device_id=None))
  self.assertIn('Invalid arguments',result.data['error'],'a required argument sent as null is still missing')
 async def test_stop_and_other_ending_words_cancel_a_timer(self):
  # Gemma 4 12B sent operation "stop", which the tool rejected, then "dismiss" (alarms only), and gave up.
  tool=next(t for t in await self.tools() if t.name=='echo_timer')
  for word in ['stop','Stop','end','delete','remove','clear']:
   with self.subTest(word=word):
    running=NS(id='r1',name='Timer',device_id='device-kitchen',seconds_left=100,created_seconds=120,is_active=True)
    self.hass.data[TIMER_DATA]=NS(timers={'r1':running},cancel_timer=Mock())
    result=await tool.async_call(self.hass,NS(tool_name='echo_timer',tool_args={'operation':word,'name':None}),NS(context=None,device_id=None))
    self.assertFalse(result.error,result.data)
    self.hass.data[TIMER_DATA].cancel_timer.assert_called_once_with('r1')
  self.assertNotIn('stop',str(tool.parameters.schema),'the alias is accepted, never advertised')
  self.hass.data[TIMER_DATA]=NS(timers={},cancel_timer=Mock())
  self.finish();self.report(dismissed=True)
  result=await tool.async_call(self.hass,NS(tool_name='echo_timer',tool_args={'operation':'stop'}),NS(context=None,device_id=None))
  self.assertFalse(result.error,result.data)
  self.assertEqual([t['id'] for t in self.runtime.ringing_timers(self.profiles[0])],[],'stop while it rings silences the alarm')
 async def test_the_operation_may_arrive_under_another_argument_name(self):
  # Seen live 2026-11-30: echo_timer({"action": "add", "name": "two minute timer", "seconds": 30}) was refused twice.
  tool=next(t for t in await self.tools() if t.name=='echo_timer')
  running=NS(id='r1',name='Timer',device_id='device-kitchen',seconds_left=100,created_seconds=120,start_hours=0,start_minutes=2,start_seconds=0,is_active=True)
  self.hass.data[TIMER_DATA]=NS(timers={'r1':running},add_time=Mock())
  result=await tool.async_call(self.hass,NS(tool_name='echo_timer',tool_args={'action':'add','name':'two minute timer','seconds':30}),NS(context=None,device_id=None))
  self.assertFalse(result.error,result.data)
  self.hass.data[TIMER_DATA].add_time.assert_called_once_with('r1',30)
  self.assertNotIn('action',str(tool.parameters.schema),'the alias is accepted, never advertised')
 async def test_tools_name_their_integration(self):
  self.assertEqual({t.integration for t in await self.tools()},{'echo_experience'})
 async def test_guide_tool_wraps_a_plain_dict_answer(self):
  original=NS(description='Guide',parameters=vol.Schema({}),async_call=AsyncMock(return_value={'answer':'Descale monthly'}))
  self.runtime.publish=AsyncMock()
  result=await module.GuideTool(original,self.runtime,self.profiles[0]).async_call(self.hass,NS(tool_args={'appliance_id':'kettle','query':'descale?'}),None)
  self.assertEqual((result.data,result.error),({'answer':'Descale monthly'},False))
  self.assertEqual(self.runtime.publish.call_args.args[2]['guide'],{'answer':'Descale monthly'})
 async def tools(self):
  self.hass.config_entries=NS(async_entries=Mock(return_value=[]))
  api=module.ExperienceAPI(self.hass,self.runtime)
  return (await api.async_get_api_instance(NS(device_id='device-kitchen'))).tools
 async def test_service_requires_control_of_the_target_satellite(self):
  allowed=NS(permissions=NS(check_entity=Mock(return_value=True)));denied=NS(permissions=NS(check_entity=Mock(return_value=False)))
  self.hass.auth=NS(async_get_user=AsyncMock(return_value=denied))
  with self.assertRaises(Unauthorized):
   await module.dismiss_timer_service(self.hass,self.runtime,NS(data={'device_id':'device-kitchen'},context=NS(user_id='u1')))
  denied.permissions.check_entity.assert_called_once_with('assist_satellite.kitchen',module.POLICY_CONTROL)
  self.hass.auth.async_get_user.return_value=allowed
  self.assertEqual(await module.dismiss_timer_service(self.hass,self.runtime,NS(data={'device_id':'device-kitchen'},context=NS(user_id='u1'))),{'status':'not_ringing'})
  self.hass.auth.async_get_user.return_value=None
  with self.assertRaises(Unauthorized):
   await module.dismiss_timer_service(self.hass,self.runtime,NS(data={'device_id':'device-kitchen'},context=NS(user_id='ghost')))
  self.hass.auth.async_get_user=AsyncMock(side_effect=AssertionError('no lookup without a user'))
  self.assertEqual(await module.dismiss_timer_service(self.hass,self.runtime,NS(data={'device_id':'device-kitchen'},context=NS(user_id=None))),{'status':'not_ringing'})
  self.assertEqual(await module.dismiss_timer_service(self.hass,self.runtime,NS(data={'device_id':'nobody'},context=NS(user_id='u1'))),{'status':'unknown_device'})
 async def test_companion_satellite_routes_to_its_echo(self):
  self.profiles[0]['ducking']={'enabled':True,'players':['media_player.kitchen'],'additional_satellites':['assist_satellite.companion']}
  self.finish('Pasta','t1');self.report(dismissed=True)
  with patch.object(Experience,'device_of',lambda self,e:{'assist_satellite.companion':'device-companion'}.get(e)):
   self.assertEqual(self.runtime.profile_for_device('device-companion')['id'],'kitchen')
   self.assertIsNone(self.runtime.profile_for_device('device-stranger'))
   self.assertEqual(await self.runtime.dismiss_for_device('device-stranger'),{'status':'unknown_device'})
   self.assertEqual(await self.runtime.dismiss_for_device('device-companion'),{'status':'dismissed','timers':['Pasta']})
 async def test_running_timer_cancel_still_works_and_named_ringing_is_separate(self):
  running=NS(id='r1',name='Roast',device_id='device-kitchen',seconds_left=100,created_seconds=600,is_active=True)
  self.hass.data[TIMER_DATA]=NS(timers={'r1':running},cancel_timer=Mock())
  self.finish('Pasta','t1')
  result=await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel','name':'roast'})
  self.hass.data[TIMER_DATA].cancel_timer.assert_called_once_with('r1');self.assertEqual(result['ringing'][0]['name'],'Pasta')
  with self.assertRaisesRegex(ValueError,'alarm is sounding'):await self.runtime.execute(self.profiles[0],'timer',{'operation':'pause','name':'pasta'})
  with self.assertRaisesRegex(ValueError,'No ringing timer matches'):await self.runtime.execute(self.profiles[0],'timer',{'operation':'dismiss','name':'roast'})
 async def test_unmatched_timer_name_says_what_is_running_and_what_to_do(self):
  manager=NS(timers={},cancel_timer=Mock());self.hass.data[TIMER_DATA]=manager
  with self.assertRaisesRegex(ValueError,'No timer is running or ringing on this Echo named matt. Tell the user there is no timer'):
   await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel','name':'Matt'})
  manager.timers['r1']=NS(id='r1',name='Timer',device_id='device-kitchen',seconds_left=88,created_seconds=120,is_active=True)
  manager.timers['b1']=NS(id='b1',name='Tea',device_id='device-bedroom',seconds_left=30,created_seconds=60,is_active=True)
  with self.assertRaises(ValueError) as caught:await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel','name':'Matt'})
  message=str(caught.exception)
  self.assertIn('The only timer on this Echo is an unnamed timer (1 min 28 s left)',message)
  self.assertIn('call echo_timer again with the same operation and no name',message)
  self.assertNotIn('Tea',message,'another Echo\'s timers are never listed')
  manager.timers['r2']=NS(id='r2',name='Pasta',device_id='device-kitchen',seconds_left=5,created_seconds=600,is_active=False)
  with self.assertRaisesRegex(ValueError,r"Timers on this Echo: an unnamed timer \(1 min 28 s left\), 'Pasta' \(5 s left, paused\)\. Do not ask a question"):
   await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel','name':'Matt'})
  with self.assertRaisesRegex(ValueError,'Several timers match: .*Do not ask a question'):
   await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel'})
  manager.cancel_timer.assert_not_called()
 async def test_a_timer_name_matches_however_its_number_is_spelt(self):
  """2026-11-29: "Delete thirty-second timer" did not match the timer the model had named "30 seconds"."""
  manager=NS(timers={},cancel_timer=Mock());self.hass.data[TIMER_DATA]=manager
  manager.timers['r1']=NS(id='r1',name='five-minute',device_id='device-kitchen',seconds_left=250,created_seconds=300,is_active=True)
  manager.timers['r2']=NS(id='r2',name='30 seconds',device_id='device-kitchen',seconds_left=22,created_seconds=30,is_active=True)
  for said in ('thirty-second','Thirty second timer','30-second','the 30 second timer','thirty seconds'):
   with self.subTest(said=said):
    manager.cancel_timer.reset_mock()
    await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel','name':said})
    manager.cancel_timer.assert_called_once_with('r2')
  manager.cancel_timer.reset_mock()
  await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel','name':'5 minute'})
  manager.cancel_timer.assert_called_once_with('r1')
 async def test_a_length_names_the_timer_set_for_that_long(self):
  manager=NS(timers={},cancel_timer=Mock());self.hass.data[TIMER_DATA]=manager
  manager.timers['r1']=NS(id='r1',name='Timer',device_id='device-kitchen',seconds_left=88,created_seconds=120,is_active=True)
  manager.timers['r2']=NS(id='r2',name='Pasta',device_id='device-kitchen',seconds_left=500,created_seconds=600,is_active=True)
  await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel','name':'two minute'})
  manager.cancel_timer.assert_called_once_with('r1')
  manager.cancel_timer.reset_mock()
  await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel','name':'the ten-minute timer'})
  manager.cancel_timer.assert_called_once_with('r2')
  with self.assertRaisesRegex(ValueError,'No timer named three minute'):
   await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel','name':'three minute'})
 async def test_a_timer_is_still_known_by_the_length_it_was_set_for_after_time_is_added(self):
  """Seen live 2026-11-30: add 30 seconds to an unnamed two minute timer, then "cancel the two-minute timer" found nothing,
  because Home Assistant's created_seconds grows with added time."""
  manager=NS(timers={},cancel_timer=Mock());self.hass.data[TIMER_DATA]=manager
  manager.timers['r1']=NS(id='r1',name='ten minute',device_id='device-kitchen',seconds_left=895,created_seconds=906,start_hours=0,start_minutes=10,start_seconds=0,is_active=True)
  manager.timers['r2']=NS(id='r2',name='Timer',device_id='device-kitchen',seconds_left=144,created_seconds=147,start_hours=0,start_minutes=2,start_seconds=0,is_active=True)
  await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel','name':'two-minute'})
  manager.cancel_timer.assert_called_once_with('r2')
  manager.timers['r3']=NS(id='r3',name='Timer',device_id='device-kitchen',seconds_left=80,created_seconds=90,start_hours=None,start_minutes=1,start_seconds=30,is_active=True)
  manager.cancel_timer.reset_mock()
  await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel','name':'ninety second timer'})
  manager.cancel_timer.assert_called_once_with('r3')
 async def test_a_timer_the_model_calls_none_is_unnamed(self):
  manager=NS(timers={},start_timer=Mock(side_effect=lambda **kw:manager.timers.__setitem__('n1',NS(id='n1',name=kw['name'],device_id=kw['device_id'],seconds_left=90,created_seconds=90,is_active=True))));self.hass.data[TIMER_DATA]=manager
  from custom_components.echo_experience import native
  with patch.object(native,'start_timer',lambda hass,m,device_id,h,mi,s,name:m.start_timer(device_id=device_id,name=name)),patch.object(self.runtime,'timer_identity',lambda p,origin=None:{'runtime':'native','device_id':'device-kitchen'}):
   for said in ('None','null','',None):
    with self.subTest(said=said):
     manager.timers.clear()
     await self.runtime.execute(self.profiles[0],'timer',{'operation':'start','seconds':90,**({'name':said} if said is not None else {})})
     self.assertEqual(manager.start_timer.call_args.kwargs['name'],'Timer')
 async def test_a_timer_of_that_name_wins_over_one_of_that_length(self):
  manager=NS(timers={},cancel_timer=Mock());self.hass.data[TIMER_DATA]=manager
  manager.timers['r1']=NS(id='r1',name='five-minute',device_id='device-kitchen',seconds_left=250,created_seconds=300,is_active=True)
  manager.timers['r2']=NS(id='r2',name='Pasta',device_id='device-kitchen',seconds_left=290,created_seconds=300,is_active=True)
  await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel','name':'five minute'})
  manager.cancel_timer.assert_called_once_with('r1')
 async def test_add_puts_on_the_amount_asked_for(self):
  """2026-11-29: "Add 30 seconds" added a minute, the only amount the tool knew."""
  manager=NS(timers={},add_time=Mock());self.hass.data[TIMER_DATA]=manager
  manager.timers['r1']=NS(id='r1',name='five-minute',device_id='device-kitchen',seconds_left=190,created_seconds=300,is_active=True)
  result=await self.runtime.execute(self.profiles[0],'timer',{'operation':'add','seconds':30})
  manager.add_time.assert_called_once_with('r1',30);self.assertEqual(result['added_seconds'],30)
  manager.add_time.reset_mock()
  result=await self.runtime.execute(self.profiles[0],'timer',{'operation':'add','name':'five minute timer'})
  manager.add_time.assert_called_once_with('r1',60);self.assertEqual(result['added_seconds'],60)
  # Seen live 2026-11-30: the model sends the amount as the name too, or calls the timer "timer".
  for args in ({'name':'30 seconds','seconds':30},{'name':'thirty-second timer','seconds':30},{'name':'timer','seconds':30},{'name':'the timer','seconds':30}):
   with self.subTest(args=args):
    manager.add_time.reset_mock()
    await self.runtime.execute(self.profiles[0],'timer',{'operation':'add',**args})
    manager.add_time.assert_called_once_with('r1',30)
  manager.timers['r2']=NS(id='r2',name='Pasta',device_id='device-kitchen',seconds_left=500,created_seconds=600,is_active=True)
  with self.assertRaisesRegex(ValueError,'Several timers match'):await self.runtime.execute(self.profiles[0],'timer',{'operation':'add','name':'30 seconds','seconds':30})
  with self.assertRaisesRegex(ValueError,'No timer named 2 minutes'):await self.runtime.execute(self.profiles[0],'timer',{'operation':'add','name':'2 minutes','seconds':30})
  manager.add_time.reset_mock()
  await self.runtime.execute(self.profiles[0],'timer',{'operation':'add','name':'pasta','seconds':45})
  manager.add_time.assert_called_once_with('r2',45)
 async def test_the_timer_means_whichever_there_is_unless_one_is_unnamed(self):
  manager=NS(timers={},cancel_timer=Mock());self.hass.data[TIMER_DATA]=manager
  manager.timers['r1']=NS(id='r1',name='five-minute',device_id='device-kitchen',seconds_left=250,created_seconds=300,is_active=True)
  await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel','name':'timer'})
  manager.cancel_timer.assert_called_once_with('r1')
  manager.cancel_timer.reset_mock()
  manager.timers['r2']=NS(id='r2',name='Timer',device_id='device-kitchen',seconds_left=50,created_seconds=60,is_active=True)
  await self.runtime.execute(self.profiles[0],'timer',{'operation':'cancel','name':'timer'})
  manager.cancel_timer.assert_called_once_with('r2')
 def test_timer_names_as_comparable_words(self):
  from custom_components.echo_experience.core import timer_words, spoken_seconds
  for name,words in {'Thirty-second timer':['30','second'],'30 seconds':['30','second'],'twenty five minutes':['25','minute'],'a minute':['1','minute'],'an hour timer':['1','hour'],
                     'the pasta timer':['pasta'],'my eggs':['eggs'],'one minute and thirty seconds':['1','minute','30','second'],'Timer':['timer'],'the timer':[],'':[],None:[]}.items():
   with self.subTest(name=name):self.assertEqual(timer_words(name),words)
  self.assertEqual(spoken_seconds(['1','minute','30','second']),90);self.assertEqual(spoken_seconds(['2','hour']),7200)
  for words in (['pasta'],['30'],['30','second','pasta'],[]):
   with self.subTest(words=words):self.assertIsNone(spoken_seconds(words))
 async def test_dismiss_service_scopes_to_origin_device_and_never_cancels_running(self):
  self.assertEqual(await self.runtime.dismiss_for_device('unknown'),{'status':'unknown_device'})
  self.assertEqual(await self.runtime.dismiss_for_device('device-kitchen'),{'status':'not_ringing'})
  running=NS(id='r1',name='Roast',device_id='device-kitchen',seconds_left=100,created_seconds=600,is_active=True)
  self.hass.data[TIMER_DATA]=NS(timers={'r1':running},cancel_timer=Mock())
  self.assertEqual(await self.runtime.dismiss_for_device('device-kitchen'),{'status':'not_ringing'})
  self.hass.data[TIMER_DATA].cancel_timer.assert_not_called()
  self.finish('Bedroom','t3',device='bedroom');self.finish('Pasta','t1');self.report(dismissed=True)
  result=await self.runtime.dismiss_for_device('device-kitchen')
  self.assertEqual(result,{'status':'dismissed','timers':['Pasta']})
  self.assertEqual([t['name'] for t in self.runtime.ringing_timers(self.profiles[1])],['Bedroom'])
 async def test_stale_ringing_entries_expire(self):
  self.finish()
  self.runtime.ringing['kitchen']['t1']['finished_at']=time.time()-module.RINGING_TTL-1
  self.assertEqual(self.runtime.ringing_timers(self.profiles[0]),[])
 async def test_music_request_targets_selected_device(self):
  await self.runtime.music(self.profiles[1],{'action':'pause'})
  call=self.hass.services.async_call.call_args
  self.assertEqual(call.args[:2],('media_player','media_pause'))
  self.assertEqual(call.args[2]['entity_id'],'media_player.bedroom')

class NativePlaybackTest(unittest.IsolatedAsyncioTestCase):
 """Music started from the Sonos app leaves the Music Assistant entity idle; controls and shuffle follow what plays."""
 async def asyncSetUp(self):
  p=profiles();p[0]['ducking']={'players':['media_player.kitchen_sonos','media_player.dining_sonos']}
  self.profiles=validate_profiles({'devices':p})['devices']
  self.states={'media_player.kitchen':NS(state='idle',attributes={'supported_features':32768,'shuffle':False}),
   'media_player.kitchen_sonos':NS(state='idle',attributes={'group_members':['media_player.kitchen_sonos','media_player.dining_sonos'],'supported_features':32768,'shuffle':False}),
   'media_player.dining_sonos':NS(state='idle',attributes={'group_members':['media_player.kitchen_sonos','media_player.dining_sonos']}),
   'media_player.bedroom':NS(state='playing',attributes={})}
  self.hass=NS(data={},states=NS(get=lambda e:self.states.get(e),is_state=lambda e,v:getattr(self.states.get(e),'state',None)==v),bus=NS(async_fire=Mock()),services=NS(async_call=AsyncMock()))
  self.runtime=Experience(self.hass,{'devices':self.profiles})
  self.kitchen=self.profiles[0]
 def calls(self,service):return [c.args[2] for c in self.hass.services.async_call.call_args_list if c.args[1]==service]
 def test_native_players_default_to_ducking_players(self):
  self.assertEqual(self.kitchen['native_players'],['media_player.kitchen_sonos','media_player.dining_sonos'])
  self.assertEqual(self.profiles[1]['native_players'],[])
 def test_target_precedence(self):
  self.assertEqual(self.runtime.playback_target(self.kitchen),'media_player.kitchen','idle everywhere: selected')
  self.states['media_player.dining_sonos'].state='playing'
  self.assertEqual(self.runtime.playback_target(self.kitchen),'media_player.dining_sonos','coordinator not playing: the member itself')
  self.states['media_player.kitchen_sonos'].state='playing'
  self.assertEqual(self.runtime.playback_target(self.kitchen),'media_player.kitchen_sonos','native member: its coordinator')
  self.states['media_player.kitchen'].state='playing'
  self.assertEqual(self.runtime.playback_target(self.kitchen),'media_player.kitchen','Music Assistant wins when both play')
  self.assertEqual(self.runtime.playback_target(self.profiles[1]),'media_player.bedroom')
 def test_playing_beats_paused(self):
  self.states['media_player.kitchen'].state='paused';self.states['media_player.kitchen_sonos'].state='playing'
  self.assertEqual(self.runtime.playback_target(self.kitchen),'media_player.kitchen_sonos')
 async def test_transport_targets_native_coordinator(self):
  self.states['media_player.kitchen_sonos'].state='playing'
  for action,service in [('pause','media_pause'),('next','media_next_track'),('stop','media_stop')]:
   await self.runtime.music(self.kitchen,{'action':action})
   self.assertEqual(self.calls(service)[-1]['entity_id'],'media_player.kitchen_sonos',action)
  self.assertEqual(self.runtime.music_players.get('kitchen'),'media_player.kitchen','selection unchanged')
 async def test_named_speaker_and_other_rooms_are_not_redirected(self):
  self.states['media_player.kitchen_sonos'].state='playing'
  await self.runtime.music(self.kitchen,{'action':'pause','speaker':'media_player.kitchen'})
  self.assertEqual(self.calls('media_pause')[-1]['entity_id'],'media_player.kitchen')
  await self.runtime.music(self.profiles[1],{'action':'pause'})
  self.assertEqual(self.calls('media_pause')[-1]['entity_id'],'media_player.bedroom')
 async def play(self,args,kind='artist'):
  async def resolve(*a):return {'status':'matched','match':{'uri':'library://artist/1','name':'Alter Bridge'},'media_type':kind}
  self.kitchen['music_assistant_entry']='ma'
  with patch.object(module,'resolve_music',resolve):return await self.runtime.music(self.kitchen,{'action':'play','query':'Alter Bridge','media_type':kind,**args})
 async def test_artist_play_shuffles_by_default_and_album_resets_it(self):
  await self.play({})
  self.assertEqual(self.calls('shuffle_set'),[{'entity_id':'media_player.kitchen','shuffle':True}])
  self.states['media_player.kitchen'].attributes['shuffle']=True
  await self.play({},kind='album')
  self.assertEqual(self.calls('shuffle_set')[-1],{'entity_id':'media_player.kitchen','shuffle':False},'a later album plays in order')
  names=[c.args[1] for c in self.hass.services.async_call.call_args_list]
  self.assertLess(names.index('shuffle_set'),names.index('play_media'),'shuffle is set before queuing')
 async def test_explicit_shuffle_overrides_default_and_unchanged_state_is_not_resent(self):
  result=await self.play({'shuffle':False})
  self.assertEqual(self.calls('shuffle_set'),[],'already off')
  self.assertIs(result['shuffle'],False)
  await self.play({'shuffle':True},kind='album')
  self.assertEqual(self.calls('shuffle_set'),[{'entity_id':'media_player.kitchen','shuffle':True}])
 async def test_radio_never_touches_shuffle(self):
  await self.runtime.music(self.kitchen,{'action':'play','query':'Absolute Radio','media_type':'radio'})
  self.assertEqual(self.calls('shuffle_set'),[])
 async def playlist(self,args,spoken='',results=None):
  self.kitchen['music_assistant_entry']='ma'
  self.kitchen['music_resolver_agent']='conversation.resolver'
  if results is None:results=[{'name':'Alterbridge Ballads','uri':'library://playlist/9'}]
  self.hass.services.async_call.return_value={'playlists':results}
  with patch.object(module,'user_said',return_value=spoken):
   return await self.runtime.music(self.kitchen,args)
 async def test_named_shuffle_replaces_unrelated_queue_on_selected_player(self):
  self.states['media_player.kitchen_sonos'].state='playing'
  args={'action':'shuffle','media_type':'playlist','query':'Alter Bridge Ballads'}
  result=await self.playlist(args)
  self.assertEqual(result['match']['uri'],'library://playlist/9')
  self.assertEqual([c.args[1] for c in self.hass.services.async_call.call_args_list],['search','shuffle_set','play_media'])
  self.assertEqual(self.calls('shuffle_set'),[{'entity_id':'media_player.kitchen','shuffle':True}])
  self.assertEqual(self.calls('play_media'),[{'entity_id':'media_player.kitchen','media_id':'library://playlist/9',
                                            'media_type':'playlist','enqueue':'replace'}])
 async def test_spoken_named_shuffle_recovers_omitted_tool_arguments(self):
  for args,spoken in [
   ({'action':'shuffle'},'Shuffle my Alter Bridge Ballads playlist.'),
   ({'action':'play','media_type':'playlist','query':'Alter Bridge Ballads'},'Shuffle the playlist Alter Bridge Ballads'),
  ]:
   with self.subTest(spoken=spoken):
    await self.playlist(args,spoken)
    self.assertTrue(self.calls('shuffle_set')[-1]['shuffle'])
    self.assertEqual(self.calls('play_media')[-1]['media_id'],'library://playlist/9')
    self.hass.services.async_call.reset_mock()
 async def test_play_playlist_restores_saved_order(self):
  self.states['media_player.kitchen'].attributes['shuffle']=True
  await self.playlist({'action':'play','media_type':'playlist','query':'Alter Bridge Ballads'},
                      'Play my Alter Bridge Ballads playlist')
  self.assertFalse(self.calls('shuffle_set')[0]['shuffle'])
  self.assertEqual(self.calls('play_media')[0]['media_id'],'library://playlist/9')
 async def test_shuffle_this_keeps_current_queue(self):
  self.states['media_player.kitchen_sonos'].state='playing'
  await self.playlist({'action':'shuffle','media_type':'playlist','query':'this'},'Shuffle this.')
  self.assertEqual(self.calls('shuffle_set'),[{'entity_id':'media_player.kitchen_sonos','shuffle':True}])
  self.assertEqual(self.calls('play_media')+self.calls('search'),[])
 async def test_playlist_search_and_uncertain_titles_never_change_playback(self):
  args={'action':'search','query':'Road Trip','media_type':'playlist'}
  first={'name':'Road Trip','uri':'library://playlist/1'}
  second={'name':'Road Trip','uri':'library://playlist/2'}
  self.assertEqual((await self.playlist(args,results=[first]))['match'],first)
  for rows,status in [([first,second],'needs_clarification'),([dict(first,name='Road Trip 2')],'not_found')]:
   result=await self.playlist(dict(args,action='shuffle'),results=rows)
   self.assertEqual(result['status'],status)
  self.assertEqual(self.calls('shuffle_set')+self.calls('play_media'),[])
  self.assertTrue(all(c['media_type']==['playlist'] for c in self.calls('search')))
 def saved(self,stations):
  self.kitchen['music_assistant_entry']='ma'
  async def call(domain,service,data,**kw):
   if service=='search':return {'radio':[s for s in stations if s['name'].lower()==data['name'].lower()]} if data.get('media_type')==['radio'] else {}
  self.hass.services.async_call.side_effect=call
 async def test_station_called_a_track_plays_the_saved_station(self):
  self.saved([{'uri':'library://radio/2','name':'Smooth Relax'}])
  async def not_found(*a):return {'status':'not_found','message':'No confident match was found.'}
  with patch.object(module,'resolve_music',not_found):
   result=await self.runtime.music(self.kitchen,{'action':'play','query':'Smooth Relax','media_type':'track'})
  play=self.calls('play_media')[-1]
  self.assertEqual((play['media_id'],play['media_type']),('library://radio/2','radio'))
  self.assertEqual(self.calls('shuffle_set'),[],'a station never touches shuffle')
  self.assertEqual(result['match']['uri'],'library://radio/2')
 async def test_not_found_with_an_artist_or_no_saved_station_still_says_so(self):
  self.saved([{'uri':'library://radio/2','name':'Smooth Relax'}])
  async def not_found(*a):return {'status':'not_found','message':'No confident match was found.'}
  with patch.object(module,'resolve_music',not_found):
   for args in [{'query':'Smooth Relax','artist':'Someone'},{'query':'Some of Your Legs'}]:
    with self.subTest(**args):
     result=await self.runtime.music(self.kitchen,{'action':'play','media_type':'track',**args})
     self.assertEqual(result['status'],'not_found')
  self.assertEqual(self.calls('play_media'),[])
 async def test_radio_prefers_the_saved_station_and_leaves_others_to_music_assistant(self):
  self.saved([{'uri':'library://radio/2','name':'Smooth Relax'}])
  await self.runtime.music(self.kitchen,{'action':'play','query':'smooth relax radio','media_type':'radio'})
  self.assertEqual(self.calls('play_media')[-1]['media_id'],'library://radio/2')
  await self.runtime.music(self.kitchen,{'action':'play','query':'Classic FM','media_type':'radio'})
  self.assertEqual((self.calls('play_media')[-1]['media_id'],self.calls('play_media')[-1]['media_type']),('Classic FM','radio'))
 async def test_shuffle_action_targets_what_is_playing_and_reports_real_state(self):
  self.states['media_player.kitchen_sonos'].state='playing'
  result=await self.runtime.music(self.kitchen,{'action':'shuffle','shuffle':True})
  self.assertEqual(self.calls('shuffle_set'),[{'entity_id':'media_player.kitchen_sonos','shuffle':True}])
  self.assertEqual((result['player'],result['shuffle']),('media_player.kitchen_sonos',False),'reports the entity state, not the request')
  self.states['media_player.kitchen_sonos'].state='idle';self.states['media_player.kitchen'].attributes['supported_features']=0
  with self.assertRaisesRegex(ValueError,'cannot shuffle'):await self.runtime.music(self.kitchen,{'action':'shuffle','shuffle':False})

if __name__=='__main__':unittest.main()

class VolumeStepTest(unittest.IsolatedAsyncioTestCase):
 """"Turn it up" and "turn it down": one configured step on each of the room's speakers, right through a duck."""
 async def asyncSetUp(self):
  p=profiles();p[0]['ducking']={'players':['media_player.left','media_player.right']};p[0]['speakers']=[{'entity_id':'media_player.kitchen','name':'Kitchen'},{'entity_id':'media_player.garden','name':'Garden'}]
  self.profiles=validate_profiles({'devices':p})['devices']
  self.kitchen,self.bedroom=self.profiles
  self.states={}
  for entity,state,volume in [('media_player.kitchen','playing',.55),('media_player.left','playing',.6),('media_player.right','playing',.48),('media_player.garden','idle',.2),('media_player.bedroom','idle',.3),('assist_satellite.kitchen','idle',None)]:self.set(entity,state,volume)
  async def call(domain,service,data,**kwargs):
   if service=='volume_set':self.states[data['entity_id']].attributes['volume_level']=data['volume_level']
  self.hass=NS(data={},states=NS(get=lambda e:self.states.get(e),is_state=lambda e,v:getattr(self.states.get(e),'state',None)==v),bus=NS(async_fire=Mock()),services=NS(async_call=AsyncMock(side_effect=call)))
  self.runtime=Experience(self.hass,{'devices':self.profiles})
 def set(self,entity,state,volume=None):self.states[entity]=NS(state=state,attributes={} if volume is None else {'volume_level':volume})
 def volumes(self):return [(c.args[2]['entity_id'],c.args[2]['volume_level']) for c in self.hass.services.async_call.call_args_list if c.args[1]=='volume_set']
 def test_the_step_is_set_per_room_and_defaults_to_five_points(self):
  self.assertEqual(self.kitchen['volume_step'],.05)
  p=profiles();p[1]['volume_step']=.1
  self.assertEqual([x['volume_step'] for x in validate_profiles({'devices':p})['devices']],[.05,.1])
  for bad in (0,.6,-.05,'0.05',True,None,float('nan')):
   with self.subTest(bad=bad):
    p=profiles();p[0]['volume_step']=bad
    with self.assertRaises(ValueError):validate_profiles({'devices':p})
 async def test_each_playing_speaker_moves_one_step_and_keeps_its_own_level(self):
  result=await self.runtime.music(self.kitchen,{'action':'volume_up'})
  self.assertEqual(self.volumes(),[('media_player.left',.65),('media_player.right',.53)])
  self.assertEqual((result['status'],result['direction']),('completed','up'))
  self.hass.services.async_call.reset_mock()
  await self.runtime.music(self.kitchen,{'action':'volume_down'});await self.runtime.music(self.kitchen,{'action':'volume_down'})
  self.assertEqual(self.volumes()[-2:],[('media_player.left',.55),('media_player.right',.43)])
 async def test_a_speaker_that_is_not_playing_is_left_alone_while_another_plays(self):
  self.states['media_player.right'].state='idle'
  await self.runtime.music(self.kitchen,{'action':'volume_up'})
  self.assertEqual(self.volumes(),[('media_player.left',.65)])
 async def test_with_nothing_playing_every_speaker_of_the_room_moves(self):
  for e in ('media_player.kitchen','media_player.left','media_player.right'):self.states[e].state='idle'
  self.states['media_player.right'].state='unavailable'
  result=await self.runtime.step_volume(self.kitchen,-1)
  self.assertEqual(self.volumes(),[('media_player.left',.55)],'an absent speaker is skipped')
  self.assertEqual((result['status'],result['playing']),('completed',False))
 async def test_the_room_step_is_used(self):
  self.kitchen['volume_step']=.1
  await self.runtime.music(self.kitchen,{'action':'volume_up'})
  self.assertEqual(self.volumes(),[('media_player.left',.7),('media_player.right',.58)])
 async def test_a_room_without_native_players_and_a_named_speaker_move_that_player(self):
  await self.runtime.music(self.bedroom,{'action':'volume_up'})
  await self.runtime.music(self.kitchen,{'action':'volume_down','speaker':'Garden'})
  self.assertEqual(self.volumes(),[('media_player.bedroom',.35),('media_player.garden',.15)])
 async def test_the_ends_of_the_scale(self):
  """Up stops at the room's volume_max (70 by default); a speaker already above it from the Sonos app stays."""
  self.assertEqual(self.kitchen['volume_max'],.7)
  self.states['media_player.left'].attributes['volume_level']=.68;self.states['media_player.right'].attributes['volume_level']=.9
  result=await self.runtime.music(self.kitchen,{'action':'volume_up'})
  self.assertEqual(self.volumes(),[('media_player.left',.7)])
  self.assertEqual(result['status'],'completed')
  self.hass.services.async_call.reset_mock()
  result=await self.runtime.music(self.kitchen,{'action':'volume_up'})
  self.assertEqual(self.volumes(),[])
  self.assertEqual(result['status'],'at_limit');self.assertIn('maximum',result['note'])
  await self.runtime.step_volume(self.kitchen,-1)
  self.assertEqual(self.volumes(),[('media_player.left',.65),('media_player.right',.85)],'down still works from above the limit')
  self.hass.services.async_call.reset_mock()
  self.states['media_player.left'].attributes['volume_level']=.02;self.states['media_player.right'].attributes['volume_level']=0
  self.assertEqual((await self.runtime.step_volume(self.kitchen,-1))['status'],'completed')
  self.assertEqual((await self.runtime.step_volume(self.kitchen,-1))['status'],'at_limit')
  self.assertEqual(self.volumes(),[('media_player.left',0.0)])
 async def test_the_limit_is_set_per_room(self):
  p=profiles();p[1]['volume_max']=1
  self.assertEqual([x['volume_max'] for x in validate_profiles({'devices':p})['devices']],[.7,1])
  for bad in (0,.01,1.5,'0.7',True,None,float('nan'),.699,.705):
   with self.subTest(bad=bad):
    p=profiles();p[0]['volume_max']=bad
    with self.assertRaises(ValueError):validate_profiles({'devices':p})
  self.kitchen['volume_max']=1
  self.states['media_player.left'].attributes['volume_level']=.98
  await self.runtime.step_volume(self.kitchen,1)
  self.assertEqual(self.volumes(),[('media_player.left',1.0),('media_player.right',.53)])
 async def test_several_steps_or_a_number_of_points(self):
  await self.runtime.step_volume(self.kitchen,1,steps=3)
  self.assertEqual(self.volumes(),[('media_player.left',.7),('media_player.right',.63)],'three steps, held at the limit')
  self.hass.services.async_call.reset_mock()
  await self.runtime.step_volume(self.kitchen,-1,points=20)
  self.assertEqual(self.volumes(),[('media_player.left',.5),('media_player.right',.43)])
 async def test_a_level_sets_every_speaker_of_the_room_to_it(self):
  result=await self.runtime.set_volume(self.kitchen,.3)
  self.assertEqual(self.volumes(),[('media_player.left',.3),('media_player.right',.3)])
  self.assertEqual((result['volume'],result['capped'],result['playing']),(30,False,True))
  self.hass.services.async_call.reset_mock()
  result=await self.runtime.set_volume(self.kitchen,.9)
  self.assertEqual(self.volumes(),[('media_player.left',.7),('media_player.right',.7)],'never above the limit')
  self.assertEqual((result['volume'],result['capped']),(70,True))
  self.hass.services.async_call.reset_mock()
  await self.runtime.set_volume(self.kitchen,0)
  self.assertEqual(self.volumes(),[('media_player.left',0),('media_player.right',0)])
  for bad in (-.1,1.01,float('nan'),True):
   with self.subTest(bad=bad),self.assertRaises(ValueError):await self.runtime.set_volume(self.kitchen,bad)
 async def test_a_level_for_a_named_speaker_or_a_room_without_native_players(self):
  await self.runtime.set_volume(self.kitchen,.25,'Garden')
  await self.runtime.set_volume(self.bedroom,.4)
  self.assertEqual(self.volumes(),[('media_player.garden',.25),('media_player.bedroom',.4)])
 async def test_the_models_volume_action_sets_the_room_with_the_limit(self):
  result=await self.runtime.music(self.kitchen,{'action':'volume','volume':40})
  self.assertEqual(self.volumes(),[('media_player.left',.4),('media_player.right',.4)])
  self.assertIn('40 percent',result['note'])
  self.hass.services.async_call.reset_mock()
  result=await self.runtime.music(self.kitchen,{'action':'volume','volume':95})
  self.assertEqual(self.volumes(),[('media_player.left',.7),('media_player.right',.7)])
  self.assertIn('highest allowed',result['note'])
 async def test_a_level_said_while_ducked_is_where_the_music_comes_back(self):
  from custom_components.echo_experience.ducking import DuckingManager
  now=[0]
  store=NS(async_load=AsyncMock(return_value=None),async_save=AsyncMock())
  self.runtime.ducking=manager=DuckingManager(self.hass,self.profiles,store=store,clock=lambda:now[0])
  self.states['assist_satellite.kitchen'].state='listening';await manager.async_reconcile()
  self.assertEqual(self.volumes(),[('media_player.left',.06),('media_player.right',.05)])
  await self.runtime.set_volume(self.kitchen,.3)
  self.assertEqual(len(self.volumes()),2,'still held down while the Echo answers')
  self.states['assist_satellite.kitchen'].state='idle';await manager.async_reconcile();now[0]=5;await manager.async_reconcile()
  self.assertEqual(self.volumes()[2:],[('media_player.left',.3),('media_player.right',.3)])
  self.assertEqual(manager.leases,{})
 async def test_the_room_is_checked_before_each_speaker_is_written(self):
  calls=[0]
  def check(p):
   calls[0]+=1
   if calls[0]>2:raise ValueError('This speaker is grouped with another room')
  self.runtime.check_room_speakers=check
  with self.assertRaises(ValueError):await self.runtime.set_volume(self.kitchen,.3)
  self.assertEqual(self.volumes(),[('media_player.left',.3)],'the second speaker is not written once the room changed')
 async def test_no_speaker_to_move_is_an_error(self):
  self.states['media_player.bedroom'].state='unavailable'
  with self.assertRaises(ValueError):await self.runtime.music(self.bedroom,{'action':'volume_up'})
 async def test_a_ducked_speaker_comes_back_one_step_from_where_it_was(self):
  """The request is itself a voice turn, so the music is at a tenth of its level when the step arrives."""
  from custom_components.echo_experience.ducking import DuckingManager
  now=[0]
  store=NS(async_load=AsyncMock(return_value=None),async_save=AsyncMock())
  self.runtime.ducking=manager=DuckingManager(self.hass,self.profiles,store=store,clock=lambda:now[0])
  self.states['assist_satellite.kitchen'].state='listening';await manager.async_reconcile()
  self.assertEqual(self.volumes(),[('media_player.left',.06),('media_player.right',.05)])
  result=await self.runtime.music(self.kitchen,{'action':'volume_up'})
  self.assertEqual(result['status'],'completed')
  self.assertEqual(len(self.volumes()),2,'still held down while the Echo answers')
  self.states['assist_satellite.kitchen'].state='idle';await manager.async_reconcile();now[0]=5;await manager.async_reconcile()
  self.assertEqual(self.volumes()[2:],[('media_player.left',.65),('media_player.right',.53)])
  self.assertEqual(manager.leases,{})
 async def test_a_ducked_speaker_at_the_top_reports_the_limit(self):
  self.states['media_player.right'].state='idle'
  self.runtime.ducking=NS(leases={'media_player.left':{'original':1.0,'ducked':.1}},set=AsyncMock(side_effect=lambda player,level:level))
  self.assertEqual((await self.runtime.step_volume(self.kitchen,1))['status'],'at_limit')
  self.assertEqual(self.volumes(),[])
 async def test_the_tool_offers_both_steps(self):
  api=await module.ExperienceAPI(NS(config_entries=NS(async_entries=lambda d:[])),self.runtime).async_get_api_instance(NS(device_id='device-kitchen'))
  tool=next(t for t in api.tools if t.name=='echo_music')
  for action in ('volume_up','volume_down'):self.assertEqual(tool.parameters({'action':action})['action'],action)
  self.assertIn('volume_up or volume_down',tool.description)
  data,error=await tool.run(NS(tool_args={'action':'volume_down','volume':None}),NS(context=None,device_id='device-kitchen'))
  self.assertFalse(error);self.assertEqual(data['direction'],'down')
  self.hass.services.async_call.reset_mock()
  data,error=await tool.run(NS(tool_args={'action':'volume_up','steps':3}),NS(context=None,device_id='device-kitchen'))
  self.assertFalse(error);self.assertIn('3 steps',data['note'])
  self.assertEqual(self.volumes(),[('media_player.left',.7),('media_player.right',.58)],'after the step down above')
  self.assertIn('steps 3',tool.description);self.assertIn('"Mute" means pause',tool.description)

class HelperFailureTest(unittest.IsolatedAsyncioTestCase):
 """Something beside the request is broken: the request itself still works."""
 asyncSetUp,set=VolumeStepTest.asyncSetUp,VolumeStepTest.set
 async def test_homeguide_being_down_leaves_this_echos_own_tools(self):
  import sys
  from unittest.mock import patch
  from homeassistant.config_entries import ConfigEntryState
  asked=[]
  class HomeGuideAPI:
   def __init__(self,hass,entry):self.entry=entry
   async def async_get_api_instance(self,context):
    asked.append(self.entry.entry_id)
    return NS(tools=[NS(name='guide_'+self.entry.entry_id,description='',parameters=None)]) if self.entry.entry_id=='good' else self.entry.runtime_data
  entries=[NS(entry_id='starting',state=ConfigEntryState.SETUP_RETRY),NS(entry_id='broken',state=ConfigEntryState.LOADED),NS(entry_id='good',state=ConfigEntryState.LOADED)]
  hass=NS(config_entries=NS(async_entries=lambda d:entries if d=='homeguide' else []))
  with patch.dict(sys.modules,{'custom_components.homeguide':NS(),'custom_components.homeguide.api':NS(HomeGuideAPI=HomeGuideAPI)}),self.assertLogs(module._LOGGER,'ERROR'):
   api=await module.ExperienceAPI(hass,self.runtime).async_get_api_instance(NS(device_id='device-kitchen'))
  names=[t.name for t in api.tools]
  self.assertIn('echo_music',names);self.assertIn('echo_timer',names)
  self.assertEqual(asked,['broken','good'],'an entry that is not loaded is not asked')
  self.assertEqual([type(t).__name__ for t in api.tools].count('GuideTool'),1,'a working HomeGuide still counts')
 async def test_a_kiosk_that_cannot_be_woken_does_not_fail_the_action(self):
  self.kitchen.update(kiosk_now_playing='switch.now_playing',kiosk_screensaver='switch.screensaver')
  self.hass.states.is_state=lambda e,s:s=='on' and e.startswith('switch.')
  called=[]
  async def call(domain,service,data,**kw):
   called.append(data['entity_id'])
   raise RuntimeError('not connected')
  self.hass.services.async_call=AsyncMock(side_effect=call)
  with self.assertLogs(module._LOGGER,'WARNING') as logs:
   result=await self.runtime.publish(self.kitchen,'timers',{'status':'started'})
  self.assertEqual(called[:2],['switch.now_playing','switch.screensaver'],'one failure does not skip the other')
  self.assertTrue(result);self.assertIn('switch.screensaver',''.join(logs.output))

class SetupTest(unittest.IsolatedAsyncioTestCase):
 """async_setup_entry wires the shipped card, dashboard and stop route, and never lets one failure break the rest."""
 async def asyncSetUp(self):
  from unittest.mock import patch
  self.calls={}
  self.patches=[
   patch('custom_components.echo_experience.areas.discover',return_value=[]),
   patch('custom_components.echo_experience.kitchen_nlu.Store',return_value=NS(async_load=AsyncMock(return_value=None))),
   patch.object(module.frontend,'async_register_static_path',AsyncMock(side_effect=lambda hass:self.calls.setdefault('static',True))),
   patch.object(module.frontend,'async_ensure_resource',AsyncMock(side_effect=lambda hass,v:self.calls.setdefault('resource',v))),
   patch.object(module.dashboard,'async_manage',AsyncMock(side_effect=lambda hass,profiles,v,enabled=True:self.calls.setdefault('dashboard',(v,enabled)))),
   patch.object(module.StopRoute,'async_start',AsyncMock(side_effect=lambda:self.calls.setdefault('route',True))),
   patch.object(module.ScreenHold,'async_start',AsyncMock(side_effect=lambda:self.calls.setdefault('hold',True))),
   patch.object(module.alarms.Alarms,'async_start',AsyncMock(side_effect=lambda:self.calls.setdefault('alarms',True))),
   patch.object(module.TimerJournal,'async_start',AsyncMock(side_effect=lambda:self.calls.setdefault('journal',True))),
   patch.object(module.LightHolds,'start',AsyncMock()),
   patch.object(module.DuckingManager,'async_start',AsyncMock()),
   patch.object(module.llm,'async_register_api',lambda hass,api:(lambda:None)),
   patch.object(module,'async_register_admin_service',lambda hass,d,n,h,**k:self.admin.__setitem__(n,h)),
   patch('custom_components.echo_experience.voice.setup.async_register_admin_service',lambda hass,d,n,h,**k:self.admin.__setitem__(n,h)),
   patch('custom_components.echo_experience.kitchen_nlu.async_register_admin_service',lambda hass,d,n,h,**k:self.admin.__setitem__(n,h)),
   patch.object(module.ir,'async_create_issue',lambda hass,domain,key,**kw:self.issues.__setitem__(key,kw)),
   patch.object(module.ir,'async_delete_issue',lambda hass,domain,key:self.issues.pop(key,None)),
  ]
  self.admin={};self.issues={}
  for p in self.patches:p.start();self.addCleanup(p.stop)
  self.services={}
  def config_path(*parts):
   return str(ROOT/'profiles.json' if parts==('echo_experience.json',) else Path('/tmp',*parts))
  self.hass=NS(data={},config=NS(path=config_path,config_dir='/tmp'),async_add_executor_job=AsyncMock(side_effect=lambda f,*a:f(*a)),
   bus=NS(async_listen=Mock(return_value=lambda:None),async_fire=Mock()),services=NS(async_register=lambda d,n,h,**k:self.services.__setitem__(n,h),async_remove=lambda d,n:self.services.pop(n,None)),
   config_entries=NS(async_reload=AsyncMock(),async_forward_entry_setups=AsyncMock(),async_unload_platforms=AsyncMock(return_value=True)),states=NS(is_state=Mock(return_value=False),get=Mock()))
  self.unloads=[]
  self.entry=NS(options={'manage_dashboard':False},async_on_unload=self.unloads.append,add_update_listener=lambda f:(lambda:None),entry_id='e1')
 async def test_setup_wires_card_dashboard_route_and_reload_service(self):
  self.assertTrue(await module.async_setup_entry(self.hass,self.entry))
  version=json.loads((Path(__file__).resolve().parents[1]/'custom_components/echo_experience/manifest.json').read_text())['version']
  self.assertEqual(self.calls,{'static':True,'resource':version,'dashboard':(version,False),'route':True,'hold':True,'journal':True,'alarms':True})
  self.assertIn('reload',self.admin,'reload is registered through the admin-only helper');self.assertNotIn('reload',self.services)
  self.assertIn('dismiss_timer',self.services)
  self.assertIn('set_kitchen_nlu',self.admin)
  self.assertNotIn('set_kitchen_nlu',self.services)
  await self.admin['reload'](NS(data={}))
  self.hass.config_entries.async_reload.assert_awaited_once_with('e1')
  self.assertEqual(self.issues,{})
  for unload in self.unloads:unload()
  self.assertNotIn('reload',self.services)
 async def test_stored_music_style_reaches_profile_snapshot(self):
  device=json.loads((Path(__file__).resolve().parents[1]/'profiles.json').read_text())['devices'][0]['id']
  self.entry.options={'manage_dashboard':False,'music_styles':{device:'colour'}}
  self.assertTrue(await module.async_setup_entry(self.hass,self.entry))
  runtime=self.hass.data[module.DOMAIN]
  self.assertEqual(runtime.snapshot(runtime.profile(device))['profile']['music_style'],'colour')
  self.entry.options={'manage_dashboard':False,'music_styles':{device:'bogus'}}
  await module.async_setup_entry(self.hass,self.entry)
  runtime=self.hass.data[module.DOMAIN]
  self.assertEqual(runtime.snapshot(runtime.profile(device))['profile']['music_style'],'wash')
 async def test_frontend_failure_does_not_block_the_stop_route_and_raises_a_repair(self):
  module.frontend.async_ensure_resource.side_effect=RuntimeError('lovelace not ready')
  self.assertTrue(await module.async_setup_entry(self.hass,self.entry))
  self.assertTrue(self.calls['route'])
  self.assertEqual(self.issues['setup_failed_frontend']['translation_placeholders'],{'error':'lovelace not ready'});self.assertNotIn('setup_failed_stop_route',self.issues)
  module.frontend.async_ensure_resource.side_effect=None
  await module.async_setup_entry(self.hass,self.entry)
  self.assertNotIn('setup_failed_frontend',self.issues,'a clean setup clears the issue')
 async def test_route_failure_is_a_visible_repair(self):
  module.StopRoute.async_start.side_effect=RuntimeError('agent manager missing')
  self.assertTrue(await module.async_setup_entry(self.hass,self.entry))
  self.assertIn('setup_failed_stop_route',self.issues)
 async def test_api_prompt_carries_ringing_guidance(self):
  runtime=Experience(self.hass,{'devices':validate_profiles({'devices':profiles()})['devices']})
  self.hass.config_entries.async_entries=lambda domain:[]
  api=module.ExperienceAPI(self.hass,runtime)
  instance=await api.async_get_api_instance(NS(device_id='device-kitchen'))
  self.assertIn('ringing',instance.api_prompt);self.assertIn('dismiss',instance.api_prompt)
  self.assertEqual({t.name for t in instance.tools},{'echo_timer','echo_alarm','echo_weather','echo_convert','echo_music','echo_show'})
  music=next(t for t in instance.tools if t.name=='echo_music')
  self.assertEqual(music.parameters({'action':'shuffle','shuffle':False}),{'action':'shuffle','shuffle':False})
  self.assertIn('Play songs by X',music.description)
