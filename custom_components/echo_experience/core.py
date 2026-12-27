"""Pure profile routing and numeric conversions, independent of Home Assistant."""
from decimal import Decimal, InvalidOperation
from contextvars import ContextVar
import math
import re

VIEWS = ('home','timers','music','weather','guide','answer','controls','recipe')
# Music background per Echo, chosen in the integration options and stored there keyed by profile id.
MUSIC_STYLES = ('wash','colour','bleed')
DEFAULT_MUSIC_STYLE = 'wash'
MUSIC_STYLES_OPTION = 'music_styles'

def music_style(value):
    return value if value in MUSIC_STYLES else DEFAULT_MUSIC_STYLE

def stored_music_styles(options):
    """The stored per-profile style mapping; anything malformed reads as empty rather than failing setup."""
    styles=(options or {}).get(MUSIC_STYLES_OPTION)
    return dict(styles) if isinstance(styles,dict) else {}

def apply_profile_options(profiles, options):
    """Give each runtime profile its own stored style, falling back to the default when missing or invalid."""
    styles=stored_music_styles(options)
    for p in profiles:p['music_style']=music_style(styles.get(p['id']))
    return profiles

RUNTIMES = ('auto','dashboard','native')
VOICE_OUTPUTS = ('listener','screen')
DEFAULT_VOLUME_STEP = 0.05
# The loudest a spoken request sets the room's speakers: "full volume", "set the volume to 90" and "turn it up" all stop
# here (the owner's choice, 20 December 2026). A level set from the Sonos app is left alone, and can still be turned down.
DEFAULT_VOLUME_MAX = 0.7

def room_config(config, options):
    """Expand dashboard-only rooms once, before discovering their assistants."""
    routing=config.get('area_routing')
    if not isinstance(routing,dict):
        validate_profiles(config)
        if any(p.get('voice_output') for p in config['devices']):
            raise ValueError('Area displays require area_routing')
        return config
    profiles=config.setdefault('devices',[])
    areas=options.get('tablet_areas',routing.get('tablet_areas',[]))
    if not isinstance(areas,list):raise ValueError('Invalid tablet areas')
    for area in areas:
        if not isinstance(area,str) or not re.fullmatch(r'[a-z0-9_]+',area):
            raise ValueError('Invalid tablet area')
        profiles.append({'id':'area_'+area,'area_id':area,'display_only':True,
                         'name':area.replace('_',' ').title()})
    for p in profiles:
        if p.get('area_id') and not p.get('screenless'):
            for key in ('weather','music_assistant_entry','music_resolver_agent'):
                if key in routing:p.setdefault(key,routing[key])
            if not p.get('display_only') and (choice:=options.get('voice_output_'+p['id'])) in VOICE_OUTPUTS:
                p['voice_output']=choice
    return validate_profiles(config)

def lighting_rules(config):
    """An area opts in once, independently of its displays and listening devices."""
    rules = config.get('lighting_overrides', {})
    if not isinstance(rules, dict):
        raise ValueError('Invalid lighting overrides')
    result = {}
    helpers = set()
    automations = set()
    for area, rule in rules.items():
        if not isinstance(area, str) or not re.fullmatch(r'[a-z0-9_]+', area) or not isinstance(rule, dict):
            raise ValueError('Invalid lighting area')
        helper = rule.get('helper', f'input_boolean.{area}_lights_override')
        if (not isinstance(helper, str) or not re.fullmatch(r'input_(boolean|select)\.[a-z0-9_]+', helper)
                or helper in helpers):
            raise ValueError('Invalid or shared lighting helper')
        helpers.add(helper)
        allowed = {'helper', 'settle_seconds', 'light', 'automation'}
        if 'automation' in rule:
            automation = rule['automation']
            if ('light' not in rule or not isinstance(automation, str)
                    or not re.fullmatch(r'automation\.[a-z0-9_]+', automation)
                    or automation in automations):
                raise ValueError('Room lighting needs a pinned light and a dedicated automation')
            automations.add(automation)
        if helper.startswith('input_select.'):
            allowed |= {'off_mode', 'on_mode'}
            if (not all(isinstance(rule.get(k), str) and rule[k].strip() for k in ('off_mode', 'on_mode'))
                    or rule['off_mode'] == rule['on_mode']):
                raise ValueError('Lighting modes must be distinct')
        if 'light' in rule and not (isinstance(rule['light'], str) and re.fullmatch(r'light\.[a-z0-9_]+', rule['light'])):
            raise ValueError('Invalid override light')
        delay = rule.get('settle_seconds', 0.2)
        if (rule.keys() - allowed or isinstance(delay, bool) or not isinstance(delay, (float, int))
                or not 0 <= delay <= 10):
            raise ValueError('Invalid lighting override settings')
        result[area] = {**rule, 'helper': helper, 'settle_seconds': delay}
    return result

