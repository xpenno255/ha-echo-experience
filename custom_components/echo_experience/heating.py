"""The heating of a room and the hot water boost, from the words that were said.

A room's heating is the exposed climate entity that carries the room's name, or is in the room. The boost is an exposed
script by its name: "Boost hot water", and "Short boost hot water" and "Cancel hot water boost" where there are any.
"""
import re
from dataclasses import dataclass

from . import assist
from .core import NUMBER_ONES, NUMBER_TENS, timer_words
from .offline import Offline, unusable

STEP = 1.0
# How long the two scripts run, in minutes. A length that is neither gets the nearer one, and is told so.
FULL, SHORT = 60, 30

_WORDS = '|'.join((*NUMBER_TENS, *NUMBER_ONES))
_NUM = rf'(?:\d{{1,3}}(?:\.\d+)?|(?:{_WORDS})(?:[ -](?:{_WORDS}))?)(?: and a half| point five)?'
_DEGREES = r'(?: ?(?:degrees?|°)(?: ?(?:c|celsius|centigrade))?)'
_ROOM = r"(?!(?:up|down|the|in) )[a-z0-9]+(?: [a-z0-9]+)?"
_HEAT = r'(?:heating|heat|thermostat|radiators?|temperature)'
_SUBJECT = rf"(?:the )?(?:{_HEAT}(?: in here| here| in this room| in (?:the )?(?P<in>{_ROOM}?))?|(?P<of>{_ROOM}?)(?:'s)? {_HEAT})"
_LEAD = r'(?:alexa,? )?(?:(?:can|could|would) you )?(?:please )?'
_AFTER = r'(?:,? (?:in (?:the )?(?P<at>[a-z0-9]+(?: [a-z0-9]+)?)))?'
SET = (
    re.compile(rf'{_LEAD}(?:set|turn|put|change|make|bring) {_SUBJECT}(?: (?P<way>up|down|back))?(?P<prep> (?:to|at|on))? (?P<to>{_NUM}){_DEGREES}?{_AFTER}'),
    re.compile(rf'{_LEAD}turn (?:up|down) {_SUBJECT} to (?P<to>{_NUM}){_DEGREES}?{_AFTER}'),
    re.compile(rf'{_LEAD}(?:set|heat) (?:the )?(?P<of>{_ROOM})(?: up)? to (?P<to>{_NUM}){_DEGREES}{_AFTER}'),
)
CHANGE = (
    re.compile(rf'{_LEAD}(?:turn|put) {_SUBJECT} (?P<way>up|down)(?: (?:a (?:bit|little|touch)|by (?P<by>{_NUM}|a){_DEGREES}?))?{_AFTER}'),
    re.compile(rf'{_LEAD}turn (?P<way>up|down) {_SUBJECT}(?: (?:a (?:bit|little|touch)|by (?P<by>{_NUM}|a){_DEGREES}?))?{_AFTER}'),
)
ON_OFF = re.compile(rf'{_LEAD}(?:turn|switch|put) (?:(?:on|off) {_SUBJECT}|{_SUBJECT.replace("P<in>", "P<in2>").replace("P<of>", "P<of2>")} (?:on|off)){_AFTER}')
ONLY_DEGREES = 'I can only set the heating to a temperature, like set the heating to 18 degrees.'
_FOR = r'(?: for (?P<length>[a-z0-9 -]+))?'
BOOST = re.compile(
    rf'{_LEAD}(?:boost (?:the )?(?:hot )?water|(?:turn|switch|put) on (?:the |a )?(?:hot )?water boost|start (?:the |a )?(?:hot )?water boost|'
    rf'(?:turn|switch|put) (?:the )?(?:hot )?water boost on|give the (?:hot )?water a boost){_FOR}')
# Only with a length: "turn on the hot water" by itself could be its schedule.
WATER_FOR = re.compile(
    rf'{_LEAD}(?:(?:give|get) (?:me|us) (?P<of>[a-z0-9 -]+) of hot water|(?:turn|switch|put) (?:on the hot water|the hot water on) for (?P<length>[a-z0-9 -]+)|'
    rf'(?:i|we) (?:need|want) (?P<need>[a-z0-9 -]+) of hot water)')
END = re.compile(rf'{_LEAD}(?:(?:cancel|stop|end|turn off|switch off) (?:the )?(?:(?:hot )?water )?boost|(?:turn|switch) (?:the )?(?:(?:hot )?water )?boost off)')

# "Turn it up" with no music playing was once taken for the heating by the language model (27 December 2026).
OF_WHAT = 'Say what to turn up or down, like the music or the heating.'
_BARE = re.compile(r"(?:alexa,? )?(?:(?:can|could|would) you )?(?:please )?(?:(?:turn|put) (?:it|that|this) (?:back )?(?:up|down)|(?:turn|put) (?:up|down)|(?:up|down))(?: (?:a (?:bit|little|lot|touch)|again|more|some more|please|now|bit|a bit more|a little more))*")


def of_what(said):
    """Whether it is a "turn it up" that names nothing."""
    return bool(_BARE.fullmatch(' '.join((said or '').casefold().split()).strip(' .!?,')))


@dataclass(frozen=True)
class Heat:
    """to or by; neither is "turn the heating off", which is not done here."""
    room: str | None  # None is the room that was asked
    to: float | None = None
    by: float = 0.0


@dataclass(frozen=True)
class Boost:
    minutes: int | None = None
    on: bool = True


