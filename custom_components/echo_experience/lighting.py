"""Apply explicit room commands without interpreting ordinary light changes as voice input."""
import asyncio
import re

from homeassistant.helpers import area_registry as ar, entity_registry as er


def target_area(hass, rules, local, requested, text):
    """Only a room named in the current utterance can override the satellite's area."""
    if not rules:
        return local
    words = ' '.join(re.findall(r'\w+', text.casefold()))
    if re.match(r'^(?:alexa )?(?:are|is|what|which|did|do|have|has|why|when|where)\b', words):
        raise ValueError('Answer light status questions without changing the lights')
    matches = {}
    if words:
        for entry in ar.async_get(hass).async_list_areas():
            name = ' '.join(re.findall(r'\w+', entry.name.casefold()))
            if name and f' {name} ' in f' {words} ':
                matches[entry.id] = name
    if len(matches) > 1 or (requested and requested not in matches):
        raise ValueError('Name one room for the lights')
    target = next(iter(matches), local)
    if target != local:
        if target not in rules:
            raise ValueError('This room is not configured for named light commands')
        name = matches[target]
        if not re.search(rf'\b(?:{name} lights?|lights? (?:on |off )?(?:in|for) (?:the )?{name})\b', words):
            raise ValueError('Name the room and its lights together')
    return target


def helper_state(hass, area, rule):
    helper = rule['helper']
    entry = er.async_get(hass).async_get(helper)
    if entry and (entry.disabled_by or er.async_get_effective_area_id(hass, entry) not in (None, area)):
        raise ValueError('Check the lighting helper area')
    state = hass.states.get(helper)
    if not state or state.state in ('unknown', 'unavailable'):
        raise ValueError('The lighting helper is unavailable')
    if helper.startswith('input_select.'):
        options = state.attributes.get('options', [])
        if not all(mode in options for mode in (state.state, rule['on_mode'], rule['off_mode'])):
            raise ValueError('Check the lighting mode options')
    elif state.state not in ('on', 'off'):
        raise ValueError('Invalid lighting override state')
    return state.state


def check_automation(hass, area, rule, light):
    """Check the configured controller before changing a mode or sending a request."""
    automation = rule.get('automation')
    if not automation:
        return
    entry = er.async_get(hass).async_get(automation)
    state = hass.states.get(automation)
    if (rule['light'] != light or not entry or entry.disabled_by
            or er.async_get_effective_area_id(hass, entry) not in (None, area)
            or not state or state.state != 'on'):
        raise ValueError('Check the room lighting automation and its area')


def already(hass, entity, action):
    """True when every lamp behind this light is known to be on (or off) before anything is sent.

    A group reads "on" with one lamp lit, so its members decide, down to the lamps. Zigbee groups list theirs as
    group_entities. A lamp that cannot be reached cannot be switched either and is left out; any other doubt is no.
    """
    todo, seen, lamps = [entity], set(), 0
    while todo:
        light = todo.pop()
        if light in seen:
            continue
        seen.add(light)
        state = hass.states.get(light)
        if not state:
            return False
        if state.state == 'unavailable':
            continue
        attributes = getattr(state, 'attributes', None) or {}
        members = attributes.get('entity_id') or attributes.get('group_entities')
        if members:
            todo.extend(members)
        elif state.state != action:
            return False
        else:
            lamps += 1
    return bool(lamps)


async def apply(hass, area, rule, entity, action, brightness, context, check_route):
    """Give one controller ownership of the room scene and vacancy delay."""
    if rule:
        check_automation(hass, area, rule, entity)
        await set_override(hass, area, rule, action, context)
        check_route()
        check_automation(hass, area, rule, entity)
    data = {'entity_id': entity}
    if action == 'on' and brightness is not None:
        data['brightness_pct'] = brightness
    if rule and rule.get('automation'):
        # A restart-mode automation can stay active throughout its vacancy delay.
        await hass.services.async_call('automation', 'trigger', {
            'entity_id': rule['automation'], 'skip_condition': False,
            'variables': {'echo_lights': {**data, 'action': action}},
        }, blocking=False, context=context)
        return 'automation.trigger'
    service = 'turn_' + action
    await hass.services.async_call(entity.split('.')[0], service, data, blocking=True, context=context)
    return service


async def set_override(hass, area, rule, action, context):
    """An override change can itself launch a scene, even with the room vacant."""
    current = helper_state(hass, area, rule)
    data = {'entity_id': rule['helper']}
    if rule['helper'].startswith('input_select.'):
        if action == 'on' and current != rule['off_mode']:
            return current  # Keep the active reading, evening or other scene.
        desired = rule[action + '_mode']
        domain, service = 'input_select', 'select_option'
        data['option'] = desired
    else:
        desired = 'on' if action == 'off' else 'off'
        domain, service = 'input_boolean', 'turn_' + desired
    if current != desired:
        await hass.services.async_call(domain, service, data, blocking=True, context=context)
        if action == 'on' and rule['settle_seconds']:
            await asyncio.sleep(rule['settle_seconds'])
        if helper_state(hass, area, rule) != desired:
            raise ValueError('The lighting override did not hold')
    return desired
