"""Resolve assistants, optional room displays and Music Assistant players from HA registries."""
from collections import Counter, defaultdict
import logging

from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .core import check_identities, device_ids, identities, satellites, validate_profiles
from .voice import rooms as room_settings

_LOGGER = logging.getLogger(__name__)


def discover(hass, fixed, settings, owners=None):
    """owners: {satellite: area} for the rooms set up by hand. A device in such an area that its room does not list is
    in no room at all."""
    owners = owners or {}
    by_hand = set(owners.values())
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    claimed = {device for p in fixed for device in device_ids(p)}
    extra = set(settings.get('assistants', []))
    assigned = {}
    for p in fixed:
        inputs = p.get('input_satellites', [])
        if p.get('voice_output'):
            assigned.update(dict.fromkeys(inputs, p['area_id']))
            inputs = []
        companions = p.get('ducking', {}).get('additional_satellites', [])
        for name in [*satellites(p), *inputs, *(s for s in companions if s not in assigned)]:
            if entry := entities.async_get(name):
                claimed.add(entry.device_id)

    dots = defaultdict(list)
    dot_names = Counter()
    sonos = defaultdict(list)
    players = defaultdict(list)
    by_name = defaultdict(list)
    for entry in entities.entities.values():
        if entry.domain not in ('assist_satellite', 'media_player') or entry.disabled_by:
            continue
        device = devices.async_get(entry.device_id) if entry.device_id else None
        if not device or device.disabled_by:
            continue
        if entry.domain == 'assist_satellite':
            dot = entry.platform == 'esphome' and device.manufacturer == 'hassmic' and device.model == 'echo-dot-5'
            if dot:
                dot_names[device.name] += 1
            if entry.device_id not in claimed and (dot or entry.entity_id in extra or entry.entity_id in assigned or entry.entity_id in owners):
                dots[device.id].append(entry)
        elif entry.platform == 'sonos':
            sonos[er.async_get_effective_area_id(hass, entry)].append(entry)
        elif entry.platform == 'music_assistant' and entry.config_entry_id == settings['music_assistant_entry']:
            players[entry.unique_id].append(entry)
            if device.model == 'Echo Dot 5 (hassmic)':
                by_name[device.name].append(entry)

    result = []
    for device_id, inputs in dots.items():
        if len(inputs) != 1:
            continue
        satellite = inputs[0]
        area = er.async_get_effective_area_id(hass, satellite) or assigned.get(satellite.entity_id)
        if satellite.entity_id in owners:
            area = owners[satellite.entity_id]
        elif area in by_hand:
            area = None
        device = devices.async_get(device_id)
        profile = {
            'id': 'dot_' + device_id, 'device_id': device_id, 'satellite': satellite.entity_id,
            'name': device.name_by_user or device.name, 'screenless': True, 'area_id': area,
            'weather': settings['weather'], 'music_assistant_entry': settings['music_assistant_entry'],
            'music_resolver_agent': settings.get('music_resolver_agent'),
            'relay': {'fallback_agent': 'conversation.echo_home'},
        }
        # A native Sonos and its direct MA player have the same hardware UID. The HA proxy
        # also shown in MA has a different UID and must never become a second candidate.
        candidates = sonos.get(area, []) if area else []
        player = None
        if len(candidates) == 1:
            native = candidates[0]
            matches = players[native.unique_id]
            if len(matches) == 1:
                player = matches[0]
                profile['native_players'] = [native.entity_id]
                profile['ducking'] = {'players': [native.entity_id]}
        elif area and not candidates and device.model == 'echo-dot-5' and device.name and dot_names[device.name] == len(by_name[device.name]) == 1:
            # Sendspin has its own ID. Only accept the Dot's unique factory name, never a room substring.
            player = by_name[device.name][0]
        if player and er.async_get_effective_area_id(hass, player) in (None, area):
            profile['music_player'] = player.entity_id
            output = devices.async_get(player.device_id)
            profile['speakers'] = [{'entity_id': player.entity_id, 'name': output.name_by_user or output.name or player.entity_id}]
        else:
            profile.pop('ducking', None)
            profile.pop('native_players', None)
            profile['music_player'] = None
            profile['speakers'] = []
        result.append(profile)
    if result:
        validate_profiles({'devices': result})
    return result


