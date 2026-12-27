"""What a finished command says, written from its result instead of by a second call to the model.

None means the result is something to be put into words (a forecast, search results, a list), or did not go as
asked, and the model answers as before.
"""

from ..core import normalize_timer_name, spoken_seconds, timer_words
from ..kitchen_nlu import duration
from ..relay import REPLY_VOLUME, REPLY_VOLUME_LIMIT, REPLY_VOLUME_SET, REPLY_VOLUME_CAPPED

DONE = "OK."
STOPPED = "Stopped."


def _volume(args, result):
    direction = {"volume_up": 1, "volume_down": -1}.get(args.get("action"))
    if direction:
        if result.get("status") == "at_limit":
            return REPLY_VOLUME_LIMIT[direction]
        return "" if result.get("playing") else REPLY_VOLUME[direction]
    if result.get("capped"):
        return REPLY_VOLUME_CAPPED.format(n=result["volume"])
    return "" if result.get("playing") else REPLY_VOLUME_SET.format(n=result["volume"])


def _music(args, result):
    action = args.get("action", "play")
    if action in ("volume", "volume_up", "volume_down"):
        return _volume(args, result) if result.get("status") in ("completed", "at_limit") else None
    if result.get("status") != "request_accepted":
        return None
    return STOPPED if action == "stop" else DONE


def _timer(args, result):
    if result.get("status") == "dismissed":
        return "Timer stopped."
    if result.get("status") != "completed":
        return None
    operation = args.get("operation", "start")
    which = _called(args.get("name"))
    if operation == "start":
        return f"{which} set for {duration(int(args['seconds']))}."
    if operation == "add":
        return f"Added {duration(int(result.get('added_seconds') or 60))}."
    done = {"cancel": "cancelled", "pause": "paused", "resume": "resumed"}.get(operation)
    return f"{which} {done}." if done else None


def _called(name):
    """"Potatoes timer", or plain "Timer" when it has no name or is only named after its length."""
    name = normalize_timer_name(name)
    if name in ("", "none", "null", "timer") or spoken_seconds(timer_words(name)) is not None:
        return "Timer"
    return f"{name[:1].upper()}{name[1:]} timer"


def _message(args, result):
    return result.get("message")


def _accepted(args, result):
    return DONE if result.get("status") == "request_accepted" else None


def _shown(args, result):
    return DONE


SENTENCES = {
    "echo_music": _music,
    "echo_timer": _timer,
    "echo_alarm": _message,
    "echo_heating": _message,
    "echo_recipe": _message,
    "echo_power": _accepted,
    "echo_tv": _accepted,
    "echo_lights": _accepted,
    "echo_show": _shown,
    "execute_services": lambda args, result: DONE if result.get("success") is True else None,
}


def sentence(name, args, result, failed):
    """The sentence for one finished tool call, "" for one that needs none, or None to leave it to the model."""
    if isinstance(result, dict) and isinstance(result.get("say"), str):
        return result["say"]  # a device that is offline: said as it is, and not tried another way
    write = SENTENCES.get(name.split("__")[-1])
    if failed or write is None or not isinstance(result, dict) or "error" in result:
        return None
    try:
        return write(args, result)
    except (KeyError, TypeError, ValueError):
        return None


def joined(sentences):
    """Several commands in one request, in order; "OK." once, and not at all beside something that says more."""
    said = list(dict.fromkeys(s for s in sentences if s))
    if len(said) > 1 and DONE in said:
        said.remove(DONE)
    return " ".join(said)
