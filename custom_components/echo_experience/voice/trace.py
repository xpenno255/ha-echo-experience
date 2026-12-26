"""One line per request: where it was heard, which way it went, how long each part took. Never its words."""

from collections import deque
import json
import logging
import os
import time

_LOGGER = logging.getLogger(__name__)
FILE = "echo_experience_turns.jsonl"
LIMIT = 2_000_000


class Trace:
    def __init__(self, hass):
        self.hass = hass
        self.path = hass.config.path(FILE)
        self.recent = deque(maxlen=50)

    def row(self, turn, *, spoken_by, characters):
        return {
            "at": round(time.time(), 2),
            "turn": turn.number,
            "room": turn.profile.get("area_id"),
            "heard": turn.satellite,
            "route": turn.route,
            "tools": turn.tools,
            "claims": [[c.name, str(c.state)] for c in turn.claims],
            "cancelled": turn.cancelled,
            "spoken_by": spoken_by,
            "characters": characters,
            "ms": turn.marks,
        }

    def write(self, turn, *, spoken_by, characters):
        row = self.row(turn, spoken_by=spoken_by, characters=characters)
        self.recent.append(row)
        self.hass.async_add_executor_job(self._append, json.dumps(row, separators=(",", ":")) + "\n")

    def _append(self, line):
        try:
            if os.path.exists(self.path) and os.path.getsize(self.path) > LIMIT:
                os.replace(self.path, self.path + ".1")
            with open(self.path, "a", encoding="utf-8") as file:
                file.write(line)
        except OSError as err:
            _LOGGER.warning("Could not write the voice trace: %s", err)