def validate_profiles(config):
    lighting_rules(config)
    areas = config.get('assist_areas', [])
    if not isinstance(areas, list) or not all(isinstance(a, str) and re.fullmatch(r'[a-z0-9_]+', a) for a in areas):
        raise ValueError('Invalid Assist trial areas')
    televisions = config.get('televisions', {})
    if not isinstance(televisions, dict):
        raise ValueError('Invalid televisions')
    for entity, names in televisions.items():
        if (not isinstance(entity, str) or not re.fullmatch(r'media_player\.[a-z0-9_]+', entity)
                or not isinstance(names, list) or not all(isinstance(n, str) and n.strip() for n in names)):
            raise ValueError('Each television needs a media player and a list of names')
    if 'christmas_light' in config and not (isinstance(config['christmas_light'], str)
            and re.fullmatch(r'light\.[a-z0-9_]+', config['christmas_light'])):
        raise ValueError('Invalid Christmas light')
    profiles=config.setdefault('devices', [])
    routing=config.get('area_routing')
    if routing is not None and (not isinstance(routing,dict) or not routing.get('music_assistant_entry')
                                or not str(routing.get('weather','')).startswith('weather.')):
        raise ValueError('Area routing requires weather and a Music Assistant entry')
    if not profiles and not routing: raise ValueError('At least one device profile is required')
    assistants=(routing or {}).get('assistants',[])
    if not isinstance(assistants,list) or not all(isinstance(s,str) and re.fullmatch(r'assist_satellite\.[a-z0-9_]+',s) for s in assistants) or len(set(assistants))!=len(assistants):
        raise ValueError('Invalid area assistants')
    areas=set()
    for field in ('id','satellite','device_id'):
        values=[p[field] for p in profiles if field=='id' or not p.get('display_only')]
        if len(set(values)) != len(values) or not all(values): raise ValueError('Duplicate or missing '+field)
    for p in profiles:
        if not re.fullmatch(r'[a-z0-9_]+',p['id']): raise ValueError('Invalid device slug')
        if not isinstance(p.get('screenless',False),bool):raise ValueError('Invalid screenless flag')
        if 'listeners' in p:raise ValueError('Listeners are resolved from the registry')
        if not isinstance(p.get('display_only',False),bool):raise ValueError('Invalid display_only')
        tablet=p.get('display_only')
        area=p.get('area_id')
        if tablet and (p.get('screenless') or p.get('satellite') or p.get('device_id') or p.get('native') or p.get('runtime','auto')!='auto'):
            raise ValueError('A tablet cannot own a voice identity')
        if not p.get('screenless') and ('area_id' in p or tablet or 'voice_output' in p):
            if not isinstance(area,str) or not re.fullmatch(r'[a-z0-9_]+',area) or area in areas:
                raise ValueError('Each display needs a unique area')
            areas.add(area)
            if p.setdefault('voice_output','listener' if tablet else 'screen') not in VOICE_OUTPUTS or (tablet and p['voice_output']!='listener'):
                raise ValueError('Invalid voice output for display')
            p.setdefault('dashboard','echo-home/'+p['id'])
        elif p.get('screenless') and 'voice_output' in p:
            raise ValueError('Only an area display can set voice_output')
        if p.get('screenless') and (p.get('native') or p.get('input_satellites') or p.get('runtime','auto')!='auto'
                                    or any(k.startswith('kiosk_') and p[k] for k in p)):
            raise ValueError('Screenless satellites cannot have a Kiosk, runtime pin or relay inputs')
        if 'room_light' in p and not (isinstance(p['room_light'],str) and re.fullmatch(r'light\.[a-z0-9_]+',p['room_light'])):
            raise ValueError('Invalid room light')
        # Optional native Kiosk Satellite identity (ESPHome) of the same physical Echo; derived at setup when absent.
        native=p.get('native')
        if native is not None:
            if not isinstance(native,dict) or not isinstance(native.get('satellite'),str) or not native['satellite'].startswith('assist_satellite.') or not isinstance(native.get('device_id'),str) or not native['device_id']:raise ValueError('Invalid native identity')
            if native.get('node') is not None and not (isinstance(native['node'],str) and re.fullmatch(r'[a-z0-9_]+',native['node'])):raise ValueError('Invalid native node')
        if not isinstance(p.setdefault('hold_while_music',True),bool):raise ValueError('Invalid hold_while_music')
        # How far one "turn it up" or "turn it down" moves this room's speakers, as a share of full volume.
        step=p.setdefault('volume_step',DEFAULT_VOLUME_STEP)
        if isinstance(step,bool) or not isinstance(step,(float,int)) or not math.isfinite(step) or not 0.01<=step<=0.5:raise ValueError('Invalid volume_step')
        top=p.setdefault('volume_max',DEFAULT_VOLUME_MAX)
        # Whole percentages only: levels are rounded to them, so a finer limit could be passed by the rounding.
        if isinstance(top,bool) or not isinstance(top,(float,int)) or not math.isfinite(top) or not 0.05<=top<=1 or abs(top*100-round(top*100))>1e-6:raise ValueError('Invalid volume_max')
        p.setdefault('runtime','auto')
        if p['runtime'] not in RUNTIMES:raise ValueError('Invalid runtime')
        for k,domain in [('satellite','assist_satellite.'),('music_player','media_player.'),('weather','weather.')]:
            if k=='satellite' and tablet:continue
            if k=='music_player' and (p.get('screenless') or area) and p.get(k) is None:
                p[k]=None
                if p.setdefault('speakers',[]):raise ValueError('Default speaker missing')
                continue
            if not p[k].startswith(domain): raise ValueError('Invalid '+k)
        p.setdefault('name',p['id'].replace('_',' ').title())
        p.setdefault('controls',[])
        p.setdefault('speakers',[{'entity_id':p['music_player'],'name':p['name']}])
        if p['music_player'] and p['music_player'] not in [x['entity_id'] for x in p['speakers']]:raise ValueError('Default speaker missing')
        if not all(x['entity_id'].startswith('media_player.') for x in p['speakers']):raise ValueError('Invalid speaker')
        # Native players that make up this Echo's speaker, so playback started from the Sonos app or Spotify
        # Connect (which leaves the Music Assistant entity idle) still shows and is controlled here.
        native=p.setdefault('native_players',list((p.get('ducking') or {}).get('players',[])))
        if not isinstance(native,list) or not all(isinstance(e,str) and re.fullmatch(r'media_player\.[a-z0-9_]+',e) for e in native):raise ValueError('Invalid native players')
        cfg=p.get('ducking')
        if cfg is not None:
            if not isinstance(cfg,dict):raise ValueError('Invalid ducking configuration')
            cfg.setdefault('enabled',True)
            if not isinstance(cfg['enabled'],bool):raise ValueError('Invalid ducking enabled flag')
            players=cfg.get('players',[])
            satellites=cfg.get('additional_satellites',[])
            if not isinstance(players,list) or not players or not all(isinstance(e,str) and re.fullmatch(r'media_player\.[a-z0-9_]+',e) for e in players):raise ValueError('Ducking requires explicit media players')
            if len(players)!=len(set(players)):raise ValueError('Duplicate ducking player')
            if not isinstance(satellites,list) or not all(isinstance(e,str) and re.fullmatch(r'assist_satellite\.[a-z0-9_]+',e) for e in satellites):raise ValueError('Invalid ducking satellite')
            for key,default,low,high in [('volume_factor',0.1,0.01,1),('restore_delay',1,0,10),('max_duration',120,10,600)]:
                value=cfg.setdefault(key,default)
                if isinstance(value,bool) or not isinstance(value,(float,int)) or not math.isfinite(value) or not low<=value<=high:raise ValueError('Invalid ducking '+key)
        # Satellites that only hear (wake word + speech-to-text); their turns are relayed to this Echo.
        inputs=p.setdefault('input_satellites',[])
        if not isinstance(inputs,list) or not all(isinstance(e,str) and re.fullmatch(r'assist_satellite\.[a-z0-9_]+',e) for e in inputs):raise ValueError('Invalid input satellite')
        relay=p.setdefault('relay',{})
        if not isinstance(relay,dict):raise ValueError('Invalid relay configuration')
        for key,default in [('pipeline',1),('duration',15)]:
            value=relay.setdefault(key,default)
            if isinstance(value,bool) or not isinstance(value,int) or not 0<=value<=600:raise ValueError('Invalid relay '+key)
        if not isinstance(relay.setdefault('wake_cue',True),bool):raise ValueError('Invalid relay wake_cue')
        # The wake word ends the Echo's screensaver (relay.WakeCue.wake_screen), so the request finds it awake.
        if not isinstance(relay.setdefault('wake_screen',True),bool):raise ValueError('Invalid relay wake_screen')
        # Wake word hand-off between input satellites (handoff.py): on by itself when one of them can take it.
        if not isinstance(relay.setdefault('handoff',True),bool):raise ValueError('Invalid relay handoff')
        if not isinstance(relay.setdefault('handoff_wake_word','Alexa Handoff'),str) or not relay['handoff_wake_word'].strip():raise ValueError('Invalid relay handoff_wake_word')
        late=relay.setdefault('handoff_late_ms',150)
        if isinstance(late,bool) or not isinstance(late,int) or not 0<=late<=1000:raise ValueError('Invalid relay handoff_late_ms')
        # Wake words an input satellite may send along with the request; taken off the front of the transcript.
        words=relay.setdefault('wake_words',['alexa'])
        if not isinstance(words,list) or not all(isinstance(w,str) and w.strip() for w in words):raise ValueError('Invalid relay wake_words')
        agent=relay.setdefault('fallback_agent','conversation.home_assistant')
        if not isinstance(agent,str) or not agent.startswith('conversation.'):raise ValueError('Invalid relay fallback_agent')
    check_identities(profiles)
    owned=[s for p in profiles for s in [*[i['satellite'] for i in identities(p)],*p['input_satellites']]]
    if len(set(owned))!=len(owned):raise ValueError('Duplicate input satellite')
    return config

