"""Bounded room turn timings. Only the pending lookup uses conversation IDs."""

import asyncio
import time
from collections import deque
from contextlib import contextmanager
from copy import deepcopy

from homeassistant.components.conversation.chat_log import async_subscribe_chat_logs
from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_change_event

from .native import current_chat_log


def elapsed(start):
    return round((time.monotonic() - start) * 1000, 2)


class MusicTiming:
    """One invocation, with fixed stage labels and no tool inputs or outputs."""

    def __init__(self, start=None, observer=None):
        self.fields = {}
        self.start = start
        self.observer = observer

    def mark(self, name):
        if self.start is not None:
            self.fields.setdefault(name + "_ms", elapsed(self.start))

    def watch_playback(self, runtime, profile, player):
        self.mark("request")
        if self.observer:
            try:
                self.observer.watch_playback(self, runtime, profile, player)
            except Exception:  # Optional instrumentation must never prevent a play.
                self.fields["observation"] = "unavailable"

    @contextmanager
    def stage(self, name):
        start = time.monotonic()
        try:
            yield
        finally:
            key = name + "_ms"
            self.fields[key] = round(self.fields.get(key, 0) + elapsed(start), 2)
            count = name + "_calls"
            self.fields[count] = self.fields.get(count, 0) + 1


@contextmanager
def music_timing(pilot):
    log = current_chat_log() if pilot and pilot.telemetry.pending else None
    key = getattr(log, "conversation_id", None)
    pending = pilot.telemetry.pending.get(key) if key else None
    timing = MusicTiming(pending[1], pilot.telemetry) if pending else MusicTiming()
    try:
        with timing.stage("total"):
            yield timing
    except BaseException:
        timing.fields["interrupted"] = True
        raise
    finally:
        # Another turn may have reused this conversation while awaiting playback.
        if pending and pilot.telemetry.pending.get(key) is pending:
            calls = pending[0].setdefault("music", [])
            if len(calls) < 8:
                # The speaker can report playback after the tool result.
                calls.append(timing.fields)


