"""Who owns a request, and what became of each thing it set out to change."""

import asyncio
from dataclasses import dataclass, field
from enum import StrEnum
import itertools
import logging
import time

from homeassistant.core import callback

from ..core import SENDING

_LOGGER = logging.getLogger(__name__)
# A device that has not answered in this time is reported as unconfirmed and holds nothing else up.
SEND_LIMIT = 30
_numbers = itertools.count(1)


class State(StrEnum):
    DISPATCHING = "dispatching"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    UNKNOWN = "unknown"
    ABANDONED = "abandoned"  # certainly never sent


class Superseded(Exception):
    """The request was replaced before this part of it was sent."""


@dataclass
class Claim:
    """sent: a service that changes something was called for it, or a timer was changed."""

    name: str
    state: State = State.DISPATCHING
    sent: bool = False


def reads_only(domain, service):
    """conversation.process is only used to ask which music was meant."""
    return domain in ("weather", "conversation") or (domain == "music_assistant" and service.startswith(("get_", "search")))


@callback
def saw_service(event):
    """Home Assistant tells of a service call just before it is made, in the task that makes it."""
    if (claim := SENDING.get()) is not None and not reads_only(event.data.get("domain", ""), event.data.get("service", "")):
        claim.sent = True


@dataclass
class Turn:
    """heard, satellite: the device that listened. acts, acts_satellite: the device whose timers, screen and tools the
    request uses, which is where the room's timers ring. reply: where the answer goes when that is not the listener,
    as {"display": bool, "satellite": entity}. In a room with one device all three are the same."""

    profile: dict
    heard: str
    satellite: str | None
    acts: str
    raw: str
    text: str
    acts_satellite: str | None = None
    reply: dict | None = None
    number: int = field(default_factory=lambda: next(_numbers))
    started: float = field(default_factory=time.monotonic)
    cancelled: bool = False
    claims: list = field(default_factory=list)
    marks: dict = field(default_factory=dict)
    route: str = "none"
    tools: list = field(default_factory=list)
    tasks: set = field(default_factory=set)
    spoken: str = ""  # what Home Assistant has been given to speak as it came
    failed: bool = False  # a tool said that it could not do what was asked
    hushed: bool = False  # this request's wake word ended a reply that was being spoken

    def mark(self, name):
        self.marks.setdefault(name, round((time.monotonic() - self.started) * 1000, 1))

    @property
    def touched(self):
        """True once anything may have been changed: from then on nothing is tried a second way."""
        return any(c.sent or c.state in (State.DISPATCHING, State.ACCEPTED, State.UNKNOWN) for c in self.claims)

    @property
    def done(self):
        """Everything it set out to change was accepted."""
        return bool(self.claims) and all(c.state is State.ACCEPTED for c in self.claims)


class Owner:
    """Sends what a request changes, in tasks the integration owns.

    Home Assistant cancels a request at whatever it is waiting on when its device hears the wake word again, a call
    to a light included. What has not sent anything yet (it is still looking something up) ends there. What has, is
    finished and recorded.
    """

    def __init__(self, hass):
        self.hass = hass
        self.tasks = set()

    async def send_rules(self, turn, work):
        """Run the rules, which send what they decide themselves."""
        claim = Claim("rules")
        try:
            return await self._own(turn, claim, work, None)
        finally:
            if claim.sent:
                turn.claims.append(claim)

    async def send(self, turn, name, work, *, limit=SEND_LIMIT):
        """Run work (a coroutine function) once and return its result. Never called again for the same thing."""
        claim = Claim(name)
        turn.claims.append(claim)
        return await self._own(turn, claim, work, limit)

    async def _own(self, turn, claim, work, limit):
        if turn.cancelled:
            claim.state = State.ABANDONED
            raise Superseded(claim.name)

        async def owned():
            SENDING.set(claim)
            try:
                async with asyncio.timeout(limit):
                    result = await work()
            except (TimeoutError, asyncio.CancelledError) as err:
                claim.state = State.UNKNOWN if claim.sent else State.ABANDONED
                if isinstance(err, TimeoutError):
                    _LOGGER.warning("Turn %s: no answer to %s within %s s", turn.number, claim.name, limit)
                raise
            except Exception:
                claim.state = State.REJECTED
                raise
            data = getattr(result, "data", result)
            if getattr(result, "error", False) is True or isinstance(data, dict) and "error" in data:
                # A tool tells the model what is wrong instead of raising. It has done nothing unless something was sent.
                claim.state = State.UNKNOWN if claim.sent else State.REJECTED
            else:
                claim.state = State.ACCEPTED
            return result

        task = self.hass.async_create_background_task(owned(), f"Echo Experience {claim.name}")
        self.tasks.add(task)
        turn.tasks.add(task)
        task.add_done_callback(self._finished)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if not claim.sent:
                task.cancel()
            raise

    def _finished(self, task):
        self.tasks.discard(task)
        if not task.cancelled():
            task.exception()  # read here: nobody else is left to when the request itself was cancelled

    async def settled(self, turn):
        """When everything the turn started has ended, so that its record says how."""
        if turn.tasks:
            await asyncio.wait(turn.tasks)