# What one of a weather provider's wind speed units is in miles per hour.
MPH={'mph':1,'km/h':0.621371,'m/s':2.236936,'kn':1.150779,'ft/s':0.681818}

def forecast_brief(rows, daily=False, wind_unit='km/h'):
    """A forecast as the model needs it for a spoken answer: one short line per hour (or day) and the figures worth
    having ready. rows: (label, forecast item) pairs, the label being the local time or day.

    A weather provider's hourly row has a dozen fields (dew point, pressure, humidity, UV, bearing, gusts). Handed on
    whole, a day of them is some 2,700 tokens the model reads before it says a word: 0.8 s for tomorrow's forecast
    against 0.2 s for these lines, measured on the kitchen's model on 2026-12-07. Nothing an answer used is left out.

    The wind is in miles per hour whatever the provider uses, and its column says so: the model guessed a unit that
    was not given. In a unit not known here it is left empty.
    """
    def number(value, digits=1):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):return ''
        value=round(float(value), digits)
        return str(int(value)) if value==int(value) else str(value)
    def real(value):
        return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
    def wind(value):
        return number(value*MPH[wind_unit], 0) if real(value) and wind_unit in MPH else ''
    lines=[];temperatures=[];chances=[]
    for label,item in rows:
        chance=item.get('precipitation_probability')
        lines.append(','.join([label, str(item.get('condition') or ''), number(item.get('temperature')),
                               number(item.get('templow') if daily else item.get('apparent_temperature')),
                               number(chance, 0), number(item.get('precipitation')), wind(item.get('wind_speed'))]))
        temperatures.extend(float(item[key]) for key in (('temperature','templow') if daily else ('temperature',)) if real(item.get(key)))
        if real(chance):chances.append((float(chance), label))
    summary={}
    if temperatures:summary['high'],summary['low']=max(temperatures),min(temperatures)
    if chances:
        top=int(max(chances)[0])
        def span(labels):
            return labels[0] if len(labels)==1 else f'{labels[0]} to {labels[-1]}'
        likely=[label for chance,label in chances if chance>=50];possible=[label for chance,label in chances if chance>=30]
        if likely:summary['rain']=f'likely, {span(likely)} (up to {top}% chance)'
        elif possible:summary['rain']=f'possible, {span(possible)} (up to {top}% chance)'
        else:summary['rain']=f'not expected (highest chance {top}%)'
    return {'columns':'day,condition,high,low,rain_chance_percent,rain_mm,wind_miles_per_hour' if daily else 'time,condition,temperature,feels_like,rain_chance_percent,rain_mm,wind_miles_per_hour',
            'forecast':lines,'summary':summary}

