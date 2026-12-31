"""One short power follow-up to a device the user just named."""

from dataclasses import dataclass
import re
import time

from .. import brief, power
from ..offline import Offline

WINDOW = 30
NAME_DEVICE = "Say which light or TV to switch."
STATUS = re.compile(r"(?:are|is) (?:the )?(.+) (?:on|off)")
FOLLOW = re.compile(r"(?:please )?(?:turn|switch|put|power) (?:it|them) (on|off)(?: please)?")


@dataclass(frozen=True)
class Target:
    scope: tuple
    entity: str
    area: str | None
    name: str
    expires: float


def scope(turn, request, log, answer):
    return (log.conversation_id, turn.heard, turn.acts, request.context.user_id, answer.created)


def remember(runtime, turn, request, log, speech):
    """Only the user's words can name the target. Never extract one from the assistant's answer."""
    if not log.conversation_id or not turn.heard or not speech or turn.cancelled or turn.failed:
        return None
    words = power.normalize(turn.text)
    if question := STATUS.fullmatch(words):
        if turn.touched or not re.search(r"\b(on|off)\b", speech, re.I):
            return None
        name = question[1]
    elif turn.done and power.REQUEST.match(words):
        _, name = power.command(words)
    else:
        return None
    if re.search(r"\b(all|every|both|and|or|except|it|them|not|they)\b", name):
        return None
    route = runtime.assist_route(turn.profile, turn.acts, name, lookup=True)
    state = runtime.hass.states.get(route.entity)
    if not state or state.state in ("unknown", "unavailable"):
        return None
    if route.entity == "light.all_lights":
        return None
    if not (route.entity.startswith("light.") or (
            route.entity.startswith("media_player.") and state.attributes.get("device_class") == "tv")):
        return None
    return Target(scope(turn, request, log, log.content[-1]), route.entity, route.area, name, time.monotonic() + WINDOW)


async def answer(runtime, turn, request, log, previous):
    match = FOLLOW.fullmatch(power.normalize(turn.text))
    if not match:
        return None
    turn.route = "power_followup"
    if ("?" in turn.text or not previous or time.monotonic() >= previous.expires or len(log.content) < 2
            or log.content[-2].role != "assistant" or previous.scope != scope(turn, request, log, log.content[-2])):
        return NAME_DEVICE
    text = f"turn {match[1]} {previous.name}"
    try:
        route = runtime.assist_route(turn.profile, turn.acts, text)
        if (route.entity, route.area) != (previous.entity, previous.area):
            return NAME_DEVICE
        result = await runtime.assist_power(turn.profile, {}, request.context, turn.acts,
                                            pilot_route=route, utterance=text)
    except Offline as err:
        return err.spoken
    except ValueError:
        return "I couldn't switch that device."
    if result.get("status") != "request_accepted":
        return "I couldn't confirm the change."
    return brief.reply(brief.DONE)
