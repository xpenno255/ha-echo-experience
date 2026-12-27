"""What a TV shows and whether it plays: apps, inputs, pause, play and sound. Switching it on and off is in power.py.

"Put YouTube on" is read here from the words alone. Which apps and inputs there really are is up to the TV: its own
source list decides, once it is on.
"""
import asyncio
import re
import time
from dataclasses import dataclass

from homeassistant.components.media_player import MediaPlayerEntityFeature as Feature
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .offline import Offline, name_of
from .power import normalize, televisions

# As it is spoken: other ways it is said, or written in a TV's own list. All as `normalize` leaves them.
THINGS = {
    'YouTube': ('youtube', 'you tube'),
    'BBC iPlayer': ('bbc iplayer', 'iplayer', 'i player', 'bbc i player', 'the iplayer', 'eye player'),
    'Netflix': ('netflix', 'net flix'),
    'Prime Video': ('prime video', 'amazon prime', 'amazon prime video', 'amazon video', 'prime'),
    'Disney Plus': ('disney', 'disney plus'),
    'Channel 4': ('channel 4', 'channel four', 'all 4', 'all four', '4od'),
    'ITVX': ('itvx', 'itv x', 'itv', 'itv hub'),
    'Channel 5': ('my5', 'my 5', 'channel 5', 'channel five'),
    'Plex': ('plex', 'plxnative'),
    'Apple TV': ('apple tv', 'apple tv plus'),
    'NOW': ('now tv',),
    'LG Channels': ('lg channels',),
    'live TV': ('live tv', 'normal tv', 'freeview', 'tv'),
    'the Nintendo Switch': ('nintendo switch', 'switch', 'nintendo'),
    'the SHIELD': ('shield', 'nvidia shield', 'shield tv', 'nvidia'),
    'the web browser': ('web browser', 'browser', 'internet'),
    'Spotify': ('spotify',),
}
# Words that mean something else unless a TV is named with them.
WEAK = {'switch', 'tv', 'browser', 'internet', 'spotify', 'prime', 'nintendo', 'nvidia'}
# Boxes that sleep by themselves: they are woken together with the TV's input for them.
BOXES = {'the SHIELD': 'shield'}
KNOWN = {alias: name for name, aliases in THINGS.items() for alias in aliases}
NUMBERS = {'one': '1', 'two': '2', 'three': '3', 'four': '4'}

_THING = '|'.join(sorted(map(re.escape, KNOWN), key=len, reverse=True)) + r'|hdmi(?: input)?(?: (?:\d|one|two|three|four))?'
_TV = r'(?:(?:[a-z0-9]+ ){0,3}?tv(?: in (?:the )?[a-z0-9]+(?: [a-z0-9]+)?)?)'
_LEAD = r'(?:(?:(?:can|could|would) you|(?:can|could) we|i (?:d|would) like to|i want to|let ?s) )?(?:please )?'
_SOFT = r'(?: (?:a (?:bit|little|little bit|lot)|please|slightly))?'
OPEN = re.compile(
    rf'{_LEAD}(?:open|launch|start|load|show(?: me)?|bring up|go to|switch(?: over)? to|change to|put on|turn on|switch on|watch|play|put)'
    rf'(?: the)? (?P<thing>{_THING})(?: (?:app|input))?(?: (?:up|back on|on))?(?: (?:on|in|to)(?: the| my)? (?P<tv>{_TV})|(?: on)? in(?: the)? (?P<room>[a-z0-9]+(?: [a-z0-9]+)?))?')
TURN_TO = re.compile(
    rf'{_LEAD}(?:switch|change|put|set|turn|move|flip)(?: the| my)? (?P<tv>{_TV})(?: over| input| source)?(?: back)? (?:to|onto|on to|on)(?: the)? (?P<thing>{_THING})(?: (?:app|input))?')
SCREEN = r'film|movie|programme|program|episode'
HOLD = re.compile(
    rf'{_LEAD}(?P<verb>pause|play|resume|unpause|un pause|continue|stop)(?: (?:the|my|this))? (?:(?P<tv>{_TV})|(?P<thing>{SCREEN}|{_THING})(?: on(?: the| my)? (?P<on>{_TV}))?)')
