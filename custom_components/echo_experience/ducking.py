"""Restore-safe, shared-speaker ducking for configured Assist satellites."""
import asyncio
import logging
import math
import time
from datetime import timedelta

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import callback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store

from .core import satellites, input_satellites, volume_level

_LOGGER = logging.getLogger(__name__)
ACTIVE_STATES = {'listening', 'processing', 'responding', 'thinking', 'speaking'}
EPSILON = 0.0001
# States in which a voice device is itself talking. When it goes idle from one of these its turn is over, so the
# music comes back after this long; idle from listening or processing may be a request on its way to the Echo
# (a relay input hands over and goes idle), and waits the profile's restore_delay for that Echo to take it up.
SPEAKING_STATES = {'responding', 'speaking'}
ANSWER_END_DELAY = 0.2
# A request dealt with silently (turn_over) ends its devices' turn for this long, unless one listens again first.
OVER_SECONDS = 5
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
        self.stop_listener = None
        self.clock = clock
        self.store = store if store is not None else Store(hass, 1, 'echo_experience.ducking')
        self.voice_sensor = voice_sensor
        self._set_profiles(profiles)
        self.watch = None
        self.leases = {}
        self.settling = {}
        self.started = {}
        self.last_active = {}
        self.spoke = {}
        self.over = {}
        self.later = None
        self.wake = None
        self.lock = asyncio.Lock()
        self.unsubscribers = []
        self.task = None
        self.dirty = False
        self.closed = False

    def _set_profiles(self, profiles):
        self.sources = {}
        for p in profiles:
            cfg = p.get('ducking', {})
            if not cfg.get('enabled', False):
                continue
            # Both voice identities of the Echo (browser and native Kiosk) plus its input satellites and companions (deduplicated).
            sensor = self.voice_sensor(p) if self.voice_sensor else None
            for satellite in dict.fromkeys([*satellites(p), *input_satellites(p), *cfg.get('additional_satellites', []), *([sensor] if sensor else [])]):
                self.sources.setdefault(satellite, []).append(cfg)
        self.players = {e for configs in self.sources.values() for c in configs for e in c['players']}

    @callback
    def update_profiles(self, profiles):
        """Change the watched players without losing volume leases or active turns."""
        self._set_profiles(profiles)
        self._watch_players()
        self._changed(None)

    def _watch_players(self):
        if self.watch:
            self.watch()
        watched = self.players | set(self.sources) | set(self.leases)
        self.watch = async_track_state_change_event(self.hass, watched, self._changed) if watched else None

    async def async_start(self):
        saved = await self.store.async_load()
        self.leases = (saved or {}).get('volumes', {})
        # Recover an interrupted session before starting fresh voice ownership.
        for player in list(self.leases):
            await self._restore(player)
        self._watch_players()
        if self.later is None:
            self.later = lambda delay: async_call_later(self.hass, delay, self._changed)
        self.unsubscribers.append(async_track_time_interval(self.hass, self._changed, timedelta(seconds=1)))
        self.stop_listener = self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._stopping)
        self.unsubscribers.append(self.stop_listener)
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
        # Fired, so already unsubscribed: doing it again is logged as an error at every shutdown.
        if self.stop_listener in self.unsubscribers:
            self.unsubscribers.remove(self.stop_listener)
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
        # the ducked level because this read as someone else having changed the volume. The level from before is
        # kept apart from the one to return to, which a volume request during the turn may have changed.
        before = lease.get('before', lease['original'])
        unreported = not lease.get('seen') and abs(current - before) < EPSILON
        # A level stepped down onto the ducked one is already where it belongs, if the speaker is there: a duck that
        # failed leaves it where it was, and a level said since must still be sent.
        if (abs(lease['original'] - lease['ducked']) >= EPSILON or not at_ducked) and (at_ducked or (unreported and player not in self.settling)):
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
        if self.clock() < self.settling.get(player, -math.inf) and min(abs(current - lease['original']), abs(current - before)) < EPSILON:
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
        return await self._return_level(player, lambda original: original + delta)

    async def set(self, player, level):
        """The same for "set the volume to 30": the ducked speaker returns at level when the turn ends, rather than
        jumping to it under the answer. Returns that level, or None when the speaker is not ducked."""
        return await self._return_level(player, lambda original: level)

    async def _return_level(self, player, change):
        async with self.lock:
            lease = self.leases.get(player)
            if lease is None or self.closed:
                return None
            lease.setdefault('before', lease['original'])
            lease['original'] = min(1.0, max(0.0, round(change(lease['original']), 2)))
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
            soonest = math.inf
            for satellite, configs in self.sources.items():
                state = self.hass.states.get(satellite)
                active = state is not None and state.state in ACTIVE_STATES
                if active:
                    self.started.setdefault(satellite, now)
                    self.last_active[satellite] = now
                    self.spoke[satellite] = state.state in SPEAKING_STATES
                    if state.state == 'listening' and now > self.over.get(satellite, math.inf):
                        self.over.pop(satellite, None)  # a new request
                else:
                    started = self.started.pop(satellite, None)
                    if started is not None and now - started >= min(c['max_duration'] for c in configs):
                        self.last_active.pop(satellite, None)
                    elif started is not None:
                        # The moment it stopped, as near as a state change tells: the delays below count from here.
                        self.last_active[satellite] = now
                for cfg in configs:
                    within_limit = not active or now - self.started[satellite] < cfg['max_duration']
                    ended = self.spoke.get(satellite) or now - self.over.get(satellite, -math.inf) < OVER_SECONDS
                    delay = min(cfg['restore_delay'], ANSWER_END_DELAY) if ended else cfg['restore_delay']
                    left = self.last_active.get(satellite, -math.inf) + delay - now
                    cooling = state is not None and state.state == 'idle' and left > 0
                    if cooling:
                        soonest = min(soonest, left)
                    if within_limit and (active or cooling):
                        for player in cfg['players']:
                            desired[player] = min(desired.get(player, 1), cfg['volume_factor'])
            self._wake_in(soonest)
            for player, lease in self.leases.items():
                level = self._volume(player)
                if level is not None and abs(level - lease['ducked']) < EPSILON:
                    lease['seen'] = True
            for player in list(self.leases):
                if player not in desired or self.leases[player].get('restoring'):
                    await self._restore(player)
            ducks = {}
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
                self.leases[player] = {'original': current, 'ducked': target, 'before': current}
                ducks[player] = target
            if ducks:
                await self._save()  # Recovery must be durable before any volume change.
                # Together: one after another, the last of the kitchen's went down 0.08 s after the first.
                await asyncio.gather(*(self._duck(player, target) for player, target in ducks.items()))

    async def _duck(self, player, target):
        try:
            await self._set_volume(player, target)
        except Exception:
            _LOGGER.warning('Could not duck %s; recovery record retained', player, exc_info=True)

    def turn_over(self, satellites):
        """A request these voice devices heard was carried out without anything being said (a volume step done
        by the relay): nothing follows their going idle, so the music need not wait for an Echo to take over."""
        now = self.clock()
        for satellite in satellites:
            self.over[satellite] = now

    def _wake_in(self, seconds):
        """Look again when the earliest restore falls due, rather than at the next one-second tick."""
        if self.wake is not None:
            self.wake()
            self.wake = None
        if self.later is not None and math.isfinite(seconds):
            self.wake = self.later(seconds + 0.01)

    async def async_close(self):
        self.closed = True
        if self.watch:
            self.watch()
            self.watch = None
        self._wake_in(math.inf)
        for unsubscribe in self.unsubscribers:
            unsubscribe()
        self.unsubscribers.clear()
        if self.task is not None and not self.task.done():
            await self.task
        async with self.lock:
            for player in list(self.leases):
                await self._restore(player)
