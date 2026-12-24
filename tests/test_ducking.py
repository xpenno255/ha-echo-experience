"""Behavioural checks for volume ownership, failure recovery and isolation."""
import asyncio
import copy
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
import unittest

# Bootstrap the installed HA imports in the same way as the existing tests.
import test_experience
from custom_components.echo_experience.ducking import DuckingManager
from custom_components.echo_experience.core import validate_profiles


class DuckingTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = 0
        self.states = {}
        self.calls = []
        self.fail = set()
        self.lag = set()
        self.persisted = None
        self.set('assist_satellite.kitchen', 'idle')
        self.set('assist_satellite.second', 'idle')
        self.set('media_player.left', 'playing', .74)
        self.set('media_player.right', 'playing', .09)
        self.set('media_player.other_room', 'playing', .5)
        self.store = NS(async_load=AsyncMock(return_value=None), async_save=AsyncMock(side_effect=self.save))
        self.hass = NS(states=NS(get=self.states.get), services=NS(async_call=AsyncMock(side_effect=self.call)))
        self.cfg = {'enabled': True, 'players': ['media_player.left', 'media_player.right'],
                    'additional_satellites': ['assist_satellite.second'], 'volume_factor': .1,
                    'restore_delay': 1, 'max_duration': 120}
        self.manager = DuckingManager(self.hass, [{'satellite': 'assist_satellite.kitchen', 'ducking': self.cfg}], store=self.store, clock=lambda: self.now)

    async def test_music_stays_down_while_the_echo_answers_a_relayed_request(self):
        """The input satellite goes idle as soon as it has heard the request; the Echo's own turn state carries on."""
        self.set('assist_satellite.dot', 'idle');self.set('sensor.ks_voice_satellite', 'idle')
        profile = {'satellite': 'assist_satellite.kitchen', 'input_satellites': ['assist_satellite.dot'], 'ducking': self.cfg}
        manager = DuckingManager(self.hass, [profile], store=self.store, clock=lambda: self.now, voice_sensor=lambda p: 'sensor.ks_voice_satellite')
        self.set('assist_satellite.dot', 'listening');await manager.async_reconcile()
        self.assertEqual(self.calls, [('media_player.left', .07), ('media_player.right', .01)])
        self.set('media_player.left', 'playing', .07);self.set('media_player.right', 'playing', .01)
        # Heard: the input satellite is done, the Echo starts working out the answer and then speaks it.
        self.set('assist_satellite.dot', 'idle');self.set('sensor.ks_voice_satellite', 'processing');self.now = 0.1;await manager.async_reconcile()
        self.set('sensor.ks_voice_satellite', 'responding');self.now = 6;await manager.async_reconcile()
        self.assertEqual(len(self.calls), 2, 'still ducked five seconds after the input satellite went idle')
        self.set('sensor.ks_voice_satellite', 'idle');self.now = 6.5;await manager.async_reconcile()
        self.assertEqual(len(self.calls), 2, 'not in the same instant: a state can flicker')
        self.now = 6.75;await manager.async_reconcile()
        self.assertEqual(self.calls[2:], [('media_player.left', .74), ('media_player.right', .09)], 'back a moment after the answer ends')

    def relayed(self, later=None):
        self.set('assist_satellite.dot', 'idle');self.set('sensor.ks_voice_satellite', 'idle')
        profile = {'satellite': 'assist_satellite.kitchen', 'input_satellites': ['assist_satellite.dot'], 'ducking': self.cfg}
        manager = DuckingManager(self.hass, [profile], store=self.store, clock=lambda: self.now, voice_sensor=lambda p: 'sensor.ks_voice_satellite')
        manager.later = later
        return manager

    async def test_an_input_that_has_only_listened_holds_the_music_down_for_the_echo_to_take_over(self):
        """Idle after listening or processing is a request on its way to the Echo, not the end of the turn."""
        manager = self.relayed()
        self.set('assist_satellite.dot', 'listening');await manager.async_reconcile()
        self.set('assist_satellite.dot', 'processing');self.now = 2;await manager.async_reconcile()
        self.set('assist_satellite.dot', 'idle');self.now = 2.1;await manager.async_reconcile()
        self.now = 2.6;await manager.async_reconcile()
        self.assertEqual(len(self.calls), 2, 'half a second later the Echo may still be about to answer')
        self.now = 3.2;await manager.async_reconcile()
        self.assertEqual(len(self.calls), 4, 'nothing followed: back after the restore delay')

    async def test_music_that_starts_as_the_answer_ends_dips_only_for_a_moment(self):
        """2026-12-06 17:43: the speakers began playing 30 ms before the Echo stopped speaking and stayed down 1.4 s."""
        manager = self.relayed()
        self.set('media_player.left', 'idle', .74);self.set('media_player.right', 'idle', .09)
        self.set('sensor.ks_voice_satellite', 'responding');await manager.async_reconcile()
        self.set('media_player.left', 'playing', .74);self.now = 4.0;await manager.async_reconcile()
        self.assertEqual(self.calls, [('media_player.left', .07)])
        self.set('sensor.ks_voice_satellite', 'idle');self.now = 4.03;await manager.async_reconcile()
        self.now = 4.25;await manager.async_reconcile()
        self.assertEqual(self.calls[1:], [('media_player.left', .74)])

    async def test_a_request_done_without_a_word_brings_the_music_straight_back(self):
        """"Turn it up" is carried out by the relay: no Echo turn follows the input going idle."""
        manager = self.relayed()
        self.set('assist_satellite.dot', 'listening');await manager.async_reconcile()
        self.set('assist_satellite.dot', 'processing');self.now = 2;await manager.async_reconcile()
        manager.turn_over(['assist_satellite.dot'])
        self.set('assist_satellite.dot', 'idle');self.now = 2.05;await manager.async_reconcile()
        self.assertEqual(len(self.calls), 2)
        self.now = 2.3;await manager.async_reconcile()
        self.assertEqual(self.calls[2:], [('media_player.left', .74), ('media_player.right', .09)])
        # The next request is its own: handed to the Echo, it waits for the Echo again.
        self.set('media_player.left', 'playing', .74);self.set('media_player.right', 'playing', .09)
        self.set('assist_satellite.dot', 'listening');self.now = 4;await manager.async_reconcile()
        self.set('assist_satellite.dot', 'idle');self.now = 5;await manager.async_reconcile()
        self.now = 5.5;await manager.async_reconcile()
        self.assertEqual(len(self.calls), 6, 'still down half a second after the hand-over')

    async def test_the_restore_is_timed_and_does_not_wait_for_the_next_tick(self):
        asked, cancelled = [], []
        manager = self.relayed(later=lambda seconds: asked.append(seconds) or (lambda: cancelled.append(seconds)))
        self.set('sensor.ks_voice_satellite', 'responding');await manager.async_reconcile()
        self.assertEqual(asked, [], 'nothing to wait for while it speaks')
        self.set('sensor.ks_voice_satellite', 'idle');self.now = 3;await manager.async_reconcile()
        self.assertAlmostEqual(asked[-1], .21)
        self.now = 3.21;await manager.async_reconcile()
        self.assertEqual(self.calls[2:], [('media_player.left', .74), ('media_player.right', .09)])
        self.assertEqual(len(asked), 1);self.assertEqual(len(cancelled), 1, 'the spent timer is dropped')
        # A relay input that only listened waits the profile's restore delay.
        self.set('assist_satellite.dot', 'processing');self.now = 10;await manager.async_reconcile()
        self.set('assist_satellite.dot', 'idle');self.now = 10.5;await manager.async_reconcile()
        self.assertAlmostEqual(asked[-1], 1.01)
        await manager.async_close()
        self.assertEqual(len(cancelled), 2)

    async def test_without_a_voice_sensor_nothing_changes(self):
        manager = DuckingManager(self.hass, [{'satellite': 'assist_satellite.kitchen', 'ducking': self.cfg}], store=self.store, voice_sensor=lambda p: None)
        self.assertEqual(set(manager.sources), {'assist_satellite.kitchen', 'assist_satellite.second'})

    def set(self, entity, state, volume=None):
        self.states[entity] = NS(state=state, attributes={} if volume is None else {'volume_level': volume})

    async def save(self, data):
        self.persisted = copy.deepcopy(data)

    async def call(self, domain, service, data, **kwargs):
        player = data['entity_id']
        self.calls.append((player, data['volume_level']))
        # Journal must already exist when any volume command leaves the integration.
        if data['volume_level'] < self.states[player].attributes.get('volume_level', 0):
            self.assertIn(player, self.persisted['volumes'])
        if player in self.fail:
            raise RuntimeError('Speaker temporarily disconnected')
        if player in self.lag:
            return  # The speaker takes the level but its state does not show it yet.
        self.states[player].attributes['volume_level'] = data['volume_level']

    async def active(self, entity='assist_satellite.kitchen', state='listening'):
        self.set(entity, state)
        await self.manager.async_reconcile()

    async def idle(self, entity='assist_satellite.kitchen'):
        self.set(entity, 'idle')
        await self.manager.async_reconcile()  # the state change itself
        self.now += 2
        await self.manager.async_reconcile()

    async def test_ducks_once_across_voice_phases_and_restores_individual_levels(self):
        await self.active()
        self.assertEqual(self.calls, [('media_player.left', .07), ('media_player.right', .01)])
        for phase in ['processing', 'responding', 'listening', 'thinking', 'speaking']:
            await self.active(state=phase)
        self.assertEqual(len(self.calls), 2)
        await self.idle()
        self.assertEqual(self.calls[-2:], [('media_player.left', .74), ('media_player.right', .09)])
        self.assertEqual(self.manager.leases, {})
        self.assertEqual(self.states['media_player.other_room'].attributes['volume_level'], .5)

    async def test_move_restores_the_previous_room_before_ducking_the_new_one(self):
        await self.active()
        self.calls.clear()
        self.hass.async_create_task = lambda coro, name: asyncio.create_task(coro, name=name)
        new_room = {**self.cfg, 'players': ['media_player.other_room']}
        with patch('custom_components.echo_experience.ducking.async_track_state_change_event') as watch:
            self.manager.update_profiles([{'satellite': 'assist_satellite.kitchen', 'ducking': new_room}])
            await self.manager.task
            self.assertIn('media_player.other_room', watch.call_args.args[1])
            self.assertEqual(self.calls, [('media_player.left', .74), ('media_player.right', .09),
                                          ('media_player.other_room', .05)])
            await self.manager.async_close()
            self.assertEqual(self.calls[-1], ('media_player.other_room', .5))
            watch.return_value.assert_called_once()

    async def test_shared_speakers_wait_until_both_satellites_finish(self):
        await self.active()
        await self.active('assist_satellite.second')
        await self.idle()
        self.assertEqual(len(self.calls), 2)
        await self.idle('assist_satellite.second')
        self.assertEqual(len(self.calls), 4)

    async def test_user_volume_change_is_preserved(self):
        await self.active()
        self.states['media_player.left'].attributes['volume_level'] = .3
        await self.idle()
        self.assertEqual(self.states['media_player.left'].attributes['volume_level'], .3)
        self.assertNotIn(('media_player.left', .74), self.calls)

    async def test_a_step_while_ducked_moves_the_level_the_speaker_returns_to(self):
        await self.active()
        self.assertEqual(await self.manager.step('media_player.left', .05), .79)
        self.assertEqual(await self.manager.step('media_player.right', -.05), .04)
        self.assertEqual(self.persisted['volumes']['media_player.left']['original'], .79, 'journalled, so a restart restores the new level')
        self.assertEqual(len(self.calls), 2, 'no volume change until the voice turn ends')
        await self.idle()
        self.assertEqual(self.calls[2:], [('media_player.left', .79), ('media_player.right', .04)])
        self.assertEqual(self.manager.leases, {})

    async def test_a_step_stays_on_the_scale_and_ignores_a_speaker_that_is_not_ducked(self):
        self.set('media_player.left', 'playing', .98)
        await self.active()
        self.assertEqual(await self.manager.step('media_player.left', .05), 1.0)
        self.assertEqual(await self.manager.step('media_player.right', -.2), 0.0)
        self.assertIsNone(await self.manager.step('media_player.other_room', .05))
        await self.idle()
        self.assertEqual(self.calls[2:], [('media_player.left', 1.0), ('media_player.right', 0.0)])

    async def test_a_step_down_onto_the_ducked_level_releases_the_speaker(self):
        self.set('media_player.right', 'playing', .06)
        await self.active()
        self.assertEqual(self.states['media_player.right'].attributes['volume_level'], .01)
        self.assertEqual(await self.manager.step('media_player.right', -.05), .01)
        await self.idle()
        self.assertNotIn('media_player.right', self.manager.leases)
        self.assertEqual(self.states['media_player.right'].attributes['volume_level'], .01)

    async def test_a_step_during_a_restore_still_takes_effect(self):
        await self.active()
        self.manager.leases['media_player.left']['restoring'] = True
        self.assertEqual(await self.manager.step('media_player.left', .05), .79)
        self.assertEqual(self.calls[-1], ('media_player.left', .79))
        await self.idle()
        self.assertEqual(self.states['media_player.left'].attributes['volume_level'], .79)

    async def test_a_speaker_that_reports_its_duck_late_is_still_restored(self):
        """2026-12-06: music began 1.8 s before the answer ended. Two speakers showed the duck at once and came
        back; the Play:5 pair showed it 3.9 s later, after the restore had read its old level as "someone else
        changed the volume", and stayed at 4 percent."""
        self.lag.add('media_player.left')
        await self.active()
        self.assertEqual(self.states['media_player.left'].attributes['volume_level'], .74, 'ducked, not yet reported')
        await self.idle()
        self.assertEqual(self.calls[2:], [('media_player.left', .74), ('media_player.right', .09)])
        self.assertIn('media_player.left', self.manager.leases, 'kept until the late report can no longer come')
        # The late report of the duck arrives; the level sent after it is what the speaker is really at.
        self.lag.clear()
        self.states['media_player.left'].attributes['volume_level'] = .07
        self.now += 1
        await self.manager.async_reconcile()
        self.assertEqual(self.states['media_player.left'].attributes['volume_level'], .74)
        self.now += 7
        await self.manager.async_reconcile()
        self.assertEqual(self.manager.leases, {})
        self.assertEqual(self.states['media_player.left'].attributes['volume_level'], .74)

    async def test_a_level_set_while_an_unreported_duck_settles_survives_the_late_report(self):
        """The reviewer's first fault: a new level said during the turn changed the lease's original, so a speaker
        still showing its old level read as changed by someone else and was let go, then reported the duck late."""
        self.lag.add('media_player.left')
        await self.active()
        self.assertEqual(await self.manager.set('media_player.left', .3), .3)
        self.assertEqual(self.persisted['volumes']['media_player.left']['before'], .74, 'the level from before is kept apart')
        await self.idle()
        self.assertIn(('media_player.left', .3), self.calls)
        self.assertIn('media_player.left', self.manager.leases, 'kept until the late report can no longer come')
        self.lag.clear()
        self.states['media_player.left'].attributes['volume_level'] = .07
        self.now += 1
        await self.manager.async_reconcile()
        self.assertEqual(self.states['media_player.left'].attributes['volume_level'], .3)
        self.now += 7
        await self.manager.async_reconcile()
        self.assertEqual(self.manager.leases, {})
        self.assertEqual(self.states['media_player.left'].attributes['volume_level'], .3)

    async def test_a_level_equal_to_a_failed_duck_is_still_sent(self):
        """The reviewer's case: the duck to a tenth failed, so the speaker is still at its level; a level said that
        equals the ducked one must still reach it rather than be taken as already there."""
        self.set('media_player.left', 'playing', .5)
        self.fail.add('media_player.left')
        await self.active()
        self.assertEqual(self.states['media_player.left'].attributes['volume_level'], .5, 'the duck failed')
        self.fail.clear()
        self.assertEqual(await self.manager.set('media_player.left', .05), .05)
        await self.idle()
        self.assertEqual(self.states['media_player.left'].attributes['volume_level'], .05)
        self.now += 8
        await self.manager.async_reconcile()
        self.assertNotIn('media_player.left', self.manager.leases)

    async def test_an_unreported_duck_is_restored_once_and_then_let_go(self):
        self.lag.add('media_player.left')
        await self.active()
        await self.idle()
        for _ in range(4):
            self.now += 1
            await self.manager.async_reconcile()
        self.assertEqual(self.calls.count(('media_player.left', .74)), 1, 'not resent every second')
        self.assertIn('media_player.left', self.manager.leases)
        self.now += 4
        await self.manager.async_reconcile()
        self.assertEqual(self.manager.leases, {})

    async def test_a_volume_set_by_hand_while_an_unreported_duck_settles_is_kept(self):
        self.lag.add('media_player.left')
        await self.active()
        await self.idle()
        self.states['media_player.left'].attributes['volume_level'] = .5
        self.now += 1
        await self.manager.async_reconcile()
        self.assertNotIn('media_player.left', self.manager.leases)
        self.assertEqual(self.states['media_player.left'].attributes['volume_level'], .5)
        self.assertEqual(self.calls.count(('media_player.left', .74)), 1)

    async def test_music_started_during_request_is_ducked(self):
        self.set('media_player.left', 'idle', .74)
        await self.active()
        self.assertNotIn('media_player.left', self.manager.leases)
        self.set('media_player.left', 'playing', .74)
        await self.manager.async_reconcile()
        self.assertEqual(self.states['media_player.left'].attributes['volume_level'], .07)

    async def test_idle_delay_avoids_restore_between_followups(self):
        await self.active()
        self.set('assist_satellite.kitchen', 'idle')
        self.now = .5
        await self.manager.async_reconcile()
        self.assertEqual(len(self.calls), 2)
        await self.active()
        await self.idle()
        self.assertEqual(len(self.calls), 4)

    async def test_disconnected_satellite_releases_volumes(self):
        await self.active()
        self.set('assist_satellite.kitchen', 'unavailable')
        await self.manager.async_reconcile()
        self.assertFalse(self.manager.leases)

    async def test_stuck_satellite_timeout_and_next_session(self):
        await self.active()
        self.now = 121
        await self.manager.async_reconcile()
        self.assertFalse(self.manager.leases)
        self.now = 130
        await self.manager.async_reconcile()
        self.assertEqual(len(self.calls), 4)
        await self.idle()
        await self.active()
        self.assertEqual(len(self.calls), 6)

    async def test_timeout_does_not_duck_again_on_immediate_idle(self):
        await self.active()
        self.now = 121
        await self.manager.async_reconcile()
        self.set('assist_satellite.kitchen', 'idle')
        self.now += .1
        await self.manager.async_reconcile()
        self.assertFalse(self.manager.leases)
        self.assertEqual(len(self.calls), 4)

    async def test_delayed_restore_ack_keeps_recovery_record(self):
        await self.active()
        self.hass.services.async_call = AsyncMock()  # Accepted, state not yet updated.
        await self.idle()
        self.assertTrue(self.manager.leases['media_player.left']['restoring'])
        self.set('media_player.left', 'playing', .74)
        self.set('media_player.right', 'playing', .09)
        await self.manager.async_reconcile()
        self.assertFalse(self.manager.leases)

    async def test_offline_speaker_retries_restore_when_it_returns(self):
        await self.active()
        self.set('media_player.left', 'unavailable')
        await self.idle()
        self.assertIn('media_player.left', self.manager.leases)
        self.set('media_player.left', 'idle', .07)
        await self.manager.async_reconcile()
        self.assertEqual(self.states['media_player.left'].attributes['volume_level'], .74)
        self.assertFalse(self.manager.leases)

    async def test_speakers_go_down_together_and_the_journal_comes_first(self):
        """A speaker slow to answer, or failing, holds up none of the others (2026-12-24)."""
        both, asked = asyncio.Event(), []
        async def slow(domain, service, data, **kwargs):
            self.assertEqual(set(self.persisted['volumes']), {'media_player.left', 'media_player.right'})
            asked.append(data['entity_id'])
            if len(asked) == 2:
                both.set()
            await both.wait()  # neither is answered until both were asked
            if data['entity_id'] == 'media_player.left':
                raise RuntimeError('offline')
        self.hass.services.async_call = AsyncMock(side_effect=slow)
        self.set('assist_satellite.kitchen', 'listening')
        async with asyncio.timeout(1):
            await self.manager.async_reconcile()
        self.assertEqual(asked, ['media_player.left', 'media_player.right'])
        self.assertEqual(self.store.async_save.await_count, 1)

    async def test_failed_duck_does_not_leave_other_speakers_down(self):
        self.fail.add('media_player.left')
        await self.active()
        self.fail.clear()
        await self.idle()
        self.assertEqual(self.states['media_player.left'].attributes['volume_level'], .74)
        self.assertEqual(self.states['media_player.right'].attributes['volume_level'], .09)

    async def test_unload_restores_and_preserves_recovery_for_offline_player(self):
        await self.active()
        self.set('media_player.right', 'unavailable')
        await self.manager.async_close()
        self.assertEqual(self.states['media_player.left'].attributes['volume_level'], .74)
        self.assertIn('media_player.right', self.persisted['volumes'])

    async def test_recovery_journal_restores_interrupted_session(self):
        self.manager.leases = {'media_player.left': {'original': .74, 'ducked': .07}}
        self.set('media_player.left', 'playing', .07)
        await self.manager.async_reconcile()
        self.assertEqual(self.states['media_player.left'].attributes['volume_level'], .74)
        self.assertFalse(self.manager.leases)

    async def test_muted_zero_volume_not_raised_and_paused_not_ducked(self):
        self.set('media_player.left', 'playing', 0)
        self.set('media_player.right', 'paused', .09)
        await self.active()
        self.assertFalse(self.calls)

    async def test_unconfigured_satellite_cannot_duck(self):
        self.set('assist_satellite.other_room', 'listening')
        await self.manager.async_reconcile()
        self.assertFalse(self.calls)

    def test_bad_profile_rejected(self):
        for key, value in [('volume_factor', float('nan')), ('volume_factor', 2), ('players', ['light.kitchen']), ('max_duration', 0), ('additional_satellites', ['media_player.left'])]:
            profiles = test_experience.profiles()
            profiles[0]['ducking'] = {**self.cfg, key: value}
            with self.assertRaises(ValueError):
                validate_profiles({'devices': profiles})


if __name__ == '__main__':
    unittest.main()