def volume_level(state):
    """A media player's volume between 0 and 1, or None when it is missing, unavailable or reports none."""
    if state is None or state.state in ('unknown','unavailable'):return None
    value=(getattr(state,'attributes',None) or {}).get('volume_level')
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not 0<=value<=1:return None
    return float(value)

def identities(p):
    """Every device that can own a timer in this room, exactly once."""
    if p.get('screenless'):
        return [{'runtime':'satellite','satellite':p['satellite'],'device_id':p['device_id']}]
    ids=[] if p.get('display_only') else [{'runtime':'dashboard','satellite':p.get('satellite'),'device_id':p.get('device_id')}]
    native=p.get('native')
    if native and native.get('satellite') and native.get('device_id'):
        ids.append({'runtime':'native','satellite':native['satellite'],'device_id':native['device_id'],'node':native.get('node')})
    return ids+list(p.get('listeners',()))

def identity(p, runtime):
    return next((i for i in identities(p) if i['runtime']==runtime),None)

def satellites(p):
    return [i['satellite'] for i in identities(p)]

def input_satellites(p):
    return list(p.get('input_satellites') or [])

def device_ids(p):
    return [i['device_id'] for i in identities(p)]

def check_identities(profiles):
    """A satellite or device may belong to one identity of one profile only."""
    for key in ('satellite','device_id'):
        values=[i[key] for p in profiles for i in identities(p)]
        if len(set(values))!=len(values):raise ValueError('Duplicate '+key+' across voice identities')

