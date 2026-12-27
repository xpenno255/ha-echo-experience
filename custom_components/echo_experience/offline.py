"""What is said when the device that was asked for cannot be reached.

Home Assistant leaves an unavailable device out of a service call without a word, so nothing fails and nothing happens.
"""
from .power import CHRISTMAS, TREE, normalize


class Offline(ValueError):
    """spoken is said as it is. The text stays what it was for code that looks at it."""

    def __init__(self, spoken, text=None):
        super().__init__(text or spoken)
        self.spoken = spoken


def is_offline(hass, entity):
    state = hass.states.get(entity)
    return bool(state) and state.state == 'unavailable'


def name_of(hass, entity):
    name = str(hass.states.get(entity).attributes.get('friendly_name') or 'device').strip()
    if TREE.fullmatch(normalize(name)):
        return CHRISTMAS
    if entity.startswith('climate.') and 'heating' not in name.casefold():
        name += ' heating'  # these are named after their room only
    return name[4:] if name.casefold().startswith('the ') else name


def sentence(hass, entities):
    """"The Study Lights are offline." Several are joined with "and"."""
    names = list(dict.fromkeys(name_of(hass, e) for e in entities))
    last = names[0].casefold()
    many = len(names) > 1 or (last.endswith('s') and not last.endswith(('ss', 'us', 'sonos')))
    listed = ' and '.join([', '.join(names[:-1]), names[-1]] if len(names) > 1 else names)
    return f"The {listed} {'are' if many else 'is'} offline."


def unusable(hass, entity, text):
    """The error for a device that cannot be used: the plain one, unless it is known to be offline."""
    return Offline(sentence(hass, [entity]), text) if entity and is_offline(hass, entity) else ValueError(text)
