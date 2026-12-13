"""Wake word hand-off: one input satellite hears the wake word, another supplies the audio.

An Echo Dot detects "Alexa" very reliably but its recordings of the request are what speech-to-text has to live
with. A reSpeaker beside it records better, and with Home Assistant's wake word verification it can hand over the
audio from before a run started. So when the Dot (an "ear") starts listening, the reSpeaker (the "audio" satellite)
is told to start a run of its own that includes its buffered audio (xpenno255/esphome-va-handoff, the
`external_wake` action). Home Assistant verifies the wake word in that audio and starts the request where the
wake word ends.

Both satellites then relay the same request. The audio satellite's is the one that counts. The ear's is the
fallback: it is used when the audio satellite's run does not start, is refused, hears nothing, or takes too long,
so a fault on the audio satellite leaves the Echo working as it did before. Exactly one of the two is acted on.

Nothing is configured: the hand-off is on for a profile when exactly one of its input satellites has the
`external_wake` action and it has at least one other input satellite. `relay.handoff: false` turns it off.
"""
import asyncio
import logging
import time

from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_change_event

from . import native
from .core import input_satellites

_LOGGER = logging.getLogger(__name__)
ACTION = 'external_wake'
IDLE = 'idle'
DOWN = (None, 'unavailable', 'unknown')
# A hand-off belongs to requests that arrive this soon after it; later ones are a new wake word.
RECORD_TTL = 30
# The audio satellite starts its run about 0.2 s after it is asked. Not started by now, it will not.
START_GRACE = 1.5
# With the ear's request in hand, how long the audio satellite's may still take before the ear's is used.
WAIT = 3.0
POLL = 0.05


class WakeHandoff:
    def __init__(self, hass, runtime, clock=time.monotonic, sleep=asyncio.sleep):
        self.hass, self.runtime, self.clock, self.sleep = hass, runtime, clock, sleep
        self.unsubscribe = None
        self.records = {}
        self.configure()

    def configure(self):
        self.watched = {s: p for p in self.runtime.profiles if p['relay'].get('handoff', True) and len(input_satellites(p)) > 1
                        for s in input_satellites(p)}

    def refresh(self):
        self.stop()
        self.configure()
        self.records = {k: v for k, v in self.records.items()
                        if all(self.watched.get(v[key], {}).get('id') == k for key in ('audio', 'ear'))}
        self.start()

    # ---- which satellite is which -----------------------------------------------------------
    def action(self, entity_id):
        """The esphome service that starts a handed-off run on this satellite, or None when it has none."""
        device_id = self.runtime.device_of(entity_id)
        node = native.node_name(self.hass, {'device_id': device_id}) if device_id else None
        name = f'{node}_{ACTION}' if node else None
        return name if name and self.hass.services.has_service('esphome', name) else None

    def roles(self, p):
        """(audio satellite, its service, the ears) for a profile, or None while the hand-off does not apply."""
        if not p['relay'].get('handoff', True):
            return None
        capable = [(s, self.action(s)) for s in input_satellites(p)]
        capable = [(s, a) for s, a in capable if a]
        if len(capable) != 1:
            return None
        audio, service = capable[0]
        ears = [s for s in input_satellites(p) if s != audio]
        return (audio, service, ears) if ears else None

    def state(self, entity_id):
        return getattr(self.hass.states.get(entity_id), 'state', None)

    # ---- the trigger ------------------------------------------------------------------------
    def start(self):
        if self.watched:
            self.unsubscribe = async_track_state_change_event(self.hass, list(self.watched), self.changed)

    def stop(self):
        if self.unsubscribe:
            self.unsubscribe()
            self.unsubscribe = None

    @callback
    def changed(self, event):
        entity = event.data.get('entity_id')
        new, old = getattr(event.data.get('new_state'), 'state', None), getattr(event.data.get('old_state'), 'state', None)
        p = self.watched.get(entity)
        if p is None:
            return
        record = self.records.get(p['id'])
        if record and entity == record['audio']:
            # The audio satellite's own run: seen starting, then seen over.
            if new not in (IDLE, *DOWN):
                record['started'] = True
            elif record['started']:
                record['ended'] = True
            return
        if new != 'listening' or old == 'listening':
            return
        roles = self.roles(p)
        if roles is None or entity not in roles[2]:
            return
        audio, service, _ears = roles
        if self.state(audio) != IDLE:
            return  # busy with a run of its own (its own wake word got there first), or away
        record = {'at': self.clock(), 'audio': audio, 'ear': entity, 'started': False, 'ended': False, 'delivered': False, 'fell_back': False}
        self.records[p['id']] = record
        self.hass.async_create_task(self.trigger(p, service, record), 'Echo Experience wake hand-off')

    async def trigger(self, p, service, record):
        relay = p['relay']
        data = {'wake_word': relay.get('handoff_wake_word', 'Alexa Handoff'), 'late_ms': relay.get('handoff_late_ms', 150)}
        try:
            await self.hass.services.async_call('esphome', service, data, blocking=False)
        except Exception as err:  # noqa: BLE001 - the ear's own request is the fallback
            _LOGGER.warning('Echo Experience: could not hand the wake word to %s (%s); %s answers by itself', record['audio'], err, record['ear'])
            if self.records.get(p['id']) is record:
                self.records.pop(p['id'])

    # ---- which of the two requests is acted on ----------------------------------------------
    def record_for(self, p):
        record = self.records.get(p['id'])
        if record and self.clock() - record['at'] > RECORD_TTL:
            self.records.pop(p['id'], None)
            return None
        return record

    async def take(self, p, user_input, heard):
        """Whether the relay should act on this request. heard: it has words in it beyond the wake word."""
        record = self.record_for(p)
        if record is None:
            return True
        satellite = getattr(user_input, 'satellite_id', None)
        device_id = getattr(user_input, 'device_id', None)
        def is_from(entity):
            return satellite == entity or (device_id is not None and self.runtime.device_of(entity) == device_id)
        if is_from(record['audio']):
            if record['fell_back']:
                _LOGGER.info('Echo Experience: %s answered after %s had already been used; dropped', record['audio'], record['ear'])
                return False
            if heard:
                record['delivered'] = True
            return True
        if not is_from(record['ear']):
            return True
        if record['delivered']:
            return False
        # The ear's request is here first. Give the audio satellite's a moment, as long as its run is alive.
        deadline = self.clock() + WAIT
        while self.clock() < deadline and not record['delivered']:
            if record['ended'] or (not record['started'] and self.clock() - record['at'] > START_GRACE):
                break
            await self.sleep(POLL)
        if record['delivered']:
            return False
        record['fell_back'] = True
        why = 'did not start a run' if not record['started'] else 'heard nothing' if record['ended'] else f'took over {WAIT:g} s'
        _LOGGER.warning('Echo Experience: %s %s; using the request as %s heard it', record['audio'], why, record['ear'])
        return True