SOUND = (
    re.compile(rf'{_LEAD}(?:turn|put)(?: the| my)? (?P<tv>{_TV})(?: volume| sound)? (?P<way>up|down){_SOFT}'),
    re.compile(rf'{_LEAD}turn (?P<way>up|down)(?: the| my)? (?P<tv>{_TV})(?: volume| sound)?{_SOFT}'),
    re.compile(rf'(?:the )?(?P<tv>{_TV})(?: volume)? (?P<way>up|down|louder|quieter)'),
    re.compile(rf'{_LEAD}(?P<way>mute|unmute|un mute|silence)(?: the| my)? (?P<tv>{_TV})'),
)
# Words that name neither the music nor the TV.
HOLD_IT = {**dict.fromkeys(('pause', 'pause it', 'pause that', 'pause this'), 'pause'),
           **dict.fromkeys(('play', 'resume', 'resume it', 'unpause', 'unpause it', 'un pause', 'continue', 'carry on', 'play it'), 'play')}
WAYS = {'louder': 'up', 'quieter': 'down', 'un mute': 'unmute', 'silence': 'mute'}
ACTIONS = ('open', 'pause', 'play', 'up', 'down', 'mute', 'unmute')
ON_WAIT = 40
LISTING = 15
SETTLE = 1.5
CONFIRM = 4
# Home Assistant looks for a TV that is off once in ten seconds or more: far too seldom for one just switched on.
LOOKED_FOR = ('webostv', 'samsungtv')
LOOK_EVERY = 0.5
LOOK_FOR = 30
# A TV that has just come on may miss the first request, or go back to what it showed last.
FRESH = (1.5, 3, CONFIRM)
STEADY = 3


class Told(Offline):
    """Nothing was done, and this is why: said as it is."""


@dataclass(frozen=True)
class Ask:
    action: str
    tv: str | None = None  # as `power.televisions` takes it; None is the TV of the room
    thing: str | None = None


def thing_of(words):
    """The name of an app or input in THINGS, or "HDMI 2"; None when it is neither."""
    words = words.removeprefix('the ')
    if words.startswith('hdmi'):
        number = words.replace(' input', '').removeprefix('hdmi').strip()
        return f'HDMI {NUMBERS.get(number, number)}'.strip()
    return KNOWN.get(words)


def request(text):
    """The Ask of a whole request about what a TV shows or plays, or None."""
    words = normalize(text).removeprefix('alexa ')
    words = re.sub(r'(?: (?:please|thanks|now))+$', '', words)
    m = TURN_TO.fullmatch(words) or OPEN.fullmatch(words)
    # Without a TV beside it: "turn on the TV in the study", "turn on the switch in the hall".
    if m and (m['tv'] or m['thing'] not in WEAK):
        parts = m.groupdict()
        room = parts.get('room')
        if not m['tv'] and not room and re.match(rf'{_LEAD}play\b', words) and thing_of(m['thing']) in ('Disney Plus', 'Channel 4', 'Channel 5', 'NOW'):
            return None  # "play Disney" may as well be music
        tv = parts['tv'] or (f'{room} tv' if room and room not in ('here', 'this room') else None)
        return Ask('open', tv, thing_of(parts['thing']))
    for form in SOUND:
        if m := form.fullmatch(words):
            return None if thing_of(m['tv']) not in (None, 'live TV') else Ask(WAYS.get(m['way'], m['way']), m['tv'])
    if m := HOLD.fullmatch(words):
        if m['thing'] in WEAK:
            return None
        app = m['tv'] and thing_of(m['tv']) not in (None, 'live TV')  # "pause Apple TV"
        return Ask('pause' if m['verb'] in ('pause', 'stop') else 'play', None if app else m['tv'] or m['on'])
    return None


def from_model(args):
    """The same from the model's arguments, for wordings `request` does not know."""
    app = normalize(str(args.get('app') or ''))
    action = args.get('action') or ('open' if app else None)
    if action not in ACTIONS or action == 'open' and not app:
        raise ValueError('Say what to put on, like put YouTube on the TV.')
    tv = normalize(str(args.get('tv') or '')) or None
    if tv and 'tv' not in tv.split():
        tv += ' tv'
    return Ask(action, tv, (thing_of(app) or str(args['app']).strip()) if action == 'open' else None)


def listed(name):
    """What an entry of a TV's own list is called here: "SHIELD Game Console" is the SHIELD."""
    words = normalize(re.split(r' [-\u2013] ', name)[0]).removesuffix(' game console')
    return thing_of(words) or name


def pick(sources, thing):
    """The TV's own name for this app or input, or None."""
    wanted = thing.casefold()
    found = [s for s in sources if listed(s).casefold() == wanted]
    if not found and thing == 'HDMI':
        found = [s for s in sources if listed(s).startswith('HDMI')]
    return found[0] if len(found) == 1 or found and thing != 'HDMI' else None


