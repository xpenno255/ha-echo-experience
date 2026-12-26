"""Rooms: which devices listen, where a room's replies, timers and music go, and how loud it may get.

A room is kept as one part of the integration's entry (a config subentry), edited on its page in Home Assistant. A room
nobody has set up works from what is found in its area, so setting one up with nothing changed changes nothing. The
settings are laid over the profiles that both the older request path and the new one use.
"""

from homeassistant.helpers import area_registry as ar, entity_registry as er

from ..core import DEFAULT_VOLUME_MAX, DEFAULT_VOLUME_STEP, identities, identity, input_satellites

ROOM = "room"
HEARD = "heard"
AUTO = "auto"
FIELDS = ("listeners", "reply", "timers", "music_player", "volume_step", "volume_max")


def stored(entry):
    """{area: settings} for every room that has been set up."""
    return {s.data["area_id"]: dict(s.data) for s in getattr(entry, "subentries", {}).values() if s.subentry_type == ROOM}


def owners(rooms):
    """{satellite: area} as set up by hand; this goes before the area Home Assistant has for the device."""
    return {satellite: area for area, room in rooms.items() for satellite in room.get("listeners", ())}


def displays(profiles, area):
    """The satellites of the area's displays."""
    return [native["satellite"] for p in profiles if p.get("area_id") == area and (native := identity(p, "native"))]


def not_listeners(profiles):
    """Every satellite that is a display's own."""
    return {i["satellite"] for p in profiles if not p.get("screenless") for i in identities(p) if i["runtime"] != "satellite" and i.get("satellite")}


def listening(profiles, area):
    """The satellites that hear requests in this area, displays not included."""
    out = []
    for p in profiles:
        if p.get("area_id") != area:
            continue
        mine = [i["satellite"] for i in identities(p) if i["runtime"] == "satellite"]
        out += [s for s in (*input_satellites(p), *mine) if s and s not in out]
    return out


def found(profiles, area):
    """A room's settings as they are without any being made by hand."""
    here = [p for p in profiles if p.get("area_id") == area]
    first = next((p for p in here if not p.get("screenless")), here[0] if here else {})
    players = {p.get("music_player") for p in here if p.get("music_player")}
    return {
        "area_id": area,
        "listeners": listening(profiles, area),
        "reply": AUTO,
        "timers": AUTO,
        # None as well when several devices in the room each have a speaker of their own: then each keeps it.
        "music_player": first.get("music_player") if not first.get("screenless") and first.get("music_player") else players.pop() if len(players) == 1 else None,
        "volume_step": first.get("volume_step", DEFAULT_VOLUME_STEP),
        "volume_max": first.get("volume_max", DEFAULT_VOLUME_MAX),
    }


def areas(profiles):
    """Every area with a listener or a display that is a voice device."""
    return list(dict.fromkeys(p["area_id"] for p in profiles if p.get("area_id") and (listening(profiles, p["area_id"]) or displays(profiles, p["area_id"]))))


def problem(room, others, profiles):
    """What is wrong with a room's settings, as the key of a message, or None."""
    listeners, screens = room.get("listeners") or [], displays(profiles, room["area_id"])
    if not listeners and not screens:
        return "no_listener"
    if len(set(listeners)) != len(listeners):
        return "listener_twice"
    if not_listeners(profiles).intersection(listeners):
        return "listener_is_display"
    # A room set up by hand has its devices, and so has a display written in the file with its own listeners.
    fixed = {s: p.get("area_id") for p in profiles if not p.get("voice_output") for s in input_satellites(p)}
    if set(listeners).intersection(owners(others)) or any(fixed.get(s, room["area_id"]) != room["area_id"] for s in listeners):
        return "listener_elsewhere"
    if room.get("reply", AUTO) not in (AUTO, HEARD, *listeners, *screens):
        return "reply_elsewhere"
    if room.get("timers", AUTO) not in (AUTO, *listeners, *screens):
        return "timers_elsewhere"
    step, top = room.get("volume_step"), room.get("volume_max")
    if not isinstance(step, (int, float)) or not 0.01 <= step <= 0.5 or not isinstance(top, (int, float)) or not 0.05 <= top <= 1:
        return "volume"
    return None


def speakers_of(hass, player, profiles):
    """The profile settings that make this player the room's: its own speakers too, so they can be turned down."""
    if player is None:
        return {"music_player": None, "speakers": []}
    for p in profiles:  # already in use somewhere, with what belongs to it
        if p.get("music_player") == player:
            return {k: p[k] for k in ("music_player", "speakers", "native_players", "ducking") if k in p}
    registry = er.async_get(hass)
    sonos = {e.unique_id: e.entity_id for e in registry.entities.values() if e.platform == "sonos" and e.domain == "media_player" and not e.disabled_by}
    entry, state = registry.async_get(player), hass.states.get(player)
    members = [player, *((state.attributes.get("group_members") or []) if state else [])]
    natives = list(dict.fromkeys(sonos[m.unique_id] for m in (registry.async_get(e) for e in members) if m and m.unique_id in sonos))
    name = (state and state.name) or (entry and (entry.name or entry.original_name)) or player
    out = {"music_player": player, "speakers": [{"entity_id": player, "name": name}]}
    if natives:
        out |= {"native_players": natives, "ducking": {"players": natives}}
    return out


def lay_over(hass, profiles, rooms):
    """The profiles with each room's own settings. A profile of a room that has not been set up is left as it is."""
    if not rooms:
        return profiles
    out = []
    for p in profiles:
        room = rooms.get(p.get("area_id"))
        if room is None:
            out.append(p)
            continue
        # Only what was changed by hand: what is as found stays each profile's own.
        base = found(profiles, p["area_id"])
        mine = {**p, **{k: room[k] for k in ("volume_step", "volume_max") if room[k] != base[k]}}
        if room.get("music_player") not in (base["music_player"], p.get("music_player")):
            for key in ("native_players", "ducking", "auto_music"):
                mine.pop(key, None)
            mine |= speakers_of(hass, room.get("music_player"), profiles)
            if "ducking" in mine:
                # How far and how long to lower music, and who else sets it off, stay the room's.
                kept = {k: v for k, v in (p.get("ducking") or {}).items() if k != "players"}
                mine["ducking"] = {"players": mine["ducking"]["players"], "enabled": True, "additional_satellites": [],
                                   "volume_factor": 0.1, "restore_delay": 1, "max_duration": 120, **kept}
            mine.setdefault("native_players", [])
        out.append(mine)
    return out


def exported(rooms, profiles=()):
    """Rooms as plain data, in a fixed order, so two exports can be compared. Those nobody has set up are only told of:
    they are marked, and not set up by an import."""
    others = {a: {**found(profiles, a), "set_up": False} for a in areas(profiles) if a not in rooms}
    every = {**rooms, **others}
    return [{"area_id": area, **{k: every[area][k] for k in (*FIELDS, "set_up") if k in every[area]}} for area in sorted(every)]


def name_of(hass, area):
    entry = ar.async_get(hass).async_get_area(area)
    return entry.name if entry else area.replace("_", " ").capitalize()