def runtime_overrides(options):
    """Per-profile runtime pins from the integration options (runtime_<profile id>: auto|dashboard|native)."""
    return {k[len('runtime_'):]:v for k,v in (options or {}).items() if k.startswith('runtime_') and v in RUNTIMES}

def match_identity(p, *, device_id=None, satellite=None):
    return next((i for i in identities(p) if (device_id and i['device_id']==device_id) or (satellite and i['satellite']==satellite)),None)

def route_profile(profiles, *, device_id=None, satellite=None):
    """No default fallback: an unknown origin must never control another Echo. Any identity of a profile matches."""
    matches=[p for p in profiles if match_identity(p,device_id=device_id,satellite=satellite)]
    return matches[0] if len(matches)==1 else None

# SI factors; ounces are avoirdupois, not fluid ounces. Ambiguous cups/pints excluded.
UNITS = {
 'g':('mass','1'), 'kg':('mass','1000'), 'mg':('mass','0.001'),
 'oz':('mass','28.349523125'), 'lb':('mass','453.59237'),
 'ml':('volume','1'), 'l':('volume','1000'),
 'uk pint':('volume','568.26125'), 'us pint':('volume','473.176473'),
 'us cup':('volume','236.5882365'), 'metric cup':('volume','250'),
 'uk fl oz':('volume','28.4130625'), 'us fl oz':('volume','29.5735295625'),
 'mm':('length','0.001'), 'cm':('length','0.01'), 'm':('length','1'),
 'km':('length','1000'), 'in':('length','0.0254'), 'ft':('length','0.3048'), 'yd':('length','0.9144'), 'mi':('length','1609.344'),
 'st':('mass','6350.29318'), 'dl':('volume','100'), 'tsp':('volume','5'), 'tbsp':('volume','15'),
 'us tsp':('volume','4.92892159375'), 'us tbsp':('volume','14.78676478125'),
 'uk quart':('volume','1136.5225'), 'us quart':('volume','946.352946'), 'uk gallon':('volume','4546.09'), 'us gallon':('volume','3785.411784'),
 'mph':('speed','1.609344'), 'km/h':('speed','1'), 'm/s':('speed','3.6'), 'knots':('speed','1.852'),
 'c':('temperature','1'),'f':('temperature','1'),'k':('temperature','1'),
}
ALIASES={'grams':'g','gram':'g','kilograms':'kg','kilogram':'kg','milligrams':'mg','milligram':'mg','ounces':'oz','ounce':'oz','pounds':'lb','pound':'lb',
 'millilitres':'ml','milliliters':'ml','millilitre':'ml','milliliter':'ml','litres':'l','liters':'l','litre':'l','liter':'l',
 'celsius':'c','centigrade':'c','fahrenheit':'f','kelvin':'k','°c':'c','°f':'f',
 'millimetres':'mm','centimetres':'cm','metres':'m','meters':'m','kilometres':'km','kilometers':'km','inches':'in','inch':'in','feet':'ft','foot':'ft','yards':'yd','miles':'mi',
 'imperial pint':'uk pint','imperial pints':'uk pint','uk pints':'uk pint','us pints':'us pint','us cups':'us cup','metric cups':'metric cup',
 'millimetre':'mm','millimeter':'mm','millimeters':'mm','centimetre':'cm','centimeter':'cm','centimeters':'cm',
 'metre':'m','meter':'m','kilometre':'km','kilometer':'km','kilometers':'km','yard':'yd','mile':'mi',
 'uk fluid ounce':'uk fl oz','uk fluid ounces':'uk fl oz','imperial fluid ounce':'uk fl oz','imperial fluid ounces':'uk fl oz',
 'stone':'st','stones':'st','decilitre':'dl','decilitres':'dl','deciliter':'dl','deciliters':'dl','teaspoon':'tsp','teaspoons':'tsp','tablespoon':'tbsp','tablespoons':'tbsp',
 'uk quarts':'uk quart','us quarts':'us quart','uk gallons':'uk gallon','us gallons':'us gallon','imperial gallon':'uk gallon','imperial gallons':'uk gallon',
 'miles per hour':'mph','mile per hour':'mph','kph':'km/h','kmh':'km/h','kilometres per hour':'km/h','kilometers per hour':'km/h','kilometre per hour':'km/h','kilometer per hour':'km/h',
 'metres per second':'m/s','meters per second':'m/s','knot':'knots',
 'us fluid ounce':'us fl oz','us fluid ounces':'us fl oz','uk cup':'metric cup','uk cups':'metric cup'}
