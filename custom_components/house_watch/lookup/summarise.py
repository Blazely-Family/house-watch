"""Lookup helpers: boil recorded history down to something a model can quote.

No Home Assistant imports. Points are (timestamp, state) pairs, oldest
first; `local` turns a timestamp into the household's local time as text.

* as_readings:        the points as numbers, or None when they aren't.
* summarise_readings: lowest, highest, latest, a row per period, and the
                      times the reading rose above the middle of its range
                      ("16 times, about 7 min each"), which is how a load
                      that runs in bursts shows up.
* summarise_states:   the changes of an on/off or open/closed thing, and how
                      often and how long it was in each state.
* around_rows:        for many entities at once, only what changed in a
                      window: each state change, and each real step in a
                      reading (not its drift).
"""

from __future__ import annotations

from collections.abc import Callable
from statistics import median
from typing import Any

Point = tuple[float, str]
Local = Callable[[float], str]

MAX_PERIODS = 24
MAX_RUNS = 12
MAX_CHANGES = 40
STEADY_SHARE = 0.2  # a reading that moves less than this share of its size is steady
MAX_STEPS = 4


def _round(value: float) -> float:
    return round(value, 1) if abs(value) < 100 else float(round(value))


def as_readings(points: list[Point]) -> list[tuple[float, float]] | None:
    """The points as numbers, or None when fewer than half of them are numbers."""
    out = []
    for ts, state in points:
        try:
            out.append((ts, float(state)))
        except ValueError:
            continue
    return out if points and len(out) * 2 >= len(points) else None


def _moves(low: float, high: float) -> bool:
    return high - low >= max(STEADY_SHARE * max(abs(low), abs(high)), 1.0)


def _runs_above(readings: list[tuple[float, float]], level: float, stop: float) -> list[tuple[float, float, float]]:
    """(start, seconds, peak) for each stretch at or above level."""
    runs, start, peak = [], None, 0.0
    for ts, value in readings:
        if value >= level:
            if start is None:
                start, peak = ts, value
            peak = max(peak, value)
        elif start is not None:
            runs.append((start, ts - start, peak))
            start = None
    if start is not None:
        runs.append((start, stop - start, peak))
    return runs


def summarise_readings(readings: list[tuple[float, float]], start: float, stop: float, local: Local) -> dict[str, Any]:
    """Lowest, highest, latest, a row per period, and the times it rose above the middle of its range."""
    values = [v for _, v in readings]
    low, high = min(values), max(values)
    out: dict[str, Any] = {
        "readings": len(readings),
        "lowest": _round(low),
        "highest": _round(high),
        "latest": _round(values[-1]),
    }
    span = max(stop - start, 1.0)
    period = max(3600.0, span / MAX_PERIODS)
    rows: dict[int, list[float]] = {}
    for ts, value in readings:
        rows.setdefault(int((max(ts, start) - start) // period), []).append(value)
    out["by_period"] = [
        {"from": local(start + i * period), "low": _round(min(vals)), "high": _round(max(vals))}
        for i, vals in sorted(rows.items())
    ]
    if not _moves(low, high):
        out["steady"] = True
        return out
    level = low + (high - low) / 2
    runs = _runs_above(readings, level, stop)
    out["times_above"] = {
        "level": _round(level),
        "count": len(runs),
        "typical_minutes": round(median(r[1] for r in runs) / 60, 1) if runs else None,
        "latest": [
            {"from": local(r[0]), "minutes": round(r[1] / 60, 1), "peak": _round(r[2])} for r in runs[-MAX_RUNS:]
        ],
    }
    return out


def summarise_states(points: list[Point], stop: float, local: Local) -> dict[str, Any]:
    """The changes, and how often and how long it was in each state."""
    changes: list[Point] = []
    for ts, state in points:
        if not changes or changes[-1][1] != state:
            changes.append((ts, state))
    times: dict[str, int] = {}
    minutes: dict[str, float] = {}
    for i, (ts, state) in enumerate(changes):
        until = changes[i + 1][0] if i + 1 < len(changes) else stop
        minutes[state] = minutes.get(state, 0.0) + (until - ts) / 60
        if i:  # the first point is the state it was already in
            times[state] = times.get(state, 0) + 1
    return {
        "changes": max(0, len(changes) - 1),
        "by_state": [
            {"state": s, "times_entered": times.get(s, 0), "minutes_in_total": round(m, 1)} for s, m in minutes.items()
        ],
        "latest": [{"when": local(ts), "state": state} for ts, state in changes[1:][-MAX_CHANGES:]],
    }


def _steps(name: str, unit: str, readings: list[tuple[float, float]], start: float) -> list[tuple[float, str]]:
    """The real steps in a reading: each change of at least half its range, biggest first, up to MAX_STEPS."""
    values = [v for _, v in readings]
    low, high = min(values), max(values)
    if not _moves(low, high):
        return []
    steps = []
    for (_, a), (ts, b) in zip(readings, readings[1:], strict=False):
        if ts > start and abs(b - a) >= (high - low) / 2:
            steps.append((abs(b - a), ts, f"{name}: {_round(a):g} -> {_round(b):g} {unit}".rstrip()))
    return [(ts, what) for _, ts, what in sorted(steps, reverse=True)[:MAX_STEPS]]


def around_rows(
    series: dict[str, list[Point]],
    names: dict[str, str],
    units: dict[str, str],
    start: float,
    events: set[str] = frozenset(),
) -> list[tuple[float, str]]:
    """(timestamp, what) for everything that changed after start, oldest first.

    The first point of each series is the state it was already in at the
    start. Entities in `events` are event entities: every later point is
    one event.
    """
    rows: list[tuple[float, str]] = []
    for entity_id, points in series.items():
        name = names.get(entity_id, entity_id)
        if entity_id in events:
            rows += [(ts, f"{name}: event") for ts, _ in points if ts > start]
            continue
        readings = as_readings(points)
        if readings is not None:
            if len(readings) > 1:
                rows += _steps(name, units.get(entity_id, ""), readings, start)
            continue
        for (_, a), (ts, b) in zip(points, points[1:], strict=False):
            if ts > start and a != b:
                rows.append((ts, f"{name}: {a} -> {b}"))
    return sorted(rows)
