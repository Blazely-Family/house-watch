"""Learn loop: learn the last few weeks of normal from the recorder.

Runs once, the first time House Watch starts (and whenever the baseline is
empty). Reads 28 days of history a day at a time, so Home Assistant stays
responsive, and feeds it to the same baseline live learning uses. Then
learns when each entity entered its current state (learn/seed_since.py).

In:  the house, memory.
Out: memory.baseline filled in; `state` says pending / running / done /
     failed (learning live) / no recorder.
"""

from __future__ import annotations

import asyncio
import bisect
import contextlib
import logging
import time
from collections.abc import Callable
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.util import dt as dt_util

from ..const import BASELINE_DAYS, NUMERIC_DEVICE_CLASSES, WATCHED_DOMAINS
from .history import entities_to_learn, fetch_day, history_point, recorder_available
from .seed_since import seed_since

if TYPE_CHECKING:
    from ..house import House
    from ..memory import Memory

_LOGGER = logging.getLogger(__name__)


class Bootstrap:
    """Learns the baseline from history once."""

    def __init__(self, house: House, memory: Memory, notify: Callable[[], None]) -> None:
        """Not started yet."""
        self.house = house
        self.memory = memory
        self.notify = notify
        self.state = "pending"

    async def run(self) -> None:
        """Learn the last few weeks from history, a day at a time."""
        if not recorder_available():
            self.state = "no recorder"
            return
        self.state = "running"
        self.notify()
        end = dt_util.utcnow()
        persons, wanted = entities_to_learn(self.house)
        try:
            for day in range(BASELINE_DAYS, 0, -1):
                start = end - timedelta(days=day)
                states = await fetch_day(self.house, start, start + timedelta(days=1), wanted)
                self.learn_day(states, persons)
                await asyncio.sleep(0)
        except Exception:  # noqa: BLE001 - live learning still works without history
            _LOGGER.exception("House Watch baseline bootstrap failed; learning live instead")
            self.state = "failed (learning live)"
        else:
            self.state = "done"
            await seed_since(self.house, self.memory)
        self.memory.baseline.built_at = time.time()
        self.memory.save_later()
        self.notify()

    def learn_day(self, states: dict[str, list[Any]], persons: list[str]) -> None:
        """Feed one day of history into the baseline."""
        baseline = self.memory.baseline
        presence: dict[str, tuple[list[float], list[str]]] = {}
        for p in persons:
            pts = [history_point(s) for s in states.get(p, [])]
            presence[p] = ([t for t, _ in pts], [v for _, v in pts])

        def home_at(ts: float) -> bool:
            known = []
            for times, vals in presence.values():
                i = bisect.bisect_right(times, ts) - 1
                if i >= 0 and vals[i] not in (STATE_UNKNOWN, STATE_UNAVAILABLE):
                    known.append(vals[i])
            return not known or "home" in known

        for entity_id, items in states.items():
            domain = entity_id.split(".", 1)[0]
            if domain not in WATCHED_DOMAINS or domain in ("event",):
                continue
            st = self.house.hass.states.get(entity_id)
            if st is None:
                continue
            info = self.house.info(entity_id, st)
            if info.excluded:
                continue
            prev: tuple[float, str] | None = None
            for raw in items:
                ts, state = history_point(raw)
                if state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                    prev = None
                    continue
                dt = dt_util.as_local(dt_util.utc_from_timestamp(ts))
                if domain == "sensor":
                    if info.device_class in NUMERIC_DEVICE_CLASSES:
                        with contextlib.suppress(ValueError):
                            baseline.add_value(entity_id, float(state), dt)
                    continue
                if prev is not None and prev[1] != state:
                    baseline.add_transition(entity_id, state, dt, home_at(ts))
                    baseline.add_duration(entity_id, prev[1], ts - prev[0])
                if prev is None or prev[1] != state:
                    prev = (ts, state)
        # Count every hour slot of the day as observed, so quiet hours count.
        day_start = None
        for items in states.values():
            if items:
                day_start = history_point(items[0])[0]
                break
        if day_start is not None:
            base = dt_util.as_local(dt_util.utc_from_timestamp(day_start))
            for h in range(24):
                dt = base + timedelta(hours=h)
                baseline.note_slot(dt, home_at(dt.timestamp()))