def bind_rooms(fixed, found):
    """Rebuild from immutable templates. A display keeps its URL even with no listeners."""
    profiles = []
    rooms = {}
    members = defaultdict(list)
    for template in fixed:
        if not template.get('voice_output'):
            profiles.append(template)
            continue
        room = {**template, 'input_satellites': [], 'listeners': []}
        if 'ducking' in room:
            cfg = room['ducking']
            room['ducking'] = {**cfg, 'additional_satellites': [
                s for s in cfg.get('additional_satellites', []) if s not in template['input_satellites']
            ]}
        profiles.append(room)
        rooms[room['area_id']] = room
    for assistant in found:
        room = rooms.get(assistant['area_id'])
        if room is None:
            profiles.append(assistant)
            continue
        members[room['id']].append(assistant)
        if room['voice_output'] == 'screen':
            room['input_satellites'].append(assistant['satellite'])
        else:
            room['listeners'].extend(identities(assistant))
    for room in rooms.values():
        group = members[room['id']]
        if room['music_player'] or not group:
            continue
        # Only a shared speaker (or a sole Dot) can be the dashboard default.
        if len({p['music_player'] for p in group}) == 1 and group[0]['music_player']:
            for key in ('music_player', 'speakers', 'native_players', 'ducking'):
                if key in group[0]:
                    room[key] = group[0][key]
            room['auto_music'] = True
    check_identities(profiles)
    return profiles


class AreaRouter:
    """Keep voice and speaker assignments current without reloading the integration."""

    def __init__(self, runtime, settings, entry=None):
        self.runtime = runtime
        self.entry = entry
        self.fixed = list(runtime.profiles)
        self.settings = settings

    def found(self):
        """The profiles as they are without any room set up by hand."""
        return bind_rooms(self.fixed, discover(self.runtime.hass, self.fixed, self.settings))

    @callback
    def refresh(self, event=None):
        if event and event.event_type == er.EVENT_ENTITY_REGISTRY_UPDATED:
            if not event.data['entity_id'].startswith(('assist_satellite.', 'media_player.')):
                return
        runtime = self.runtime
        try:
            runtime.rooms = rooms = room_settings.stored(self.entry)
            found = discover(runtime.hass, self.fixed, self.settings, room_settings.owners(rooms))
            if {p['id'] for p in self.fixed}.intersection(p['id'] for p in found):
                raise ValueError('A discovered Dot conflicts with a configured profile ID')
            profiles = room_settings.lay_over(runtime.hass, bind_rooms(self.fixed, found), rooms)
        except Exception:
            _LOGGER.exception('Room discovery failed, disabling automatic routes')
            profiles = bind_rooms(self.fixed, [])
        if profiles == runtime.profiles:
            return
        changed = [p for p in profiles if p.get('voice_output') and p not in runtime.profiles]
        for old in runtime.profiles:
            if old not in profiles:
                runtime.music_players.pop(old['id'], None)
                runtime.results.pop(old['id'], None)
                if runtime.stop_route:
                    runtime.stop_route.release(old['id'])
        runtime.profiles = profiles
        if runtime.stop_route:
            runtime.stop_route.owners = runtime.stop_route.build_owners()
        if runtime.ducking:
            runtime.ducking.update_profiles(profiles)
        if changed:
            for watcher in (runtime.wake_cue, runtime.wake_handoff):
                if watcher:
                    watcher.refresh()
        if changed and runtime.screen_hold:
            runtime.screen_hold.refresh()
        if event:
            for room in changed:
                runtime.refresh_display(room)

    def start(self, entry):
        self.refresh()
        for event in (dr.EVENT_DEVICE_REGISTRY_UPDATED, er.EVENT_ENTITY_REGISTRY_UPDATED):
            entry.async_on_unload(self.runtime.hass.bus.async_listen(event, self.refresh))