def number(text):
    text = text.replace('-', ' ')
    half = 0.5 if re.search(r' (?:and a half|point five)$', text) else 0
    text = re.sub(r' (?:and a half|point five)$', '', text)
    if re.fullmatch(r'\d+(?:\.\d+)?', text):
        return float(text) + half
    tokens = timer_words(text)
    return float(tokens[0]) + half if len(tokens) == 1 and tokens[0].isdigit() else None


def plain(text):
    text = ' '.join((text or '').casefold().replace('\u2019', "'").split()).rstrip(' .!?')
    return re.sub(r'(?:,? (?:please|now|thanks))+$', '', text)


def request(text):
    """A Heat or Boost for a whole request, or None. Whether there is such a room is not known here."""
    said = plain(text)
    if ON_OFF.fullmatch(said):
        return Heat(None)
    if END.fullmatch(said):
        return Boost(on=False)
    if m := BOOST.fullmatch(said):
        if not m['length']:
            return Boost()
        minutes = length(m['length'])
        return Boost(minutes) if minutes else None
    if m := WATER_FOR.fullmatch(said):
        minutes = length(m['of'] or m['length'] or m['need'])
        return Boost(minutes) if minutes else None
    for form in (*SET, *CHANGE):
        if not (m := form.fullmatch(said)):
            continue
        parts = m.groupdict()
        rooms = [r for r in (parts.get('in'), parts.get('of'), parts.get('at')) if r and r not in ('here', 'this room', 'the')]
        if len(rooms) > 1:
            return None
        room = rooms[0].removeprefix('the ') if rooms else None
        if parts.get('to'):
            to = number(parts['to'])
            if to is not None and parts.get('way') in ('up', 'down') and not parts['prep']:
                # "Down five degrees" is five less; "up twenty one" is a temperature. In between it is anyone's guess.
                if to <= 5:
                    return Heat(room, by=to if parts['way'] == 'up' else -to)
                if to < 14:
                    return None
            return None if to is None else Heat(room, to=to)
        by = STEP if parts.get('by') in (None, 'a') else number(parts['by'])
        return Heat(room, by=by if parts['way'] == 'up' else -by) if by else None
    return None


def length(text):
    from .alarms import minutes_of  # here, as only this needs it
    return minutes_of(' '.join(timer_words(text)))


def degrees(value):
    return f'{value:g} degree{"" if value == 1 else "s"}'


def zones(hass, exposed):
    return [s for s in hass.states.async_all('climate') if exposed(hass, 'conversation', s.entity_id)]


def zone(hass, exposed, local, room):
    """(entity, spoken room) of the one exposed heating zone for a room, or ValueError."""
    labels = list(assist.area_names(hass))
    if room is None:
        names, area = {label for a, label in labels if a == local}, local
    else:
        area = next((a for a, label in labels if label == room), None)
        names = {room, *(label for a, label in labels if area and a == area)}
    all_zones = zones(hass, exposed)
    found = [s for s in all_zones if assist.name(s.attributes.get('friendly_name') or '').removesuffix(' heating') in names]
    if not found and area:
        registry = assist.er.async_get(hass)
        found = [s for s in all_zones if (e := registry.async_get(s.entity_id)) and assist.er.async_get_effective_area_id(hass, e) == area]
    if len(found) != 1:
        raise ValueError('Name one room that has heating.')
    return found[0].entity_id, room or next((label for a, label in labels if a == local), 'room')


def wanted(hass, entity, asked):
    """The new setting, within what the heating takes. Raises Offline with what to say when it is not."""
    state = hass.states.get(entity)
    if state.state in ('unavailable', 'unknown'):
        raise unusable(hass, entity, 'The heating is unavailable.')
    now, low, high = (state.attributes.get(k) for k in ('temperature', 'min_temp', 'max_temp'))
    if asked.to is None:
        if not isinstance(now, (int, float)):
            raise ValueError('It is not known what the heating is set to.')
        target = round((now + asked.by) * 2) / 2
        target = min(max(target, low if low is not None else target), high if high is not None else target)
    else:
        target = asked.to
        if low is not None and high is not None and not low <= target <= high:
            raise Offline(f'The heating can be set from {low:g} to {high:g} degrees.')
    return target


def script(hass, exposed, *words):
    """The one exposed script whose name is these words in any order, or None."""
    found = [s.entity_id for s in hass.states.async_all('script') if exposed(hass, 'conversation', s.entity_id)
             and set(assist.name(s.attributes.get('friendly_name') or '').split()) == set(words)]
    if len(found) == 1 and hass.states.get(found[0]).state == 'unavailable':
        raise unusable(hass, found[0], 'The hot water boost is unavailable.')
    return found[0] if len(found) == 1 else None


def boost(hass, exposed, asked):
    """(script, what to say) for a boost of about the length that was asked."""
    if not asked.on:
        if not (found := script(hass, exposed, 'cancel', 'boost', 'hot', 'water')):
            raise ValueError('There is no script that ends the boost.')
        return found, 'OK.'
    full, short = script(hass, exposed, 'boost', 'hot', 'water'), script(hass, exposed, 'short', 'boost', 'hot', 'water')
    if short and asked.minutes and asked.minutes <= (FULL + SHORT) // 2:
        return short, 'OK.' if asked.minutes == SHORT else "The short boost runs for half an hour. I've started it."
    if not full:
        raise ValueError('There is no script that boosts the hot water.')
    return full, 'OK.' if asked.minutes in (None, FULL) else "The boost runs for an hour. I've started it."
