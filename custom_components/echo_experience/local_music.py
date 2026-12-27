"""Music by an explicitly named artist, album or track through the model's own music path. Off by default."""

import asyncio
import contextlib
import logging
import re
import time

from . import top_songs
from .core import SENDING
from .radio import ACK_WAIT, player_ready

_LOGGER = logging.getLogger(__name__)
# Resolution may search providers; past this the request goes to the model with nothing written.
RESOLVE_WAIT = 10
NAME = re.compile(r"[\w][\w '&.-]{0,79}")
# A name holding any of these could be a second clause, a place, a qualifier or a different kind of request.
BLOCKED = re.compile(
    r"\b(?:and|or|then|except|unless|if|after|before|later|instead|not|don't|stop|cancel|another|turn|"
    r"switch|pause|shuffle|timer|volume|everywhere|tomorrow|tonight|here|there|in|on|at|for|from|through|"
    r"via|upstairs|downstairs|something|anything|similar|like|it|that|this|again|next|previous|louder|"
    r"quieter|sonos|speaker|but|without|no|never|what|when|how|which|why|who|where|can|could|would|set|"
    r"start|disable|enable|alarm|repeat|myself|me|playlist|radio|station|podcast|album|song|track|music|"
    r"songs|some|by|latest|newest|recent|last|first|live|version|remix|acoustic|please|now|loud|loudly|"
    r"quietly|softly)\b"
)
FORMS = (
    ("artist", r"play (?:some |something |(?:some )?(?:music|songs) )by (?P<artist>.+)"),
    ("album", r"play (?:the )?album (?P<title>.+?)(?: by (?P<artist>.+))?"),
    ("track", r"play (?:the )?(?:song|track) (?P<title>.+?)(?: by (?P<artist>.+))?"),
    ("track", r"play (?P<title>.+) by (?P<artist>.+)"),
)


def name_ok(text):
    return bool(text and NAME.fullmatch(text) and not BLOCKED.search(text))


def music_request(words):
    """Tool arguments for one explicit artist, album or track request, or None."""
    if words.count(" by ") > 1 or top_songs.request(words):
        return None
    for kind, pattern in FORMS:
        if m := re.fullmatch(pattern, words):
            names = m.groupdict()
            if not all(name_ok(v) for v in names.values() if v is not None):
                return None
            if kind == "artist":
                return {"action": "play", "media_type": "artist", "query": names["artist"]}
            args = {"action": "play", "media_type": kind, "query": names["title"]}
            if names.get("artist"):
                args["artist"] = names["artist"]
            return args
    return None


class NotSent(ValueError):
    """Nothing was written; the message is a fixed reason label safe for telemetry."""


async def dispatch(pilot, profile, request, user, satellite, args, timing):
    """Resolve and start playback in a background task.

    Returns the dispatch time and the task once a write is about to happen. Raises NotSent while nothing has been
    written: a resolver miss, an ambiguity, a different kind of match, a changed room or a slow resolution.
    """
    runtime = pilot.runtime
    hass = runtime.hass
    origin = request.device_id
    context = request.context
    player = runtime.speaker(profile, {})
    if not profile.get("music_assistant_entry") or not player_ready(pilot, profile, request, user, player):
        raise NotSent("player")
    wanted = args["media_type"]
    written = asyncio.Event()
    abandoned = []
    fields = timing.fields

    def on_write(kind):
        # Called before every write (shuffle, then play). Each one is checked; a refusal after the first write
        # leaves `written` set, so the turn ends as unconfirmed and never reaches the model.
        if abandoned:
            raise NotSent("timeout")
        if kind != wanted:
            raise NotSent("media_type")
        if not pilot.local_music or not player_ready(pilot, profile, request, user, player):
            raise NotSent("room_changed")
        if not written.is_set():
            written.set()
            timing.mark("dispatch")

    async def play():
        fields["outcome"] = "pending"
        try:
            # As for saved radio: 25 seconds for the write once resolution has finished.
            async with asyncio.timeout(RESOLVE_WAIT + 25):
                result = await runtime.execute(
                    profile, "music", dict(args), context, origin,
                    pilot_music={"on_write": on_write, "timing": timing},
                )
            if not written.is_set():
                raise NotSent("no_match")
            if result.get("status") != "request_accepted":
                raise ValueError
        except asyncio.CancelledError:
            fields["outcome"] = "cancelled"
            raise
        except Exception as err:
            if not written.is_set():
                fields["outcome"] = "not_sent"
                if isinstance(err, NotSent):
                    raise
                raise NotSent("validation") from err
            fields["outcome"] = "unconfirmed"
            _LOGGER.warning("Could not confirm local music (%s)", type(err).__name__)
            if fields.get("early_ack"):
                try:
                    if pilot.enabled and runtime.voice_area(profile, origin) == pilot.area:
                        await hass.services.async_call(
                            "assist_satellite", "announce",
                            {"entity_id": satellite, "preannounce": False,
                             "message": "I couldn't confirm that music."},
                            blocking=False, context=context,
                        )
                except Exception as notice:
                    _LOGGER.warning("Music failure announcement failed (%s)", type(notice).__name__)
            return False
        fields["outcome"] = "accepted"
        return True

    task = pilot.radio_task = hass.async_create_background_task(play(), "Echo local music")
    gate = asyncio.ensure_future(written.wait())
    try:
        await asyncio.wait({task, gate}, timeout=RESOLVE_WAIT, return_when=asyncio.FIRST_COMPLETED)
    except asyncio.CancelledError:
        # On the shared path a request that was replaced while its music was still being looked up plays nothing.
        if SENDING.get() is not None and not written.is_set():
            abandoned.append(True)
            task.cancel()
        raise
    finally:
        gate.cancel()
    if written.is_set():
        return time.monotonic(), task
    if not task.done():
        # Nothing has been written, and from here nothing can be: a search that ignores the cancellation and
        # returns a match later is refused at its first write, so the model's own attempt cannot be doubled.
        abandoned.append(True)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await asyncio.wait({task}, timeout=1)
        raise NotSent("timeout")
    task.result()  # Raises the NotSent reason.
    raise NotSent("no_match")


async def acknowledge(task, timing):
    """Answer early once the request is out; a late failure is announced, never retried."""
    await asyncio.wait({task}, timeout=ACK_WAIT)
    timing.fields["early_ack"] = not task.done()
    if task.done() and (task.cancelled() or task.exception()):
        return False
    return timing.fields["early_ack"] or task.result()