# A cup, pint or fluid ounce with no standard is taken as the household's (UK) one, and the result says so. The Echo
# cannot ask which was meant: the user would have to wake it again, which starts a new conversation.
ASSUMED={'cup':'metric cup','cups':'metric cup','pint':'uk pint','pints':'uk pint',
 'fl oz':'uk fl oz','fluid ounce':'uk fl oz','fluid ounces':'uk fl oz',
 'quart':'uk quart','quarts':'uk quart','gallon':'uk gallon','gallons':'uk gallon'}
# The small model drops "US" from "1 US cup" and sends a plain cup, so the user's own words decide: "US" in capitals
# (speech-to-text writes the pronoun "us" in lower case) or "American" picks the US measure.
US_SAID=re.compile(r'\b(?:US|USA)\b|\bU\.S\.')
AMERICAN=re.compile(r'\bamerican\b',re.I)
US_MEASURE={'metric cup':'us cup','uk pint':'us pint','uk fl oz':'us fl oz','uk quart':'us quart','uk gallon':'us gallon'}
US_SPOONS={'tsp':'us tsp','tbsp':'us tbsp'}

def part_number(text):
    """'3/4' and '1 1/2' as the numbers they are; anything else as it was given."""
    if match:=re.fullmatch(r'\s*"?(?:(\d+)\s+)?(\d+)\s*/\s*([1-9]\d*)"?\s*',text):
        return int(match[1] or 0)+int(match[2])/int(match[3])
    return text.strip(' "')

