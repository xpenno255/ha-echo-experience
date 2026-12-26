"""One view of an Echo's voice timers, wherever Home Assistant keeps them.

Up to Home Assistant 2026.11 every voice timer lived in the intent component's timer manager, and a voice device
took part by registering a handler there. From 2026.12 an ESPHome voice satellite (the Kiosk's native runtime) has
a timer list entity instead: its timers are items of that entity, the manager no longer knows the device, and
nothing the manager starts reaches it.

`Timers` gives the rest of the integration the manager's shape over both: `timers` (id -> a record with the
manager's field names), `is_timer_device`, and start, cancel, pause, unpause and add time, each sent to whichever
side owns the device or the timer. The browser runtime (Voice Satellite) still registers with the manager.

Everything about timer lists fails soft: a Home Assistant without them, or with a different private layout,
leaves the manager path exactly as it was.
"""
import inspect
import logging
import math
from datetime import timedelta

from .core import sending

_LOGGER = logging.getLogger(__name__)
LIST_DOMAIN = 'timer_list'
_warned = set()


def _warn_once(key, message, *args):
    if key in _warned:
        return
    _warned.add(key)
    _LOGGER.warning(message, *args)


async def settle(value):
    """Await what needs awaiting: the manager's calls are plain, the timer list's are coroutines."""
    if inspect.isawaitable(value):
        return await value
    return value


def manager_device(manager, device_id):
    """Whether a device has registered with the intent timer manager."""
    if manager is None:
        return False
    check = getattr(manager, 'is_timer_device', None)
    if callable(check):
        try:
            return bool(check(device_id))
        except Exception:  # noqa: BLE001
            return False
    return device_id in (getattr(manager, 'handlers', None) or {})


def _status(item):
    status = getattr(item, 'status', None)
    return str(getattr(status, 'value', status))


class ListTimer:
    """A timer list item under the timer manager's field names."""

    def __init__(self, item, device_id, now):
        self.id = item.timer_id
        self.name = item.name
        self.device_id = device_id
        self.is_active = _status(item) == 'active'
        self.seconds_left = max(0, math.ceil(item.remaining_at(now).total_seconds()))
        # The manager's created_seconds grew when time was added; the list calls that total_duration.
        self.created_seconds = math.ceil(item.total_duration.total_seconds())
        # What the timer was asked for never changes: "the two minute timer" is told by it.
        asked = int(round(item.created_duration.total_seconds()))
        self.start_hours, self.start_minutes, self.start_seconds = asked // 3600, asked % 3600 // 60, asked % 60