class Television:
    """Carries out an Ask. sources remembers what each TV offers, as a TV that is off does not say."""

    def __init__(self, hass, runtime, sleep=asyncio.sleep, clock=time.monotonic):
        self.hass, self.runtime, self.sleep, self.clock = hass, runtime, sleep, clock
        self.sources, self.locks, self.looks = {}, {}, {}

    def find(self, ask, local):
        names = televisions(self.hass, self.runtime.televisions, ask.tv or 'tv', local)
        if len(names) == 1:
            return names[0]
        example = f'put {ask.thing} on' if ask.action == 'open' else {'up': 'turn up', 'down': 'turn down'}.get(ask.action, ask.action)
        raise Told(f'Say which TV, like {example} the living room TV.' if not ask.tv or ask.tv == 'tv' else "I don't know that TV.")

    def meant(self, p, area, action):
        """Whether "pause" or "play" alone is about the TV of this room, not about music."""
        found = televisions(self.hass, self.runtime.televisions, 'tv', area)
        if len(found) != 1 or not self.is_on(found[0]):
            return False
        players = [s for e in [*self.runtime.volume_players(p), self.runtime.playback_target(p)] if e and (s := self.hass.states.get(e))] \
            if p.get('music_player') else []
        # Speakers that give out the TV's sound say that they are playing, with the TV as their source.
        if any(str(s.attributes.get('source') or '').casefold() == 'tv' for s in players):
            return True
        if any(s.state in ('playing', 'buffering') for s in players):
            return False
        if action == 'pause':
            return True
        paused = [s for s in players if s.state == 'paused']
        return not paused or self.hass.states.get(found[0]).last_changed > max(s.last_changed for s in paused)

    def name(self, entity):
        """ "the Study TV": by its room, as makers' names are not what anyone says."""
        for area, label in self.runtime_areas():
            if area == self.area(entity):
                return f'the {label} TV'
        return f'the {name_of(self.hass, entity)}'

    def runtime_areas(self):
        from .assist import area_names  # here, as it uses power, which this module does too
        return area_names(self.hass)

    def area(self, entity):
        registry = er.async_get(self.hass)
        entry = registry.async_get(entity)
        return er.async_get_effective_area_id(self.hass, entry) if entry else None

    def is_on(self, entity):
        state = self.hass.states.get(entity)
        return bool(state) and state.state not in ('off', 'standby', 'unavailable', 'unknown')

    def offered(self, entity):
        """The TV's apps and inputs: the present list while it is on, else the last one seen (or None)."""
        state = self.hass.states.get(entity)
        if self.is_on(entity) and (found := state.attributes.get('source_list')):
            self.sources[entity] = list(found)
        return self.sources.get(entity)

    def showing(self, entity):
        source = self.hass.states.get(entity).attributes.get('source')
        return listed(source) if source else None

    def box(self, entity, thing):
        """The media player of a box on this TV, when it can be woken or paused by itself."""
        if not (word := BOXES.get(thing)):
            return None
        registry, area = er.async_get(self.hass), self.area(entity)
        found = [e.entity_id for e in registry.entities.values()
                 if e.platform == 'androidtv_remote' and e.entity_id.startswith('media_player.') and not e.disabled_by
                 and word in e.entity_id and er.async_get_effective_area_id(self.hass, e) == area]
        state = self.hass.states.get(found[0]) if len(found) == 1 else None
        return found[0] if state and state.state not in ('unavailable', 'unknown') else None

    async def call(self, service, entity, context, **data):
        await self.hass.services.async_call('media_player', service, {'entity_id': entity, **data}, blocking=True, context=context)

    async def turn_on(self, entity, context):
        """Switch it on, and have Home Assistant notice as soon as it answers."""
        look = self.looks.get(entity)
        if look is None or look.done():
            look = self.looks[entity] = self.hass.async_create_background_task(self.look(entity), 'Echo looks for a TV')
        try:
            await self.call('turn_on', entity, context)
        except BaseException:
            look.cancel()
            raise

    async def look(self, entity):
        until = self.clock() + LOOK_FOR
        while not self.is_on(entity) and self.clock() < until:
            # Asked for anew each time, as the integration may be reloaded meanwhile.
            entry = er.async_get(self.hass).async_get(entity)
            if not entry or entry.platform not in LOOKED_FOR:
                return
            config = self.hass.config_entries.async_get_entry(entry.config_entry_id)
            refresh = getattr(getattr(config, 'runtime_data', None), 'async_refresh', None)
            if refresh:
                await refresh()  # not `update_entity`: that is held back to once in ten seconds as well
            await self.sleep(LOOK_EVERY)

    def supports(self, entity, feature):
        return bool(self.hass.states.get(entity).attributes.get('supported_features', 0) & feature)

    # ---- apps and inputs ------------------------------------------------------------------------
    def check_open(self, entity, thing):
        """Before anything is switched on. Raises Told when this TV is known not to have it."""
        if not self.supports(entity, Feature.SELECT_SOURCE):
            raise Told(f'{self.name(entity)[0].upper()}{self.name(entity)[1:]} cannot be switched to that.')
        offered = self.offered(entity)
        # A TV that has just come on lists its inputs first and its apps later.
        if offered and len(offered) > 3 and pick(offered, thing) is None and not self.waking(entity):
            raise Told(f'There is no {thing.removeprefix("the ")} on {self.name(entity)}.')

    def waking(self, entity):
        """Whether it came on so recently that its list may not be complete yet."""
        since = getattr(self.hass.states.get(entity), 'last_changed', None)
        return bool(since) and self.is_on(entity) and (dt_util.utcnow() - since).total_seconds() < ON_WAIT

    async def open(self, entity, thing, context):
        async with self.locks.setdefault(entity, asyncio.Lock()):
            box = self.box(entity, thing)
            wake = [self.call('turn_on', box, context)] if box and self.hass.states.get(box).state == 'off' else []
            fresh = not self.is_on(entity)
            if fresh:
                wake.append(self.turn_on(entity, context))
            await asyncio.gather(*wake)
            if fresh:
                # It lists its inputs before its apps, and starts with whatever it showed last.
                await self.wait(lambda: self.is_on(entity) and pick(self.offered(entity) or (), thing), ON_WAIT)
                if not self.is_on(entity):
                    raise ValueError('The TV did not come on')
                if not self.tells(entity):
                    await self.sleep(SETTLE)  # whether it took the request will not be known
            elif self.waking(entity):
                await self.wait(lambda: pick(self.offered(entity) or (), thing), LISTING)
            source = pick(self.offered(entity) or (), thing)
            if source is None:
                raise ValueError('The TV does not offer that')
            shown = lambda: self.is_on(entity) and self.showing(entity) == listed(source)
            before = self.showing(entity)
            for seconds in FRESH if fresh and self.tells(entity) else (CONFIRM, CONFIRM):
                if not shown():
                    await self.call('select_source', entity, context, source=source)
                    await self.wait(shown, seconds)
                if not shown():
                    if not self.tells(entity):
                        return
                    continue
                if not fresh or before == listed(source):
                    return
                await self.wait(lambda: not shown(), STEADY)
                if shown() or not self.is_on(entity) or self.showing(entity) != before:
                    return  # it stayed, or someone chose something else
            if not shown():
                raise ValueError('The TV shows something else')

    def tells(self, entity):
        """Whether this TV says what it shows. An LG on its home screen names no source, but still the app."""
        attributes = self.hass.states.get(entity).attributes
        return bool(attributes.get('source') or attributes.get('app_id'))

    async def wait(self, done, seconds):
        until = self.clock() + seconds
        while not done() and self.clock() < until:
            await self.sleep(0.1)

    # ---- playing and sound -----------------------------------------------------------------------
    def check_on(self, entity):
        if not self.is_on(entity):
            raise Told(f'{self.name(entity)[0].upper()}{self.name(entity)[1:]} is off.')

    async def hold(self, entity, action, context):
        box = self.box(entity, self.showing(entity))
        feature = Feature.PAUSE if action == 'pause' else Feature.PLAY
        target = box if box and self.supports(box, feature) else entity
        if not self.supports(target, feature):
            raise Told(f'{self.name(entity)[0].upper()}{self.name(entity)[1:]} cannot be paused from here.')
        await self.call('media_' + action, target, context)

    async def sound(self, entity, action, context):
        state = self.hass.states.get(entity)
        # With the sound going out to speakers, the TV's own level changes nothing: the room's speakers are meant.
        room = next((p for p in self.runtime.profiles if p.get('area_id') == self.area(entity) and p.get('music_player')), None)
        if str(state.attributes.get('sound_output') or '').startswith(('external', 'bt_', 'lineout')) and room:
            if action in ('up', 'down'):
                return await self.runtime.step_volume(room, 1 if action == 'up' else -1, None, context)
            for player in self.runtime.volume_players(room, None):
                await self.call('volume_mute', player, context, is_volume_muted=action == 'mute')
            return None
        if action in ('mute', 'unmute'):
            return await self.call('volume_mute', entity, context, is_volume_muted=action == 'mute')
        level = state.attributes.get('volume_level')
        if isinstance(level, (int, float)) and self.supports(entity, Feature.VOLUME_SET):
            moved = min(1.0, max(0.0, round(level + (0.05 if action == 'up' else -0.05), 2)))
            return await self.call('volume_set', entity, context, volume_level=moved)
        for _ in range(3):
            await self.call('volume_' + action, entity, context)
        return None