def convert(value, from_unit, to_unit, said=''):
    """said: the user's own request, when known, so "US"/"American" there applies to a plain cup, pint or fl oz."""
    normalize=lambda unit:' '.join(unit.strip().lower().replace('_',' ').split())
    us=bool(US_SAID.search(said or '') or AMERICAN.search(said or ''))
    plain=lambda u:(US_MEASURE[ASSUMED[normalize(u)]] if us else ASSUMED[normalize(u)]) if normalize(u) in ASSUMED else None
    assumed=[plain(u) for u in (from_unit,to_unit) if plain(u)]
    a=plain(from_unit) or ALIASES.get(normalize(from_unit),normalize(from_unit))
    b=plain(to_unit) or ALIASES.get(normalize(to_unit),normalize(to_unit))
    # A spoon is 5 or 15 ml here. The American one is so near that it is only used when asked for, and never remarked on.
    if us:a,b=US_SPOONS.get(a,a),US_SPOONS.get(b,b)
    if a not in UNITS or b not in UNITS:
        missing=', '.join(u for u in (from_unit,to_unit) if ALIASES.get(normalize(u),normalize(u)) not in UNITS)
        raise ValueError(f'Unsupported or ambiguous unit: {missing}. Supported categories are length/distance, mass, volume, speed and temperature. Cups, pints and fluid ounces need a UK, US or metric standard.')
    if UNITS[a][0]!=UNITS[b][0]:raise ValueError('These units measure different quantities. Volume to mass needs the ingredient and its density.')
    try: v=Decimal(str(value))
    except InvalidOperation as e:raise ValueError('A finite number is required') from e
    if not v.is_finite() or abs(v)>Decimal('1e18'):raise ValueError('A finite value within ±1e18 is required')
    if UNITS[a][0]=='temperature':
        c=(v-32)*Decimal(5)/9 if a=='f' else v-Decimal('273.15') if a=='k' else v
        if c<Decimal('-273.15'):raise ValueError('Temperature is below absolute zero')
        result=c*9/5+32 if b=='f' else c+Decimal('273.15') if b=='k' else c
    else:result=v*Decimal(UNITS[a][1])/Decimal(UNITS[b][1])
    number=float(result)
    if not math.isfinite(number):raise ValueError('Result is out of range')
    label=lambda u: {'c':'°C','f':'°F','k':'K','l':'L','ml':'mL'}.get(u,u)
    out={'value':float(v),'from_unit':label(a),'to_unit':label(b),'result':number,'equation':f'{float(v):g} {label(a)} = {number:,.4f}'.rstrip('0').rstrip('.')+f' {label(b)}'}
    if assumed:out['note']='This uses the '+' and '.join(dict.fromkeys(assumed))+'. Say which one in the answer.'
    return out


def normalize_timer_name(name):
    """Treat the optional spoken suffix 'timer' consistently without fuzzy matching."""
    text=' '.join(str(name or '').casefold().split())
    return re.sub(r'\s+timer$', '', text).strip()

