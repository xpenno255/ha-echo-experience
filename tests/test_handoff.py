"""Wake word hand-off: an Echo Dot hears the wake word, a reSpeaker beside it supplies the audio, and exactly one
of the two requests they relay is acted on, with the Dot's as the fallback."""
import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch
import unittest

import test_experience  # noqa: F401 - bootstraps the package like the other suites
from custom_components.echo_experience import Experience, handoff as handoff_module, relay as relay_module
from custom_components.echo_experience.core import validate_profiles
from custom_components.echo_experience.handoff import WakeHandoff
from custom_components.echo_experience.relay import Relay

DOT = 'assist_satellite.dot'
RESPEAKER = 'assist_satellite.respeaker'
ACTION = 'respeaker_external_wake'


def config(inputs=(DOT, RESPEAKER), **relay):
    return {'devices': [{'id': 'kitchen', 'name': 'Kitchen', 'satellite': 'assist_satellite.kitchen', 'device_id': 'dev-kitchen',
                         'music_player': 'media_player.kitchen', 'weather': 'weather.home', 'dashboard': 'echo-home/kitchen',
                         'native': {'satellite': 'assist_satellite.ks', 'device_id': 'dev-ks', 'node': 'ks_echo'},
                         'input_satellites': list(inputs), 'relay': relay}]}


