"""What is decided without the model. One order, for every room.

Each step either answers (a string, "" for nothing to say) or passes the request on. The older path runs the same
functions, but in a different order and not all of them in every room.
"""

import copy
import logging
import time

from .. import brief, relay
from ..core import input_satellites, satellites
from ..stop_route import normalise, stop_kind
from ..kitchen_nlu import everywhere
from . import answers, followup, twofold

_LOGGER = logging.getLogger(__name__)
WAKE_WORDS = ("alexa",)

def clean(profile, text):
    return relay.strip_wake_word(text, profile.get("relay", {}).get("wake_words") or WAKE_WORDS)

def as_request(turn, user_input, text):
    """The request as the room's own device would have made it, in the words the turn settled on."""
    request = copy.copy(user_input)
    request.text = text
    request.device_id = turn.acts
    if turn.acts != turn.heard:
        request.satellite_id = turn.acts_satellite
    return request

async def decide(runtime, turn, user_input, *, chat_log=None, target=None):
    """What to say, or None for the model. turn.text is left as the model should see it."""
    profile, text = turn.profile, turn.text
    if not normalise(text):
        turn.route = "wake_word_only"
        return ""
    if relay.looks_like_hint_list(text) or relay.unsure_power(turn.raw):
        turn.route = "not_heard"
        return relay.REPLY_NOT_HEARD
    if chat_log is not None:
        speech = await followup.answer(runtime, turn, user_input, chat_log, target)
        if speech is not None:
            return speech
    if (speech := await _stop(runtime, turn, user_input, text)) is not None:
        turn.route = "stop"
        return speech
    if relay.sounds_like_timer_stop(text) and (runtime.timers(profile) or runtime.ringing_timers(profile)):
        text = turn.text = relay.TIMER_STOP
    if (speech := await relay.room_volume(runtime, profile, text, user_input.context)) is not None:
        turn.route = "volume"
        return speech
    if (added := relay.heard_as_add(text)) and runtime.timers(profile):
        text = turn.text = added
    request = as_request(turn, user_input, text)
    if runtime.holds and (speech := await runtime.holds._hold_voice(request)) is not None:
        turn.route = "lighting_hold"
        return speech
    cookbook = getattr(runtime, "cookbook", None)
    if cookbook and (speech := await cookbook.answer(profile, text, user_input.context, turn.acts)) is not None:
        turn.route = "recipe"
        return brief.reply(speech)
    pilot = runtime.pilot_for(profile)
    if pilot:
        with everywhere():
            speech = await pilot.respond(request)
        if speech is not None:
            turn.route = "rule"
            return brief.reply(speech)
        if (speech := await _both(runtime, turn, user_input, pilot)) is not None:
            turn.route = "rules"
            return brief.reply(speech)
    return None

async def _both(runtime, turn, user_input, pilot):
    """Two or three requests in one, in order, when the rules carry out each of them. None: not one of those."""
    profile, said = turn.profile, []
    with everywhere():
        parts = twofold.split(turn.text, twofold.able(runtime, profile, pilot, turn.acts))
    for part in parts or ():
        if turn.cancelled:
            break
        if stop_kind(part) == "music":
            speech = "Nothing is playing."
            if runtime.music_playing(profile):
                await runtime.execute(profile, "music", {"action": "stop"}, user_input.context, turn.acts)
                speech = answers.DONE
        elif (speech := await relay.room_volume(runtime, profile, part, user_input.context)) is None:
            with everywhere():
                speech = await pilot.respond(as_request(turn, user_input, part))
        if speech is None:
            # The first part may have been left to the model without anything sent; after that nothing is tried twice.
            return " ".join([*said, twofold.REST]) if said else None
        said.append(speech or answers.DONE)
    return answers.joined(said) if said else None

async def _stop(runtime, turn, user_input, text):
    route = runtime.stop_route
    if not route:
        return None
    profile = turn.profile
    ringing = bool(runtime.ringing_timers(profile))
    kind = stop_kind(text)
    if kind in ("plain", "music") or normalise(text) in relay.STOP_PHRASES or (kind == "named" and ringing):
        said = text
    elif ringing and relay.alarm_stop(text):
        said = relay.ALARM_STOP
    else:
        return None
    hushed = turn.hushed or time.monotonic() - runtime.hushed.pop(profile["id"], float("-inf")) < relay.HUSH_WINDOW
    return await route.answer(user_input, said, hushed)

def quiet(runtime, turn):
    """Nothing will be said, so music lowered for this request comes back at once."""
    if ducking := getattr(runtime, "ducking", None):
        ducking.turn_over([*satellites(turn.profile), *input_satellites(turn.profile), *([turn.satellite] if turn.satellite else [])])

__all__ = ["STOP_LEAD", "as_request", "clean", "decide", "quiet"]
