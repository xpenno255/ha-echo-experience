"""Install the shared dashboard service; devices live in echo_experience.json."""
from homeassistant.config_entries import ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.selector import AreaSelector, AreaSelectorConfig, SelectSelector, SelectSelectorConfig, SelectSelectorMode
import voluptuous as vol
from .voice.model import MODEL, ModelFlow
from .voice.rooms import ROOM
from .voice.setup import RoomFlow
from .core import room_config, MUSIC_STYLES, MUSIC_STYLES_OPTION, RUNTIMES, VOICE_OUTPUTS, music_style, stored_music_styles
import json

def read_profiles(hass, options=None):
    with open(hass.config.path('echo_experience.json')) as f:
        config=room_config(json.load(f),options or {})
    return [p for p in config['devices'] if not p.get('screenless')],config.get('area_routing')

class EchoExperienceFlow(ConfigFlow, domain='echo_experience'):
    VERSION = 1
    async def async_step_user(self, user_input=None):
        await self.async_set_unique_id('echo_experience')
        self._abort_if_unique_id_configured()
        if user_input is not None:
            try:
                await self.hass.async_add_executor_job(read_profiles,self.hass)
            except (OSError, ValueError, KeyError):
                return self.async_show_form(step_id='user', errors={'base':'invalid_profiles'})
            return self.async_create_entry(title='Echo Experience',data={},options={'manage_dashboard':True})
        return self.async_show_form(step_id='user')

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry):
        return {ROOM:RoomFlow,MODEL:ModelFlow}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return EchoExperienceOptions()

class EchoExperienceOptions(OptionsFlow):
    """Dashboard management, then the music background for one chosen Echo. Other stored options are kept."""
    def __init__(self):
        self._profiles=None
        self._routing=None
        self._read_error=False
        self._pending={}

    async def _load_profiles(self):
        if self._profiles is None:
            try:self._profiles,self._routing=await self.hass.async_add_executor_job(read_profiles,self.hass,self.config_entry.options)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                self._profiles=[]
                self._read_error=True
        return self._profiles

    def _save(self, **changes):
        return self.async_create_entry(title='',data={**self.config_entry.options,**changes})

    async def async_step_init(self, user_input=None):
        profiles=await self._load_profiles()
        ids=[p['id'] for p in profiles]
        if user_input is not None:
            manage=bool(user_input.get('manage_dashboard',True))
            device=user_input.get('device')
            # Without readable profiles there is no Echo to style; still let dashboard management change.
            pins={k:v for k,v in user_input.items() if k.startswith('runtime_') and v in RUNTIMES}
            if self._routing:
                areas=user_input.get('tablet_areas',[])
                try:
                    await self.hass.async_add_executor_job(read_profiles,self.hass,{**self.config_entry.options,'tablet_areas':areas})
                except (KeyError,ValueError,OSError,TypeError):
                    return self.async_show_form(step_id='init',data_schema=self._init_schema(profiles,manage,device,pins),errors={'tablet_areas':'display_conflict'})
                pins['tablet_areas']=areas
            if not profiles:return self._save(manage_dashboard=manage,**pins)
            if device not in ids:
                return self.async_show_form(step_id='init',data_schema=self._init_schema(profiles,manage,ids[0],pins),errors={'device':'unknown_device'})
            self._pending={'manage_dashboard':manage,'device':device,'pins':pins}
            return await self.async_step_music_style()
        current=self.config_entry.options.get('manage_dashboard',True)
        errors={'base':'invalid_profiles'} if self._read_error else None
        return self.async_show_form(step_id='init',data_schema=self._init_schema(profiles,current,ids[0] if ids else None),errors=errors)

    def _init_schema(self, profiles, manage, device, pins=None):
        fields={vol.Required('manage_dashboard',default=manage):bool}
        if self._routing:
            default=self.config_entry.options.get('tablet_areas',self._routing.get('tablet_areas',[]))
            fields[vol.Optional('tablet_areas',default=default)]=AreaSelector(AreaSelectorConfig(multiple=True))
        if profiles:
            fields[vol.Required('device',default=device)]=SelectSelector(SelectSelectorConfig(
                options=[{'value':p['id'],'label':p.get('name',p['id'])} for p in profiles],mode=SelectSelectorMode.DROPDOWN))
        # One runtime pin per loaded profile: auto follows the Kiosk, dashboard/native force that voice identity.
        options={**self.config_entry.options,**(pins or {})}
        runtime=getattr(self.hass,'data',{}).get('echo_experience')
        for p in getattr(runtime,'profiles',None) or []:
            if p.get('screenless') or p.get('display_only'):continue
            key='runtime_'+p['id']
            fields[vol.Required(key,default=options.get(key) if options.get(key) in RUNTIMES else 'auto')]=vol.In(list(RUNTIMES))
        return vol.Schema(fields)

    async def async_step_music_style(self, user_input=None):
        device=self._pending.get('device')
        if device is None:return await self.async_step_init()
        styles=stored_music_styles(self.config_entry.options)
        profile=next(p for p in self._profiles if p['id']==device)
        voice=profile.get('voice_output') if not profile.get('display_only') else None
        errors=None
        if user_input is not None:
            style=user_input.get('music_style')
            output=user_input.get('voice_output',voice)
            if voice and output not in VOICE_OUTPUTS:
                errors={'voice_output':'invalid_voice_output'}
            elif style in MUSIC_STYLES:
                styles[device]=style
                if voice:self._pending['pins']['voice_output_'+device]=output
                return self._save(manage_dashboard=self._pending['manage_dashboard'],**self._pending.get('pins',{}),**{MUSIC_STYLES_OPTION:styles})
            else:errors={'music_style':'invalid_style'}
        name=next((p.get('name',p['id']) for p in self._profiles or [] if p['id']==device),device)
        fields={vol.Required('music_style',default=music_style(styles.get(device))):SelectSelector(SelectSelectorConfig(
            options=list(MUSIC_STYLES),translation_key='music_style',mode=SelectSelectorMode.LIST))}
        if voice:
            fields[vol.Required('voice_output',default=voice)]=SelectSelector(SelectSelectorConfig(
                options=list(VOICE_OUTPUTS),translation_key='voice_output',mode=SelectSelectorMode.LIST))
        schema=vol.Schema(fields)
        return self.async_show_form(step_id='music_style',data_schema=schema,errors=errors,description_placeholders={'device':name})
