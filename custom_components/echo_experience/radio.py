"""Short acknowledgements for uniquely resolved library radio requests."""

import asyncio
import logging
import re

from homeassistant.auth.permissions.const import POLICY_CONTROL

from .music import library_station

_LOGGER = logging.getLogger(__name__)
ACK_WAIT = 0.15


def radio_query(words):
    match = re.fullmatch(r"(?:play|tune (?:in )?to) ([\w '&.-]{2,64})", words)
    if not match:
        return None
    query = match[1]
    if re.search(
        r"\b(?:by|on|in|from|for|then|and|playlist|artist|song|track|album|shuffle|music|podcast)\b",
        query,
    ) or query in {"radio", "the radio", "it", "something", "that", "this"}:
        return None
    return query


def player_ready(pilot, profile, request, user, player):
    """The pilot still owns the room and may control its selected, available speaker."""
    runtime = pilot.runtime
    if not pilot.enabled or runtime.voice_area(profile, request.device_id) != pilot.area:
        return False
    runtime.check_room_speakers(profile)
    state = runtime.hass.states.get(player)
    return (
        player == runtime.speaker(profile, {})
        and any(s["entity_id"] == player for s in profile["speakers"])
        and state and state.state not in ("unknown", "unavailable")
        and (not user or user.permissions.check_entity(player, POLICY_CONTROL))
    )


async def resolve_radio(pilot, profile, request, user, query, timing):
    runtime = pilot.runtime
    entry = profile.get("music_assistant_entry")
    if not entry or not profile.get("music_player"):
        return None
    player = runtime.speaker(profile, {})

    def valid():
        return player_ready(pilot, profile, request, user, player)

    if not valid():
        return None

    async def search(fields):
        with timing.stage("library_search"):
            return await runtime.hass.services.async_call(
                "music_assistant", "search", {"config_entry_id": entry, **fields},
                blocking=True, return_response=True, context=request.context,
            )

    async with asyncio.timeout(0.35):
        station = await library_station(search, query, unique=True)
    if not station or not valid():
        return None
    timing.fields["saved_radio"] = True
    return {
        "entity_id": player, "media_id": station["uri"],
        "enqueue": "replace", "media_type": "radio",
    }


async def start_radio(pilot, profile, request, satellite, data, timing):
    """Race only the acknowledgement. A dispatched write is never delegated again."""
    runtime = pilot.runtime
    hass = runtime.hass
    player = data["entity_id"]
    context = request.context
    origin = request.device_id
    fields = timing.fields
    fields["outcome"] = "pending"

    async def play():
        try:
            if (not pilot.enabled or runtime.voice_area(profile, origin) != pilot.area
                    or runtime.speaker(profile, {}) != player):
                raise ValueError
            async with asyncio.timeout(25):
                await runtime.play_media(profile, data, context, timing)
        except asyncio.CancelledError:
            fields["outcome"] = "cancelled"
            raise
        except Exception as err:
            fields["outcome"] = "unconfirmed"
            _LOGGER.warning("Could not confirm radio playback (%s)", type(err).__name__)
            if fields.get("early_ack"):
                try:
                    if pilot.enabled and runtime.voice_area(profile, origin) == pilot.area:
                        await hass.services.async_call(
                            "assist_satellite", "announce",
                            {"entity_id": satellite, "preannounce": False,
                             "message": "I couldn't confirm that station."},
                            blocking=False, context=context,
                        )
                except Exception as notice:
                    _LOGGER.warning("Radio failure announcement failed (%s)", type(notice).__name__)
            return False
        fields["outcome"] = "accepted"
        if pilot.enabled and runtime.profile(profile["id"]) == profile:
            try:
                with timing.stage("publish"):
                    await runtime.publish(profile, "music", {"player": player})
            except Exception as err:
                _LOGGER.warning("Radio display update failed (%s)", type(err).__name__)
        return True

    task = pilot.radio_task = hass.async_create_background_task(play(), "Echo saved radio")
    await asyncio.wait({task}, timeout=ACK_WAIT)
    fields["early_ack"] = not task.done()
    return fields["early_ack"] or task.result()
