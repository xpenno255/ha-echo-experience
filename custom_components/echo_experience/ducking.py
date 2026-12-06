"""Restore-safe, shared-speaker ducking for configured Assist satellites."""
import asyncio
import logging
import math
import time
from datetime import timedelta

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store

from .core import satellites, input_satellites, volume_level

_LOGGER = logging.getLogger(__name__)
ACTIVE_STATES = {'listening', 'processing', 'responding', 'thinking', 'speaking'}
EPSILON = 0.0001
# How long a speaker restored without having reported its duck is watched for that report.
SETTLE_SECONDS = 6


class DuckingManager:
    """One volume lease per speaker, shared by all active voice devices.

    Originals are journalled before changing volume. Restoration only changes a
    speaker still at our ducked level, preserving intentional volume adjustments.
    """

    def __init__(self, hass, profiles, *, store=None, clock=time.monotonic, voice_sensor=None):
        """voice_sensor(profile) -> entity id of the Kiosk's own turn state, or None. A relayed turn runs on the
        Echo after its input satellite has gone idle and leaves Home Assistant's satellite entity idle throughout,
        so only that sensor says the Echo is still working out or speaking the answer."""
        self.hass = hass
        self.clock = clock
        self.store = store if store is not None else Store(hass, 1, 'echo_experience.ducking')
        self.sources = {}
        for p in profiles:
            cfg = p.get('ducking', {})
            if not cfg.get('enabled', False):
                continue
            # Both voice identities of the Echo (browser and native Kiosk) plus its input satellites and companions (deduplicated).
            sensor = voice_sensor(p) if voice_sensor else None
            for satellite in dict.fromkeys([*satellites(p), *input_satellites(p), *cfg.get('additional_satellites', []), *([sensor] if sensor else [])]):
                self.sources.setdefault(satellite, []).append(cfg)
        self.players = {e for configs in self.sources.values() for c in configs for e in c['players']}
        self.leases = {}
        self.settling = {}
        self.started = {}
        self.last_active = {}
        self.lock = asyncio.Lock()
        self.unsubscribers = []
        self.task = None
        self.dirty = False
        self.closed = False

    async def async_start(self):
        saved = await self.store.async_load()
        self.leases = (saved or {}).get('volumes', {})
        # Recover an interrupted session before starting fresh voice ownership.
        for player in list(self.leases):
            await self._restore(player)
        watched = self.players | set(self.sources) | set(self.leases)
        if watched:
            self.unsubscribers.append(async_track_state_change_event(self.hass, watched, self._changed))
            self.unsubscribers.append(async_track_time_interval(self.hass, self._changed, timedelta(seconds=1)))
        self.unsubscribers.append(self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._stopping))
        await self.async_reconcile()

    @callback
    def _changed(self, _event):
        if self.closed:
            return
        self.dirty = True
        if self.task is None or self.task.done():
            self.task = self.hass.async_create_task(self._drain(), 'Echo Experience music ducking')

    async def _drain(self):
        while self.dirty and not self.closed:
            self.dirty = False
            try:
                await self.async_reconcile()
            except Exception:
                _LOGGER.exception('Could not update music ducking; volume journal retained')

    async def _stopping(self, _event):
        await self.async_close()

    async def _save(self):
        await self.store.async_save({'volumes': self.leases})

    def _volume(self, player):
        return volume_level(self.hass.states.get(player))

    async def _set_volume(self, player, volume):
        async with asyncio.timeout(10):
            await self.hass.services.async_call(
                'media_player', 'volume_set', {'entity_id': player, 'volume_level': volume}, blocking=True
            )

    async def _restore(self, player):
        lease = self.leases[player]
        current = self._volume(player)
        if current is None:
            return  # Keep the recovery journal until this player returns.
        at_ducked = abs(current - lease['ducked']) < EPSILON
        if at_ducked:
            lease['seen'] = True
        # The speaker took the duck but has not reported it: its state still shows the level from before. A Sonos
        # pair starting a stream reported 3.9 s late on 2026-12-06, after the answer had ended, and was left at
        # the ducked level because this read as someone else having changed the volume.
        unreported = not lease.get('seen') and abs(current - lease['original']) < EPSILON
        # A level stepped down onto the ducked one is already where it belongs.
        if abs(lease['original'] - lease['ducked']) >= EPSILON and (at_ducked or (unreported and player not in self.settling)):
            lease['restoring'] = True
            await self._save()
            try:
                await self._set_volume(player, lease['original'])
            except Exception:
                _LOGGER.warning('Could not restore volume on %s; will retry', player, exc_info=True)
                return
            if not at_ducked:
                # Sent blind. Keep the speaker for a while in case the ducked level still turns up in its state.
                self.settling[player] = self.clock() + SETTLE_SECONDS
            observed = self._volume(player)
            if observed is None or abs(observed - lease['ducked']) < EPSILON:
                return  # Wait for the actual state acknowledgement before releasing.
        if self.clock() < self.settling.get(player, -math.inf) and abs(current - lease['original']) < EPSILON:
            return
        # Back at its level, or at a different one: another controller or the user changed the volume.
        self.settling.pop(player, None)
        del self.leases[player]
        await self._save()

    async def step(self, player, delta):
        """Move the level a ducked speaker goes back to, for "turn it up" said while the music is held down.

        The speaker stays ducked for the rest of the turn and returns at the new level. Returns that level, or
        None when the speaker is not ducked: its volume is then the caller's to set.
        """
        async with self.lock:
            lease = self.leases.get(player)
            if lease is None or self.closed:
                return None
            lease['original'] = min(1.0, max(0.0, round(lease['original'] + delta, 2)))
            await self._save()
            if lease.get('restoring'):
                # Already on its way back to the old level: send the new one after it.
                await self._set_volume(player, lease['original'])
            return lease['original']

    async def async_reconcile(self):
        async with self.lock:
            if self.closed:
                return
            now = self.clock()
            desired = {}
            for satellite, configs in self.sources.items():
                state = self.hass.states.get(satellite)
                active = state is not None and state.state in ACTIVE_STATES
                if active:
                    self.started.setdefault(satellite, now)
                    self.last_active[satellite] = now
                else:
                    started = self.started.pop(satellite, None)
                    if started is not None and now - started >= min(c['max_duration'] for c in configs):
                        self.last_active.pop(satellite, None)
                for cfg in configs:
                    within_limit = not active or now - self.started[satellite] < cfg['max_duration']
                    cooling = (state is not None and state.state == 'idle'
                               and now - self.last_active.get(satellite, -math.inf) < cfg['restore_delay'])
                    if within_limit and (active or cooling):
                        for player in cfg['players']:
                            desired[player] = min(desired.get(player, 1), cfg['volume_factor'])
            for player, lease in self.leases.items():
                level = self._volume(player)
                if level is not None and abs(level - lease['ducked']) < EPSILON:
                    lease['seen'] = True
            for player in list(self.leases):
                if player not in desired or self.leases[player].get('restoring'):
                    await self._restore(player)
            for player, factor in desired.items():
                if player in self.leases:
                    continue  # Never multiply an already-ducked volume again.
                state = self.hass.states.get(player)
                current = self._volume(player)
                if state is None or state.state != 'playing' or current is None or current == 0:
                    continue
                target = min(current, round(current * factor, 2))
                if target == current:
                    continue
                self.leases[player] = {'original': current, 'ducked': target}
                await self._save()  # Recovery must be durable before the volume change.
                try:
                    await self._set_volume(player, target)
                except Exception:
                    _LOGGER.warning('Could not duck %s; recovery record retained', player, exc_info=True)

    async def async_close(self):
        self.closed = True
        for unsubscribe in self.unsubscribers:
            unsubscribe()
        self.unsubscribers.clear()
        if self.task is not None and not self.task.done():
            await self.task
        async with self.lock:
            for player in list(self.leases):
                await self._restore(player)