class KitchenTelemetry:
    def __init__(self):
        self.rows = deque(maxlen=256)
        self.pending = {}
        self.unsubscribe = None
        self.sequence = 0
        self.playback = None

    def watch_playback(self, timing, runtime, profile, player):
        """Measure observed transitions, never infer a start from stale 'playing'."""
        self.end_playback("superseded")
        hass = runtime.hass
        native = profile.get("native_players") or []
        speaker = native[0] if native and player == profile["music_player"] else player
        baseline = hass.states.get(speaker)
        if not baseline:
            timing.fields["observation"] = "unavailable"
            return
        before = baseline.attributes.get("media_content_id")
        playing = baseline.state == "playing"
        timing.fields["source"] = "native" if speaker != player else "selected"
        leases = getattr(runtime.ducking, "leases", {})
        lease = leases.get(speaker)
        original = lease["original"] if lease else None
        lowered = lease is not None and lease["ducked"] != original

        @callback
        def changed(event):
            nonlocal lowered, original
            state = event.data.get("new_state")
            if not state or self.playback is None or self.playback[0] is not timing:
                return
            current = state.attributes.get("media_content_id")
            if state.state == "playing" and (not playing or (current and current != before)):
                timing.mark("playing")
            # A previously idle speaker may be ducked only after it starts.
            active = leases.get(speaker)
            if active and active["ducked"] != active["original"]:
                original = active["original"]
                if state.attributes.get("volume_level") == active["ducked"]:
                    lowered = True
            previous = event.data.get("old_state")
            if (lowered and previous and previous.attributes.get("volume_level") != original
                    and state.attributes.get("volume_level") == original):
                timing.mark("restored")
            if "playing_ms" in timing.fields and "restored_ms" in timing.fields:
                self.end_playback("observed")

        unsubscribe = async_track_state_change_event(hass, [speaker], changed)
        timeout = asyncio.get_running_loop().call_later(30, self.end_playback, "expired")
        self.playback = timing, unsubscribe, timeout
        timing.fields["observation"] = "pending"

    @callback
    def end_playback(self, reason):
        if self.playback:
            timing, unsubscribe, timeout = self.playback
            self.playback = None
            timeout.cancel()
            unsubscribe()
            if reason == "expired" and "playing_ms" in timing.fields:
                reason = "observed"
            timing.fields["observation"] = reason

    def record(self, hass, route, intent, start, reason, dispatch=None):
        self.sequence += 1
        ms = elapsed(start)
        row = {
            "seq": self.sequence,
            "timestamp": round(time.time() - ms / 1000, 3),
            "route": route,
            "intent": intent,
            "reason": reason,
            "ms": ms,
        }
        if dispatch is not None:
            row["dispatch_ms"] = elapsed(dispatch)
        self.rows.append(row)
        if route == "fallback":
            row["reply"] = "unobserved"
            try:
                log = current_chat_log()
                if log is not None and log.conversation_id:
                    self.watch(hass, log.conversation_id, start, row)
            except Exception:  # noqa: BLE001 - optional observer must not break fallback
                row["reply"] = "unobserved"
        return row

    def watch(self, hass, key, start, row):
        if len(self.pending) >= self.rows.maxlen and key not in self.pending:
            self.finish(next(iter(self.pending)), "expired")
        if self.unsubscribe is None:
            self.unsubscribe = async_subscribe_chat_logs(hass, self.on_content)
        self.finish(key, "superseded")
        timeout = asyncio.get_running_loop().call_later(30, self.finish, key, "expired")
        self.pending[key] = (row, start, timeout, set())
        row["reply"] = "pending"

    @callback
    def on_content(self, key, event, data):
        if key not in self.pending or event != "content_added":
            return
        content = data.get("content") or {}
        role = content.get("role")
        row, start, _, seen = self.pending[key]
        if role == "user":
            self.finish(key, "superseded")
        elif role == "assistant":
            if calls := content.get("tool_calls"):
                row.setdefault("first_tool_ms", elapsed(start))
                row["tool_calls"] = row.get("tool_calls", 0) + len(calls)
                for call in calls:
                    name = (
                        call.get("tool_name")
                        if isinstance(call, dict)
                        else getattr(call, "tool_name", None)
                    )
                    if isinstance(name, str) and name:
                        if name in seen:
                            row["repeated_tool_calls"] = (
                                row.get("repeated_tool_calls", 0) + 1
                            )
                        seen.add(name)
            elif content.get("content"):
                row["reply_ms"] = elapsed(start)
                self.finish(key, "observed")
        elif role == "tool_result":
            row["last_tool_result_ms"] = elapsed(start)
            wrapped = content.get("result") or {}
            if not isinstance(wrapped, dict):
                return
            data = wrapped.get("data", content.get("tool_result")) or {}
            if wrapped.get("error") or (
                isinstance(data, dict)
                and (
                    data.get("error")
                    or data.get("failed")
                    or data.get("status") in ("failed", "unconfirmed")
                )
            ):
                row["failed_tool_calls"] = row.get("failed_tool_calls", 0) + 1

    @callback
    def finish(self, key, status):
        if pending := self.pending.pop(key, None):
            row, _, timeout, _ = pending
            timeout.cancel()
            row["reply"] = status
            if not self.pending:
                # HA iterates the live subscriber list during chat callbacks.
                asyncio.get_running_loop().call_soon(self.detach_if_idle)

    @callback
    def detach_if_idle(self):
        if not self.pending and self.unsubscribe:
            self.unsubscribe()
            self.unsubscribe = None

    @callback
    def close(self):
        self.end_playback("stopped")
        for key in list(self.pending):
            self.finish(key, "stopped")
        self.detach_if_idle()

    def recent(self, limit):
        return deepcopy(list(self.rows)[-limit:])