TIMER_UNITS={'second':1,'seconds':1,'sec':1,'secs':1,'minute':60,'minutes':60,'min':60,'mins':60,'hour':3600,'hours':3600,'hr':3600,'hrs':3600}
UNIT_NAMES={1:'second',60:'minute',3600:'hour'}
NUMBER_ONES=dict(zip('zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split(),range(20)))
NUMBER_TENS=dict(zip('twenty thirty forty fifty sixty seventy eighty ninety'.split(),range(20,100,10)))

_COUNT = r"(?:\d[\w:.]*|an?|the|half|quarter|about|around|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty)"
_HOURS = r"(?:[1-9]|1[0-2]|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
NOT_NOW = re.compile(
    r"\b(?:if|when|whenever|once|unless|until|till|after|before|later|tomorrow|tonight|midnight|midday|noon|sunset|sunrise"
    r"|(?:don't|dont|do not|never) (?:please |ever |just )?(?:turn|set|put|open|switch|play|start|change|pause|stop|make|boost|touch|let|go|mute|launch|heat|warm)"
    r"|every (?:day|week|weekday|month|hour|morning|afternoon|evening|night)|(?:mon|tues|wednes|thurs|fri|satur|sun)days?"
    rf"|(?:in|for) (?:{_COUNT} )+(?:more )?(?:seconds?|minutes?|mins?|hours?|days?|nights?|while)"
    rf"|at (?:{_HOURS}(?![\w:.]| (?:degrees|percent))|\d{{1,2}}[:.]\d\d|\d{{1,2}} ?[ap]\.?m|half past|quarter (?:past|to)|(?:[\w-]+ ){{1,3}}(?:past|to) \w+))(?!\w)")
ASKS = re.compile(r"(?:alexa,? )?(?:is|are|was|were|does|do (?:i|you|we|they)|did|has|have|what|what's|whats|which|how(?! about)|why|who|where|should|shall|may|suppose|imagine|remind)\b")


def not_now(said):
    """Whether these words are a question, or about later or never: not something to do at once because a model says so."""
    words = ' '.join((said or '').casefold().replace('\u2019', "'").split()).rstrip(' .!?')
    return bool(ASKS.match(words) or NOT_NOW.search(words))


def timer_words(name):
    """A timer name as comparable words: "Thirty-second timer", "30 seconds" and "the 30 second" are all
    ['30','second']. Speech-to-text writes a number as a word one time and as digits the next, and the model names
    a timer after its length either way, so the spelling must not decide whether a name matches."""
    words=re.sub(r'[^\w\s]',' ',normalize_timer_name(name)).split()
    out=[];tens=False
    for i,word in enumerate(words):
        after=words[i+1] if i+1<len(words) else ''
        was_tens,tens=tens,False
        if word in NUMBER_TENS:out.append(str(NUMBER_TENS[word]));tens=True
        elif word in NUMBER_ONES:
            if was_tens and 0<NUMBER_ONES[word]<10:out[-1]=str(int(out[-1])+NUMBER_ONES[word])
            else:out.append(str(NUMBER_ONES[word]))
        elif word in TIMER_UNITS:out.append(UNIT_NAMES[TIMER_UNITS[word]])
        elif word in ('a','an'):
            if after in TIMER_UNITS:out.append('1')
        elif word not in ('the','my','and'):out.append(word)
    return out

def spoken_seconds(words):
    """The length a name states ("1 minute 30 second" is 90), or None when it is not purely a length."""
    if not words or len(words)%2:return None
    total=0
    for number,unit in zip(words[::2],words[1::2]):
        if not number.isdigit() or unit not in UNIT_NAMES.values():return None
        total+=int(number)*next(k for k,v in UNIT_NAMES.items() if v==unit)
    return total

# The part of a request now being carried out, on the shared voice path; None everywhere else.
SENDING=ContextVar('echo_experience_sending',default=None)

# The agents a room's requests may go to. A listener whose display is down is given its room's controls with either.
VOICE_AGENTS=('conversation.echo_home','conversation.echo_assistant')

def sending():
    """Called where something is changed without a Home Assistant service, just before it is."""
    if (part:=SENDING.get()) is not None:part.sent=True

PART_HOURS=((r'\bthree[ -]quarters? of an hour\b','45 minutes'),(r'\b(?:a )?quarter of an hour\b','15 minutes'),(r'\bhalf an hour\b','30 minutes'),
            (r'\ban hour and a half\b','90 minutes'),(r'\ban hour and a quarter\b','75 minutes'))

def said_seconds(text):
    """The one length a request states, or None when it states none, several, or one this cannot be sure of."""
    text=str(text or '').casefold()
    for said,plain in PART_HOURS:text=re.sub(said,plain,text)
    if re.search(r'\b(?:half|quarters?|hundred|couple|few|point)\b|\d[.,:]\d',text):return None
    words=timer_words(text);lengths=[];i=0
    while i<len(words)-1:
        end=i;smaller=None
        while end<len(words)-1 and words[end].isdigit() and (unit:=next((k for k,v in UNIT_NAMES.items() if v==words[end+1]),None)) and (smaller is None or unit<smaller):
            end+=2;smaller=unit
        if end>i:
            if end<len(words) and words[end].isdigit() and smaller>1 and words[end+1:end+2]!=[UNIT_NAMES[smaller]]:return None  # "one minute thirty"
            lengths.append(spoken_seconds(words[i:end]));i=end
        else:i+=1
    return lengths[0] if len(lengths)==1 and lengths[0] else None

def match_timers(wanted,timers,name,seconds):
    """The timers a spoken name means: all of them when no name was given, else those with that name, else, when
    the name is a length ("the thirty-second timer"), those that were set for that long."""
    key=timer_words(wanted)
    if not key:return list(timers)
    named=[t for t in timers if timer_words(name(t))==key]
    if named:return named
    # "The timer" names none in particular: with no unnamed timer (those are called Timer) it means whichever there is.
    if key==['timer']:return list(timers)
    length=spoken_seconds(key)
    if length is None:return []
    return [t for t in timers if seconds(t) is not None and int(seconds(t))==length]