class Timers:
    def __init__(self, hass, manager, device_ids=()):
        self.hass, self.manager = hass, manager
        self.device_ids = [d for d in dict.fromkeys(device_ids) if d]

    # ---- timer lists ------------------------------------------------------------------------
    def list_for(self, device_id):
        """The device's timer list entity object, or None (no such entity, or no timer lists in this version)."""
        if not device_id:
            return None
        try:
            from homeassistant.components.timer_list import async_get_timer_list_entity
            from homeassistant.helpers import entity_registry as er
        except Exception:  # noqa: BLE001 - before 2026.12 there are no timer lists
            return None
        try:
            for entry in er.async_entries_for_device(er.async_get(self.hass), device_id):
                if entry.domain == LIST_DOMAIN and not entry.disabled_by:
                    entity = async_get_timer_list_entity(self.hass, entry.entity_id)
                    if entity is not None:
                        return entity
        except Exception as err:  # noqa: BLE001
            _warn_once('lists', 'Echo Experience: timer lists cannot be read (%s); only the timer manager is used', err)
        return None

    @staticmethod
    def connected(entity):
        """A timer list outlives its device's connection, and what changes meanwhile never reaches the device."""
        return bool(getattr(getattr(entity, '_entry_data', None), 'available', True))

    def _now(self):
        from homeassistant.util import dt as dt_util
        return dt_util.utcnow()

    def _list_timers(self):
        found = {}
        for device_id in self.device_ids:
            entity = self.list_for(device_id)
            if entity is None:
                continue
            try:
                now = self._now()
                for item in entity.timers:
                    if _status(item) in ('active', 'paused'):
                        found[item.timer_id] = ListTimer(item, device_id, now)
            except Exception as err:  # noqa: BLE001
                _warn_once('items', 'Echo Experience: the timers of %s cannot be read (%s)', getattr(entity, 'entity_id', device_id), err)
        return found

    def running_in(self, entity, device_id):
        """The timers a timer list still ran, with the time each ends (None while paused).

        Also for a list Home Assistant has removed: it drops the entity as it stands, so a timer that is active or
        paused there was neither cancelled nor finished, but lost.
        """
        now = self._now()
        return [(ListTimer(item, device_id, now), item.finishes_at.timestamp() if _status(item) == 'active' else None)
                for item in entity.timers if _status(item) in ('active', 'paused')]

    def _owner(self, timer_id):
        """The timer list holding this timer, or None when it is the manager's."""
        for device_id in self.device_ids:
            entity = self.list_for(device_id)
            if entity is not None and any(item.timer_id == timer_id for item in entity.timers):
                return entity
        return None

    # ---- the manager's shape ----------------------------------------------------------------
    @property
    def timers(self):
        both = dict(getattr(self.manager, 'timers', None) or {})
        both.update(self._list_timers())
        return both

    def is_timer_device(self, device_id):
        entity = self.list_for(device_id)
        if entity is not None:
            return self.connected(entity)
        return manager_device(self.manager, device_id)

    async def start_timer(self, device_id, hours=None, minutes=None, seconds=None, language=None, name=None):
        sending()
        entity = self.list_for(device_id)
        if entity is None:
            if self.manager is None:
                raise ValueError('Home Assistant has no timer manager')
            return self.manager.start_timer(device_id=device_id, hours=hours, minutes=minutes, seconds=seconds,
                                            language=language, name=name)
        if not self.connected(entity):
            raise ValueError("The Echo's voice device is not connected")
        duration = timedelta(hours=hours or 0, minutes=minutes or 0, seconds=seconds or 0)
        return await entity.async_create_timer(name=name, duration=duration)

    async def cancel_timer(self, timer_id):
        sending()
        entity = self._owner(timer_id)
        if entity is None:
            return self.manager.cancel_timer(timer_id)
        await entity.async_cancel_timer(timer_id)

    async def pause_timer(self, timer_id):
        sending()
        entity = self._owner(timer_id)
        if entity is None:
            return self.manager.pause_timer(timer_id)
        await entity.async_pause_timer(timer_id)

    async def unpause_timer(self, timer_id):
        sending()
        entity = self._owner(timer_id)
        if entity is None:
            return self.manager.unpause_timer(timer_id)
        await entity.async_unpause_timer(timer_id)

    async def add_time(self, timer_id, seconds):
        sending()
        entity = self._owner(timer_id)
        if entity is None:
            return self.manager.add_time(timer_id, seconds)
        await entity.async_add_time(timer_id, timedelta(seconds=seconds))

    # ---- a timer Home Assistant lost --------------------------------------------------------
    def forget(self, device_id, timer_id, name=None, total_seconds=0):
        """Tell the device a timer Home Assistant no longer has is gone, as a cancelled event would have.

        Returns True when the device was told, False when it could not be, and None when the device has no timer
        list (the caller then goes through the manager's handler).
        """
        entity = self.list_for(device_id)
        if entity is None:
            return None
        data = getattr(entity, '_entry_data', None)
        client = getattr(data, 'client', None)
        if client is None or not getattr(data, 'available', False) or not timer_id:
            return False
        try:
            from aioesphomeapi import VoiceAssistantTimerEventType
            client.send_voice_assistant_timer_event(VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_CANCELLED,
                                                    timer_id, name, int(total_seconds or 0), 0, False)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning('Echo Experience: could not clear a stale timer on the Echo: %s', err)
            return False
        return True