class HandoffTest(unittest.IsolatedAsyncioTestCase):
    def build(self, cfg=None, services=(ACTION, 'ks_echo_vs_show')):
        self.now = 100.0
        self.states = {'assist_satellite.ks': NS(state='idle'), DOT: NS(state='idle'), RESPEAKER: NS(state='idle')}
        self.calls = []

        async def call(domain, service, data, **kw):
            self.calls.append((domain, service, data))
        self.hass = NS(data={}, states=NS(get=lambda e: self.states.get(e)),
                       services=NS(async_call=AsyncMock(side_effect=call), has_service=lambda d, s: d == 'esphome' and s in services),
                       bus=NS(async_fire=Mock(), async_listen=Mock(return_value=lambda: None)),
                       async_create_task=lambda coro, name=None: asyncio.ensure_future(coro))
        self.runtime = Experience(self.hass, validate_profiles(cfg or config()))
        self.runtime.device_of = lambda e: {DOT: 'dev-dot', RESPEAKER: 'dev-respeaker'}.get(e)
        self.runtime.stop_route = None
        nodes = {'dev-respeaker': 'respeaker', 'dev-dot': 'dot', 'dev-ks': 'ks_echo'}
        patch.object(handoff_module.native, 'node_name', lambda hass, ident: (ident or {}).get('node') or nodes.get((ident or {}).get('device_id'))).start()
        patch.object(relay_module.native, 'satellite_up', lambda hass, ident: True).start()
        self.addCleanup(patch.stopall)
        self.handoff = WakeHandoff(self.hass, self.runtime, clock=lambda: self.now, sleep=self.sleep)
        self.runtime.wake_handoff = self.handoff
        self.relay = Relay(self.hass, self.runtime)
        self.kitchen = self.runtime.profiles[0]
        self.on_sleep = None

    async def sleep(self, seconds):
        self.now += seconds
        if self.on_sleep:
            self.on_sleep()
        await asyncio.sleep(0)

    def change(self, entity, new, old='idle'):
        self.states[entity] = NS(state=new)
        self.handoff.changed(NS(data={'entity_id': entity, 'new_state': NS(state=new), 'old_state': NS(state=old)}))

    async def wake(self):
        """The Dot hears the wake word."""
        self.change(DOT, 'listening')
        await asyncio.sleep(0)

    def respeaker_run(self):
        self.change(RESPEAKER, 'listening')
        self.change(RESPEAKER, 'processing', 'listening')

    def turn(self, text, device_id):
        return NS(text=text, device_id=device_id, satellite_id=None, language='en', conversation_id='c1', context=NS(user_id=None), extra_system_prompt=None)

    def shown(self):
        return [c[2]['prompt'] for c in self.calls if c[1] == 'ks_echo_vs_show']

    def triggers(self):
        return [c for c in self.calls if c[1] == ACTION]

    async def test_the_dot_waking_starts_a_run_on_the_respeaker(self):
        self.build()
        await self.wake()
        self.assertEqual(self.triggers(), [('esphome', ACTION, {'wake_word': 'Alexa Handoff', 'late_ms': 150})])
        self.change(DOT, 'processing', 'listening')
        self.assertEqual(len(self.triggers()), 1, 'only the step into listening is a wake word')

    async def test_the_respeakers_request_is_used_and_the_dots_is_dropped(self):
        self.build()
        await self.wake()
        self.respeaker_run()
        await self.relay.process(self.turn("What's the weather forecast?", 'dev-respeaker'))
        result = await self.relay.process(self.turn("Alexa, was the weather forecast?", 'dev-dot'))
        self.assertEqual(self.shown(), ["What's the weather forecast?"], 'the Echo is asked once, with what the reSpeaker heard')
        self.assertEqual(result.response.speech['plain']['speech'], '')

    async def test_a_handed_off_turn_it_up_moves_the_volume_once(self):
        """Both satellites relay "turn it up"; the relay's own volume step must not run for each of them."""
        for first in ('dev-respeaker', 'dev-dot'):
            with self.subTest(first=first):
                self.build()
                self.runtime.step_volume = AsyncMock(return_value={'status': 'completed', 'direction': 'up', 'playing': True})
                await self.wake()
                self.respeaker_run()
                if first == 'dev-dot':
                    # The Dot's request is in first and waits; the reSpeaker's arrives while it does.
                    pending = []

                    def arrive():
                        if self.now >= 101.0 and not pending:
                            pending.append(asyncio.ensure_future(self.relay.process(self.turn('Turn the volume up.', 'dev-respeaker'))))
                    self.on_sleep = arrive
                    await self.relay.process(self.turn('Alexa, turn the volume up.', 'dev-dot'))
                    await asyncio.gather(*pending)
                    self.assertEqual(len(pending), 1)
                    self.assertLess(self.now, 102.5, 'the Dot waited only until the reSpeaker delivered')
                else:
                    await self.relay.process(self.turn('Turn the volume up.', 'dev-respeaker'))
                    await self.relay.process(self.turn('Alexa, turn the volume up.', 'dev-dot'))
                self.runtime.step_volume.assert_awaited_once()
                self.assertEqual(self.shown(), [], 'nothing goes to the model')

    async def test_turn_it_up_falls_back_to_the_dot_when_the_respeaker_never_starts(self):
        self.build()
        self.runtime.step_volume = AsyncMock(return_value={'status': 'completed', 'direction': 'down', 'playing': True})
        await self.wake()
        with self.assertLogs(handoff_module._LOGGER, 'WARNING'):
            await self.relay.process(self.turn('Alexa, turn the music down.', 'dev-dot'))
        self.runtime.step_volume.assert_awaited_once_with(self.kitchen, -1, context=unittest.mock.ANY)

    async def test_the_dots_request_waits_for_a_respeaker_run_that_is_still_going(self):
        self.build()
        await self.wake()
        self.respeaker_run()
        pending = []

        def arrive():
            if self.now >= 101.0 and not pending:
                pending.append(asyncio.ensure_future(self.relay.process(self.turn("What's the weather forecast?", 'dev-respeaker'))))
        self.on_sleep = arrive
        await self.relay.process(self.turn('Alexa, was the weather forecast?', 'dev-dot'))
        await asyncio.gather(*pending)
        self.assertEqual(self.shown(), ["What's the weather forecast?"])
        self.assertLess(self.now, 102.5, 'it waited only until the reSpeaker delivered')

    async def test_fallback_when_the_respeaker_never_starts(self):
        # Verification refused its wake word, or the board is frozen: the satellite never leaves idle.
        self.build()
        await self.wake()
        self.now += 2.5  # the Dot's own speech-to-text takes this long
        with self.assertLogs(handoff_module._LOGGER, 'WARNING') as logs:
            await self.relay.process(self.turn('Alexa, set a five minute timer.', 'dev-dot'))
        self.assertEqual(self.shown(), ['Set a five minute timer.'], "the Dot's request goes through as before, without waiting")
        self.assertIn('did not start a run', logs.output[0])
        self.assertEqual(self.now, 102.5)

    async def test_fallback_when_the_respeaker_heard_nothing(self):
        self.build()
        await self.wake()
        self.respeaker_run()
        await self.relay.process(self.turn('', 'dev-respeaker'))
        self.change(RESPEAKER, 'idle', 'processing')
        with self.assertLogs(handoff_module._LOGGER, 'WARNING') as logs:
            await self.relay.process(self.turn('Alexa, stop the music.', 'dev-dot'))
        self.assertEqual(self.shown(), ['Stop the music.'])
        self.assertIn('heard nothing', logs.output[0])

    async def test_fallback_after_a_bounded_wait_and_a_late_respeaker_request_is_dropped(self):
        self.build()
        await self.wake()
        self.respeaker_run()
        with self.assertLogs(handoff_module._LOGGER, 'WARNING') as logs:
            await self.relay.process(self.turn('Alexa, play Absolute Radio.', 'dev-dot'))
        self.assertAlmostEqual(self.now, 100 + handoff_module.WAIT, delta=0.1)
        self.assertIn('took over', logs.output[0])
        await self.relay.process(self.turn('Play Absolute Radio.', 'dev-respeaker'))
        self.assertEqual(self.shown(), ['Play Absolute Radio.'], 'asked once')

    async def test_a_failed_trigger_leaves_the_dot_alone(self):
        self.build()
        self.hass.services.async_call.side_effect = None
        self.hass.services.async_call.side_effect = RuntimeError('offline')
        with self.assertLogs(handoff_module._LOGGER, 'WARNING'):
            await self.wake()
        self.assertEqual(self.handoff.records, {})

    async def test_no_handoff_without_the_action_when_busy_or_switched_off(self):
        self.build(services=('ks_echo_vs_show',))
        await self.wake()
        self.assertEqual(self.calls, [], 'a reSpeaker without the hand-off firmware is an ordinary input')
        self.build()
        self.states[RESPEAKER] = NS(state='listening')
        await self.wake()
        self.assertEqual(self.triggers(), [], 'it heard its own wake word first')
        self.build(config(handoff=False))
        await self.wake()
        self.assertEqual(self.triggers(), [])
        self.build(config(inputs=(RESPEAKER,)))
        self.change(RESPEAKER, 'listening')
        await asyncio.sleep(0)
        self.assertEqual(self.triggers(), [], 'nothing hands off to itself')

    async def test_a_request_long_after_a_handoff_is_its_own(self):
        self.build()
        await self.wake()
        self.now += handoff_module.RECORD_TTL + 1
        await self.relay.process(self.turn('Hey Jarvis what time is it', 'dev-respeaker'))
        await self.relay.process(self.turn('Alexa, what time is it?', 'dev-dot'))
        self.assertEqual(len(self.shown()), 2)

    async def test_the_respeakers_own_wake_word_is_untouched(self):
        self.build()
        self.change(RESPEAKER, 'listening')
        await asyncio.sleep(0)
        await self.relay.process(self.turn('What time is it?', 'dev-respeaker'))
        self.assertEqual((self.triggers(), self.shown()), ([], ['What time is it?']))


if __name__ == '__main__':
    unittest.main()
