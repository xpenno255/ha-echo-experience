"""Setting rooms up: their page in Home Assistant, and taking all of them out to a file and back."""

import json
from types import MappingProxyType

import voluptuous as vol

from homeassistant.config_entries import ConfigSubentry, ConfigSubentryFlow
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    AreaSelector, EntitySelector, EntitySelectorConfig, NumberSelector, NumberSelectorConfig, NumberSelectorMode,
    SelectOptionDict, SelectSelector, SelectSelectorConfig, SelectSelectorMode,
)
from homeassistant.helpers.service import async_register_admin_service

from . import rooms
from .rooms import AUTO, HEARD, ROOM

DOMAIN = "echo_experience"
FILE = "echo_experience_rooms.json"


def _others(entry, area):
    return {a: r for a, r in rooms.stored(entry).items() if a != area}


class RoomFlow(ConfigSubentryFlow):
    """One room: who listens and what plays, then where replies and timers go if there is a choice."""

    def __init__(self):
        self._room = None

    @property
    def runtime(self):
        return self.hass.data.get(DOMAIN)

    def _ready(self):
        return self.runtime is not None and self.runtime.router is not None

    async def async_step_user(self, user_input=None):
        if not self._ready():
            return self.async_abort(reason="not_loaded")
        errors = {}
        if user_input is not None:
            area = user_input["area_id"]
            if area in rooms.stored(self._get_entry()):
                errors["area_id"] = "already_set_up"
            else:
                self._room = rooms.found(self.runtime.router.found(), area)
                taken = rooms.owners(rooms.stored(self._get_entry()))
                self._room["listeners"] = [s for s in self._room["listeners"] if s not in taken]
                return await self.async_step_room()
        return self.async_show_form(step_id="user", data_schema=vol.Schema({vol.Required("area_id"): AreaSelector()}), errors=errors)

    async def async_step_reconfigure(self, user_input=None):
        if not self._ready():
            return self.async_abort(reason="not_loaded")
        self._room = dict(self._get_reconfigure_subentry().data)
        return await self.async_step_room()

    async def async_step_room(self, user_input=None):
        profiles, area = self.runtime.router.found(), self._room["area_id"]
        errors = {}
        if user_input is not None:
            self._room = {
                **self._room,
                "listeners": user_input.get("listeners", []),
                "music_player": user_input.get("music_player"),
                "volume_step": round(user_input["volume_step"]) / 100,
                "volume_max": round(user_input["volume_max"]) / 100,
            }
            choices = [*self._room["listeners"], *rooms.displays(profiles, area)]
            # A device that has left the room cannot stay chosen for something.
            if self._room["reply"] not in (AUTO, HEARD, *choices):
                self._room["reply"] = AUTO
            if self._room["timers"] not in (AUTO, *choices):
                self._room["timers"] = AUTO
            if problem := rooms.problem(self._room, _others(self._get_entry(), area), profiles):
                errors["base"] = problem
            elif len(choices) > 1:
                return await self.async_step_outputs()
            else:
                return self._save()
        room = self._room
        screens = sorted(rooms.not_listeners(profiles))
        player = vol.Optional("music_player", **({"description": {"suggested_value": room["music_player"]}} if room["music_player"] else {}))
        percent = {"min": 1, "step": 1, "unit_of_measurement": "%"}
        return self.async_show_form(step_id="room", errors=errors, description_placeholders={
            "room": rooms.name_of(self.hass, area),
            "displays": ", ".join(self._name(s) for s in rooms.displays(profiles, area)) or "–",
        }, data_schema=vol.Schema({
            vol.Optional("listeners", default=room["listeners"]): EntitySelector(EntitySelectorConfig(domain="assist_satellite", multiple=True, exclude_entities=screens)),
            player: EntitySelector(EntitySelectorConfig(domain="media_player", integration="music_assistant")),
            vol.Required("volume_step", default=round(room["volume_step"] * 100)): NumberSelector(NumberSelectorConfig(max=50, mode=NumberSelectorMode.BOX, **percent)),
            vol.Required("volume_max", default=round(room["volume_max"] * 100)): NumberSelector(NumberSelectorConfig(max=100, mode=NumberSelectorMode.SLIDER, **{**percent, "min": 5})),
        }))

    async def async_step_outputs(self, user_input=None):
        if user_input is not None:
            self._room = {**self._room, "reply": user_input["reply"], "timers": user_input["timers"]}
            return self._save()
        choices = [*self._room["listeners"], *rooms.displays(self.runtime.router.found(), self._room["area_id"])]
        devices = [SelectOptionDict(value=s, label=self._name(s)) for s in choices]

        def pick(key, *first):
            return SelectSelector(SelectSelectorConfig(options=[*(SelectOptionDict(value=v, label=v) for v in first), *devices], translation_key=key, mode=SelectSelectorMode.DROPDOWN))

        return self.async_show_form(step_id="outputs", description_placeholders={"room": rooms.name_of(self.hass, self._room["area_id"])}, data_schema=vol.Schema({
            vol.Required("reply", default=self._room["reply"]): pick("room_reply", AUTO, HEARD),
            vol.Required("timers", default=self._room["timers"]): pick("room_timers", AUTO),
        }))

    def _name(self, satellite):
        entry, state = er.async_get(self.hass).async_get(satellite), self.hass.states.get(satellite)
        name = (state and state.name) or (entry and (entry.name or entry.original_name)) or satellite
        return name.removesuffix(" Assist satellite")

    def _save(self):
        area = self._room["area_id"]
        if self.source == "reconfigure":
            return self.async_update_and_abort(self._get_entry(), self._get_reconfigure_subentry(), data=self._room)
        return self.async_create_entry(title=rooms.name_of(self.hass, area), data=self._room, unique_id=area)


