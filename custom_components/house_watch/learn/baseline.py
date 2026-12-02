"""Learn stage data: the picture of normal. No Home Assistant imports.

Three things are learned, all from the event stream itself:

* how often each entity reaches each state, per hour of day, weekday or
  weekend, and whether anyone was home (transition counts);
* how long each entity usually stays in a non-resting state (durations);
* the usual value of numeric sensors per hour (running mean and variance).

Everything is counted, nothing is configured per entity, so the watcher
adapts as the house changes.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

RESTING_STATES = {
    "off",
    "closed",
    "idle",
    "standby",
    "unavailable",
    "unknown",
    "locked",
    "stopped",
    "normal",
    "home",
    "disarmed",
    "paused",
    "none",
    "",
}
MAX_DURATIONS = 50


def slot_key(dt: datetime, anyone_home: bool) -> str:
    """Hour-of-day, weekday/weekend and presence bucket."""
    day = "we" if dt.weekday() >= 5 else "wd"
    return f"{dt.hour:02d}|{day}|{'h' if anyone_home else 'a'}"


@dataclass
class _Welford:
    n: int = 0
    mean: float = 0.0
    m2: float = 0.0

    def add(self, x: float) -> None:
        self.n += 1
        d = x - self.mean
        self.mean += d / self.n
        self.m2 += d * (x - self.mean)

    @property
    def std(self) -> float:
        return math.sqrt(self.m2 / (self.n - 1)) if self.n > 1 else 0.0


@dataclass
class Baseline:
    """Counts and statistics learned from observations."""

    # entity -> state -> slot -> count
    counts: dict[str, dict[str, dict[str, int]]] = field(
        default_factory=lambda: defaultdict(lambda: defaultdict(lambda: defaultdict(int)))
    )
    # slot -> number of distinct days that slot has been observed
    slot_days: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    # entity -> state -> recent durations in seconds
    durations: dict[str, dict[str, list[float]]] = field(default_factory=lambda: defaultdict(lambda: defaultdict(list)))
    # entity -> hour -> stats
    numeric: dict[str, dict[str, _Welford]] = field(default_factory=lambda: defaultdict(lambda: defaultdict(_Welford)))
    first_seen: dict[str, float] = field(default_factory=dict)
    built_at: float | None = None

    # ---- learning -------------------------------------------------------

    def note_slot(self, dt: datetime, anyone_home: bool) -> None:
        """Record that a slot was observed on this day (the denominator)."""
        self.slot_days[slot_key(dt, anyone_home)].add(dt.date().isoformat())

    def add_transition(self, entity_id: str, state: str, dt: datetime, anyone_home: bool) -> None:
        """Count a transition into a state."""
        self.counts[entity_id][state][slot_key(dt, anyone_home)] += 1
        self.note_slot(dt, anyone_home)
        self.first_seen.setdefault(entity_id, dt.timestamp())

    def add_duration(self, entity_id: str, state: str, seconds: float) -> None:
        """Record how long an entity stayed in a non-resting state."""
        if state in RESTING_STATES or seconds <= 0:
            return
        bucket = self.durations[entity_id][state]
        bucket.append(seconds)
        if len(bucket) > MAX_DURATIONS:
            del bucket[0 : len(bucket) - MAX_DURATIONS]

    def add_value(self, entity_id: str, value: float, dt: datetime) -> None:
        """Learn a numeric value for its hour."""
        self.numeric[entity_id][f"{dt.hour:02d}"].add(value)

    # ---- judging --------------------------------------------------------

    def rarity(self, entity_id: str, state: str, dt: datetime, anyone_home: bool) -> float | None:
        """Probability this transition happens in this slot on a given day.

        Returns None when there is too little history to judge (under 3
        observed days for the slot), so new installs don't cry wolf.
        """
        key = slot_key(dt, anyone_home)
        days = len(self.slot_days.get(key, ()))
        if days < 3:
            return None
        seen = self.counts.get(entity_id, {}).get(state, {}).get(key, 0)
        # Laplace-smoothed share of days this happened in this slot.
        return min(1.0, (seen + 0.5) / (days + 1))

    def is_novel_entity(self, entity_id: str) -> bool:
        """True when this entity has never been seen before."""
        return entity_id not in self.first_seen

    def typical_duration(self, entity_id: str, state: str) -> float | None:
        """90th percentile duration for this state, or None if unknown."""
        values = sorted(self.durations.get(entity_id, {}).get(state, []))
        if len(values) < 5:
            return None
        return values[min(len(values) - 1, int(len(values) * 0.9))]

    def times_seen(self, entity_id: str, state: str) -> int:
        """How many times this entity has been seen entering this state, at any hour."""
        return sum(self.counts.get(entity_id, {}).get(state, {}).values())

    def value_mean(self, entity_id: str, dt: datetime) -> float | None:
        """This hour's usual value."""
        stats = self.numeric.get(entity_id, {}).get(f"{dt.hour:02d}")
        return stats.mean if stats is not None and stats.n else None

    def value_zscore(self, entity_id: str, value: float, dt: datetime) -> float | None:
        """How many standard deviations from this hour's normal."""
        stats = self.numeric.get(entity_id, {}).get(f"{dt.hour:02d}")
        if stats is None or stats.n < 20 or stats.std == 0:
            return None
        return (value - stats.mean) / stats.std

    # ---- persistence ----------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """Serialise for storage."""
        return {
            "counts": {e: {s: dict(sl) for s, sl in st.items()} for e, st in self.counts.items()},
            "slot_days": {k: sorted(v)[-60:] for k, v in self.slot_days.items()},
            "durations": {e: dict(st) for e, st in self.durations.items()},
            "numeric": {e: {h: [w.n, w.mean, w.m2] for h, w in hrs.items()} for e, hrs in self.numeric.items()},
            "first_seen": self.first_seen,
            "built_at": self.built_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> Baseline:
        """Restore from storage."""
        b = cls()
        if not data:
            return b
        for e, st in data.get("counts", {}).items():
            for s, sl in st.items():
                for k, n in sl.items():
                    b.counts[e][s][k] = n
        for k, days in data.get("slot_days", {}).items():
            b.slot_days[k] = set(days)
        for e, st in data.get("durations", {}).items():
            for s, vals in st.items():
                b.durations[e][s] = list(vals)
        for e, hrs in data.get("numeric", {}).items():
            for h, (n, mean, m2) in hrs.items():
                b.numeric[e][h] = _Welford(n, mean, m2)
        b.first_seen = dict(data.get("first_seen", {}))
        b.built_at = data.get("built_at")
        return b
