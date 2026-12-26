"""Who speaks a reply: the device that listened, or the room's display.

A display is told to play an address of ours. Until it is known whether it will, the listening device's own request is
kept open, so if the display does not, the listener simply answers. The reply belongs to the display from the moment
the first byte of its audio is about to be sent, and to the listener from the moment the address is withdrawn. Both are
decided by one test-and-set with nothing awaited in between, so exactly one of them happens.

Measured on the kitchen display, 26 December 2026: it asks for the audio 7 to 12 ms after the call, once, also after 14
seconds idle, and the call fails at once when the address answers 410. It fetches the whole clip before playing.
Another Echo Dot, through assist_satellite.announce, asks after 0.13 s.
"""

import asyncio
import logging
import secrets
import time

from aiohttp import web

from homeassistant.components.http import HomeAssistantView

from .. import native
from ..core import identity
from ..relay import vs_service

_LOGGER = logging.getLogger(__name__)
# From the call until the display asks. Speech has 1.5 s of its own to start (it takes about 0.13 s).
FETCH_LIMIT = 0.5
SPEECH_LIMIT = 1.5
KEEP = 60
CHARACTERS_A_SECOND = 14  # for how long a reply is taken to be playing
OPEN = ("offered", "claimed")


class Reply:
    """offered -> claimed | withdrawn | cancelled; claimed -> ended."""

    def __init__(self, stream, silence=None, seconds=0):
        self.id = secrets.token_urlsafe(16)
        self.silence = silence
        self.until = time.monotonic() + seconds
        self.stream = stream
        self.state = "offered"
        self.decided = asyncio.Event()
        self.asked = asyncio.Event()

    def _to(self, new, *old):
        if self.state not in old:
            return False
        self.state = new
        self.decided.set()
        return True

    def claim(self):
        return self.state == "claimed" or self._to("claimed", "offered")

    def withdraw(self):
        return self._to("withdrawn", "offered")

    def cancel(self):
        return self._to("cancelled", "offered") or self._to("ended", "claimed")


class ReplyView(HomeAssistantView):
    """Serves a reply's audio to the display it was offered to. The address is unguessable and short-lived."""

    url = "/api/echo_experience/reply/{reply_id}.mp3"
    name = "api:echo_experience:reply"
    requires_auth = False

    def __init__(self, replies):
        self.replies = replies

    async def head(self, request, reply_id):
        reply = self.replies.get(reply_id)
        return web.Response(status=200 if reply and reply.state in OPEN else 410, content_type="audio/mpeg")

    async def get(self, request, reply_id):
        reply = self.replies.get(reply_id)
        if reply is None or reply.state not in OPEN:
            return web.Response(status=410)
        reply.asked.set()
        response = None
        try:
            async for chunk in reply.stream.async_stream_result():
                if not chunk:
                    continue
                if response is None:
                    if not reply.claim():
                        return web.Response(status=410)
                    response = web.StreamResponse(headers={"Content-Type": "audio/mpeg", "Cache-Control": "no-store"})
                    await response.prepare(request)
                elif reply.state != "claimed":
                    break
                await response.write(chunk)
        except (ConnectionError, asyncio.CancelledError):
            raise
        except Exception as err:  # noqa: BLE001 - no speech: before the claim the listener still answers
            _LOGGER.warning("The reply's speech failed (%s)", type(err).__name__)
        if response is None:
            return web.Response(status=410)
        await response.write_eof()
        return response


class Replies(dict):
    """The replies on offer, and the display each room's current one is on."""

    def __init__(self, hass):
        super().__init__()
        self.hass = hass
        self.current = {}
        self.registered = False

    def register(self):
        # A view cannot be taken away again, so one is registered per Home Assistant run and reads the live book.
        if not self.registered:
            self.hass.http.register_view(ReplyView(self))
            self.registered = True

    def open(self, room, reply):
        self.stop(room)
        self[reply.id] = self.current[room] = reply
        self.hass.loop.call_later(KEEP, self.pop, reply.id, None)

    def stop(self, room):
        """A newer request in this room: an older reply on another device is not started, or is ended. True when one was being spoken."""
        reply = self.current.pop(room, None)
        if reply is None:
            return False
        playing = reply.state == "claimed" and time.monotonic() < reply.until
        reply.cancel()
        if playing and reply.silence:
            self.hass.async_create_background_task(reply.silence(), "Echo Experience silence")
        return playing

    def _play(self, turn, speech, address):
        """The call that makes the reply's device fetch this address and play it, or None if it cannot."""
        if not turn.reply["display"]:
            return "assist_satellite", "announce", {"entity_id": turn.reply["satellite"], "media_id": address, "preannounce": False}
        service = vs_service(self.hass, turn.profile, "announce")
        return service and ("esphome", service, {
            "url": address, "message": speech, "audio_only": False, "chime": False, "chime_file": "", "volume": -1,
            "repeat": 1, "repeat_pause": 0, "tts_engine": "", "tts_language": "", "tts_voice": "",
        })

    async def elsewhere(self, turn, speech, stream, base):
        """Who has this reply: "elsewhere" (the display or speaker chosen for replies took it), "listener", or "nobody"
        when a newer request in the room took it back."""
        profile = turn.profile
        silence = (lambda: self.silence(profile)) if turn.reply["display"] else None
        reply = Reply(stream, silence, 1 + len(speech) / CHARACTERS_A_SECOND)
        play = self._play(turn, speech, f"{base}/api/echo_experience/reply/{reply.id}.mp3")
        if not play:
            return "listener"
        self.open(profile.get("area_id") or profile["id"], reply)
        call = self.hass.async_create_background_task(self.hass.services.async_call(*play, blocking=True), "Echo Experience reply")
        decided = asyncio.ensure_future(reply.decided.wait())
        asked = asyncio.ensure_future(reply.asked.wait())
        try:
            # It refused or is unreachable (the call ends in an error), it asked, or it did neither in time.
            await asyncio.wait({call, asked, decided}, timeout=FETCH_LIMIT, return_when=asyncio.FIRST_COMPLETED)
            if asked.done() and not reply.decided.is_set():
                await asyncio.wait({decided, call}, timeout=SPEECH_LIMIT, return_when=asyncio.FIRST_COMPLETED)
            if reply.withdraw():
                _LOGGER.warning("%s did not take the reply to turn %s; the listener answers", turn.reply["satellite"], turn.number)
            turn.mark("reply_" + reply.state)
            return {"withdrawn": "listener", "cancelled": "nobody"}.get(reply.state, "elsewhere")
        except asyncio.CancelledError:
            if reply.cancel() and silence:
                self.hass.async_create_background_task(silence(), "Echo Experience silence")
            raise
        finally:
            decided.cancel()
            asked.cancel()
            call.add_done_callback(_read)

    async def silence(self, profile):
        """Stop the display's reply where it can be stopped."""
        if service := vs_service(self.hass, profile, "announce_stop"):
            try:
                await self.hass.services.async_call("esphome", service, {}, blocking=True)
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Could not stop the display (%s)", type(err).__name__)


def _read(task):
    if not task.cancelled() and (err := task.exception()):
        _LOGGER.info("The display refused a reply (%s)", type(err).__name__)


def display_of(hass, profile):
    """The room's display, when it is up."""
    ident = identity(profile, "native")
    return ident if ident and native.satellite_up(hass, ident) else None
