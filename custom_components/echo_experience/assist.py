"""Resolve exposed names at request time, independently of the model's tool choice."""
from dataclasses import dataclass
import re

from homeassistant.helpers import area_registry as ar, entity_registry as er

from . import power
from .core import NUMBER_ONES, NUMBER_TENS


@dataclass(frozen=True)
class Route:
    entity: str
    area: str | None
    action: str
    via: str
    override: bool = False


def name(text):
    return power.normalize(text).removeprefix('the ')


def exposed_names(hass, entry):
    return {name(alias) for alias in er.async_get_entity_aliases(hass, entry) if alias.strip()}


def area_names(hass):
    for area in ar.async_get(hass).async_list_areas():
        for label in (area.name, *area.aliases):
            yield area.id, name(label)


# Speech-to-text writes a level in words ("thirty percent"). Its value comes from the model; here it only has to go.
LEVEL = re.compile(r' (to|at) ([a-z ]+?)(?: percent)?$')


def spoken_level(words):
    return all(w in NUMBER_ONES or w in NUMBER_TENS or w in ('a', 'hundred', 'half', 'full') for w in words.split())


def target_words(text, brightness):
    if brightness is None:
        return power.command(text)
    words = power.normalize(text).removeprefix('alexa ').removeprefix('please ').removesuffix(' please')
    words = LEVEL.sub(lambda m: f' {m[1]} 0' if spoken_level(m[2]) else m[0], words)
    match = re.fullmatch(r'(?:set|dim|brighten|turn) (.+?)(?: (?:to|at) (?:\d+|zero)(?: percent)?)?', words)
    if not match:
        raise ValueError('Say which lights to dim and the brightness.')
    return ('on' if brightness else 'off'), match[1].removeprefix('the ')


def resolve(runtime, local, text, exposed, *, brightness=None, requested=None, lookup=False):
    """Only lights and TV power are actionable. Lookup can inspect any exposed name."""
    hass = runtime.hass
    action, target = ('lookup', name(text)) if lookup else target_words(text, brightness)
    registry = er.async_get(hass)
    rooms = list(area_names(hass))
    hits = {}
    if not target:
        raise ValueError('Name a device.')

    for entity, entry in registry.entities.items():
        if entry.disabled_by:
            continue
        state = hass.states.get(entity)
        if state is None or not exposed(hass, 'conversation', entity):
            continue
        area = er.async_get_effective_area_id(hass, entry)
        labels = exposed_names(hass, entry)
        if target in labels:
            hits[entity] = 'Assist name or alias'
        if entity == runtime.christmas_light and power.TREE.fullmatch(target):
            hits.setdefault(entity, 'Christmas lights')
        if entity.startswith('media_player.') and state.attributes.get('device_class') == 'tv':
            if target in {name(n) for n in runtime.televisions.get(entity, ())}:
                hits.setdefault(entity, 'configured TV name')
            if target in ('tv', 'tv here', 'tv in here', 'tv in this room'):
                if local and area == local:
                    hits[entity] = 'local TV'
                else:
                    hits.pop(entity, None)
            for room, label in rooms:
                if area == room and target in (f'{label} tv', f'tv in {label}', f'tv in the {label}'):
                    hits.setdefault(entity, 'area TV')

    light_rooms = set()
    if target in ('lights', 'light', 'lights here', 'lights in here', 'lights in this room'):
        if not local:
            raise ValueError('Name a room for the lights.')
        light_rooms.add(local)
    # "The room lights" heard in the living room: its name arrived one word short, and read literally the
    # words mean this room as well. In a room not called "... room" they name no room and stay unresolved.
    if target in ('room lights', 'room light') and any(
            room == local and label.endswith(' room') for room, label in rooms):
        light_rooms.add(local)
    for room, label in rooms:
        if target in (f'{label} lights', f'{label} light', f'lights in {label}', f'lights in the {label}',
                      f'lights for {label}', f'lights for the {label}'):
            light_rooms.add(room)
    if len(light_rooms) > 1:
        raise ValueError('Name one room for the lights.')
    if light_rooms:
        room = next(iter(light_rooms))
        rule = runtime.lighting_rules.get(room, {})
        pins = {p['room_light'] for p in runtime.profiles if p.get('area_id') == room and p.get('room_light')}
        if rule.get('light'):
            pins.add(rule['light'])
        if len(pins) > 1:
            raise ValueError('Conflicting room lights')
        light = runtime.resolve_light(room, next(iter(pins), None))
        if light == runtime.christmas_light:
            raise ValueError('Name the Christmas lights explicitly.')
        hits.setdefault(light, 'room lights')

    if len(hits) != 1:
        raise ValueError('Name one exposed device or its room.')
    entity, via = next(iter(hits.items()))
    entry = registry.async_get(entity)
    area = er.async_get_effective_area_id(hass, entry)
    if requested and area != requested:
        raise ValueError('The spoken device and requested room differ.')
    if lookup:
        return Route(entity, area, action, via)
    if entity == runtime.christmas_light and entry.platform != 'govee_light_local':
        raise ValueError('Check the local Govee light.')
    if entity.startswith('media_player.'):
        if brightness is not None:
            raise ValueError('Name a light to dim.')
    elif not entity.startswith('light.'):
        raise ValueError('This command is for lights or TVs.')
    power.check_target(hass, entity, action)
    rule = runtime.lighting_rules.get(area) if entity.startswith('light.') else None
    override = False
    if rule and entity != runtime.christmas_light:
        override = entity == (rule.get('light') or runtime.resolve_light(area, None))
    if brightness:
        modes = hass.states.get(entity).attributes.get('supported_color_modes')
        if modes and set(modes) <= {'onoff', 'unknown'}:
            raise ValueError('This light does not support brightness.')
    return Route(entity, area, action, via, override)
