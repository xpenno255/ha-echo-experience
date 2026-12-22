"""Answer a voice request while the service call it already sent is still finishing."""

import asyncio
import logging

from .core import match_identity

_LOGGER = logging.getLogger(__name__)
ACK_WAIT = 0.15


async def finish(runtime, profile, origin, work, *, limit, late, context):
    """Run work, the write itself. True once it is done, False if it is still going after ACK_WAIT.

    A failure inside ACK_WAIT is raised as if the call had been awaited. After that the answer has been given, so a
    failure is spoken on the Echo that asked (late says what). The write is never sent again.
    """
    answered = False

    async def run():
        try:
            async with asyncio.timeout(limit):
                await work
        except Exception as err:
            if not answered:
                raise
            _LOGGER.warning("A request failed after it was acknowledged (%s)", type(err).__name__)
            try:
                ident = match_identity(profile, device_id=origin)
                satellite = ident["satellite"] if ident else runtime.relay_control(profile, origin)
                if satellite and runtime.profile(profile["id"]) == profile:
                    await runtime.hass.services.async_call(
                        "assist_satellite", "announce",
                        {"entity_id": satellite, "preannounce": False, "message": late},
                        blocking=False, context=context,
                    )
            except Exception as notice:  # noqa: BLE001 - the request itself is over
                _LOGGER.warning("The failure could not be announced (%s)", type(notice).__name__)

    task = runtime.hass.async_create_background_task(run(), "Echo acknowledged request")
    try:
        await asyncio.wait({task}, timeout=ACK_WAIT)
    except asyncio.CancelledError:
        answered = True
        raise
    if task.done():
        task.result()
        return True
    answered = True
    return False
