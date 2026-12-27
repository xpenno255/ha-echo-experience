"""Resolve TV and Christmas light power requests from the actual utterance."""
import re

from homeassistant.components.media_player import MediaPlayerEntityFeature
from homeassistant.helpers import area_registry as ar, entity_registry as er


TREE = re.compile(r'\b(?:govee )?(?:christmas|xmas)(?: tree)? lights?\b')
CHRISTMAS = 'Christmas tree lights'
# Match the entire lead-in so a negation or a question cannot be skipped.
# normalize() splits contractions such as "I'd" and "let's" at the apostrophe.
REQUEST = re.compile(
    r'(?:(?:(?:can|could|would) you|(?:can|could) we|i (?:d|would) like to|let ?s) )?'
    r'(?:please )?(?:turn|switch|power|put) '
    r'|(?:would|do) you mind (?:please )?(?:turning|switching|powering|putting) '
)


def normalize(text):
    words = ' '.join(re.findall(r'\w+', text.casefold()))
    words = re.sub(r'\b(?:t v|television|telly)\b', 'tv', words)
    words = re.sub(r'\bl g\b', 'lg', words)
    return re.sub(r'\bx mas\b', 'xmas', words)


def command(text):
    """Extract one power request, leaving the complete target for exact matching."""
    words = normalize(text).removeprefix('alexa ').removeprefix('please ')
    words = re.sub(r' (?:please|thanks|now)$', '', words)
    if request := REQUEST.match(words):
        words = words[request.end():]
        if match := re.fullmatch(r'(on|off) (.+)', words):
            action, target = match.groups()
            return action, target.removeprefix('the ')

    # Also accept the short form "TV off" and locations after the action.
    match = re.fullmatch(r'(.+?) (on|off)( in .+)?', words)
    if not match:
        raise ValueError('Say turn on or turn off followed by one device.')
    target, action, location = match.groups()
    return action, target.removeprefix('the ') + (location or '')


def resolve(hass, configured, tree, local, text):
    action, target = command(text)
    registry = er.async_get(hass)
    if TREE.fullmatch(target):
        entry = registry.async_get(tree) if tree else None
        if not entry or entry.platform != 'govee_light_local':
            raise ValueError('The local Govee Christmas light is not configured.')
        return tree, action

    matches = televisions(hass, configured, target, local)
    if len(matches) != 1:
        raise ValueError('Name one TV, for example the Study TV or the Living Room TV.')
    return matches[0], action


def televisions(hass, configured, target, local):
    """The TVs that these words name, by an alias, their own name or their room; "tv" is the one in this room."""
    registry = er.async_get(hass)
    matches = []
    for entity_id, aliases in configured.items():
        entry = registry.async_get(entity_id)
        if not entry:
            continue
        area = er.async_get_effective_area_id(hass, entry)
        room = ar.async_get(hass).async_get_area(area) if area else None
        names = {normalize(n).removeprefix('the ') for n in aliases}
        state = hass.states.get(entity_id)
        if state and (name := state.attributes.get('friendly_name')):
            names.add(normalize(name).removeprefix('the '))
        if room:
            name = normalize(room.name)
            names.update((f'{name} tv', f'tv in {name}', f'tv in the {name}'))
        if target in ('tv', 'tv here', 'tv in here', 'tv in this room'):
            selected = bool(local and area == local)
        else:
            selected = target in names
        if selected:
            matches.append(entity_id)
    return matches


def check_target(hass, entity, action):
    entry = er.async_get(hass).async_get(entity)
    state = hass.states.get(entity)
    if not entry or entry.disabled_by or not state or state.state in ('unknown', 'unavailable'):
        from .offline import unusable  # here, as it uses this module
        raise unusable(hass, entity, 'The requested device is unavailable.')
    if entity.startswith('media_player.'):
        feature = MediaPlayerEntityFeature.TURN_ON if action == 'on' else MediaPlayerEntityFeature.TURN_OFF
        if state.attributes.get('device_class') != 'tv' or not state.attributes.get('supported_features', 0) & feature:
            raise ValueError(f'This TV does not support turning {action} in Home Assistant.')