def known_entity(hass, entity):
    entry = er.async_get(hass).async_get(entity)
    return entry is not None and not entry.disabled_by


def put(hass, entry, wanted, profiles):
    """Make the entry's rooms exactly these. Everything is checked first, so it is all or nothing."""
    new = {}
    for room in wanted:
        if isinstance(room, dict) and room.get("set_up") is False:
            continue
        if not isinstance(room, dict) or not isinstance(room.get("area_id"), str) or room["area_id"] in new:
            raise ServiceValidationError("Each room needs its own area_id")
        base = rooms.found(profiles, room["area_id"])
        if unknown := set(room) - set(base):
            raise ServiceValidationError(f"Unknown room settings: {', '.join(sorted(unknown))}")
        new[room["area_id"]] = {**base, **room}
    for area, room in new.items():
        if problem := rooms.problem(room, {a: r for a, r in new.items() if a != area}, profiles):
            raise ServiceValidationError(f"{area}: {problem}")
        for entity in (*room["listeners"], room["music_player"]):
            if entity and not known_entity(hass, entity):
                raise ServiceValidationError(f"{area}: there is no {entity}")
    subentries = {k: s for k, s in entry.subentries.items() if s.subentry_type != ROOM}
    known = {s.data["area_id"]: s for s in entry.subentries.values() if s.subentry_type == ROOM}
    for area, room in new.items():
        extra = {"subentry_id": known[area].subentry_id} if area in known else {}
        made = ConfigSubentry(data=MappingProxyType(room), subentry_type=ROOM, title=rooms.name_of(hass, area), unique_id=area, **extra)
        subentries[made.subentry_id] = made
    # One change, so the rooms are never half old and half new. Home Assistant offers this only for one at a time.
    hass.config_entries._async_update_entry(entry, subentries=subentries)
    return new


def room_services(hass, entry, runtime):
    path = hass.config.path(FILE)

    async def export(call):
        out = rooms.exported(rooms.stored(entry), runtime.profiles)

        def write():
            with open(path, "w", encoding="utf-8") as file:
                json.dump({"rooms": out}, file, indent=2)

        await hass.async_add_executor_job(write)
        return {"file": path, "rooms": out}

    async def bring_in(call):
        if runtime.router is None:
            raise ServiceValidationError("Rooms need area_routing in echo_experience.json")
        wanted, profiles = call.data.get("rooms"), runtime.router.found()
        if wanted is None:
            wanted = [rooms.found(profiles, area) for area in rooms.areas(profiles)]
        return {"rooms": rooms.exported(put(hass, entry, wanted, profiles))}

    for name, work, schema in (("export_rooms", export, {}), ("import_rooms", bring_in, {vol.Optional("rooms"): [dict]})):
        async_register_admin_service(hass, DOMAIN, name, work, schema=vol.Schema(schema), supports_response=SupportsResponse.OPTIONAL)
        entry.async_on_unload(lambda name=name: hass.services.async_remove(DOMAIN, name))
