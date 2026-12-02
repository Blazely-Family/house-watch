"""Lookup node: what happened in the house over the last hours?

In:  the house, memory, and how many hours to look back (1 to 72).
Out: a dict for the model, worked out by code so it only has to be read
     out: what House Watch raised; each door, gate, window and lock that
     opened, how often and for how long; movement; camera and button
     events; safety sensors that went off; how the picked appliances ran;
     what else changed most; anything that dropped offline; and the longest
     still stretch.

It answers "what happened overnight?" or "in the last 24 hours?" at any
time. Every row is one thing with counts and times, never a raw stream, so
two days of a busy house still fits in a small model's head. People are
never read. Reads Home Assistant's recorder; changes nothing.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

from ..const import CONF_LOAD_SENSORS
from ..findings.lookup import delivered, raised_since
from ..learn.history import fetch_day, history_point, recorder_available
from ..power.units import reading
from . import digest
from .digest_power import load_runs
from .which_entity import watched_entities

if TYPE_CHECKING:
    from ..house import House
    from ..memory import Memory

MIN_HOURS = 1.0
MAX_HOURS = 72.0
MAX_RAISED = 20
MAX_ROWS = {
    digest.OPENING: 25,
    digest.LOCK: 10,
    digest.MOVEMENT: 20,
    digest.EVENT: 20,
    digest.SAFETY: 10,
    digest.OTHER: 12,
    "offline": 10,
}
# What "active" is called for each kind of thing, so the rows read naturally.
WORDS = {
    digest.OPENING: ("times_opened", "minutes_open", "open_now"),
    digest.LOCK: ("times_unlocked", "minutes_unlocked", "unlocked_now"),
    digest.MOVEMENT: ("times", "minutes_active", "active_now"),
    digest.SAFETY: ("times", "minutes_active", "active_now"),
}
SECTIONS = {
    digest.OPENING: "openings",
    digest.LOCK: "locks",
    digest.MOVEMENT: "movement",
    digest.EVENT: "events",
    digest.SAFETY: "safety",
    digest.OTHER: "other_changes",
}


def local_minute(ts: float) -> str:
    """A timestamp as local text to the minute: 'Tue 02 Dec 23:01'."""
    return dt_util.as_local(dt_util.utc_from_timestamp(ts)).strftime("%a %d %b %H:%M")


def _minutes(seconds: float) -> float:
    return round(seconds / 60, 1) if seconds < 6000 else float(round(seconds / 60))


def _timed(name: str, times: str, moments: list[float]) -> dict[str, Any]:
    row: dict[str, Any] = {"name": name, times: len(moments)}
    if moments:
        row["first"], row["last"] = local_minute(moments[0]), local_minute(moments[-1])
    return row


def _rows(
    series: dict[str, list[digest.Point]], kinds: dict[str, str], names: dict[str, str], start: float, stop: float
):
    """Sort every entity's history into its section. Returns (sections, offline rows, moments)."""
    found: dict[str, list[tuple[float, dict[str, Any]]]] = {kind: [] for kind in SECTIONS}
    gone: list[tuple[float, dict[str, Any]]] = []
    moments: list[float] = []
    for entity_id, points in series.items():
        kind, name = kinds.get(entity_id), names.get(entity_id, entity_id)
        if kind is None or not points:
            continue
        seconds, still_gone = digest.offline(points, start, stop)
        if seconds:
            gone.append((seconds, {"name": name, "minutes": _minutes(seconds), "offline_now": still_gone}))
        if kind == digest.EVENT:
            fired = digest.event_times(points, start)
            if fired:
                found[kind].append((fired[-1], _timed(name, "times", fired)))
                moments += fired
        elif kind == digest.OTHER:
            count, now = digest.changes(points, start)
            if count:
                found[kind].append((count, {"name": name, "changes": count, "now": now}))
        else:
            act = digest.activity(points, start, stop)
            if not act.any:
                continue
            times, minutes, now = WORDS[kind]
            row = _timed(name, times, act.moments) | {now: act.now}
            if kind != digest.MOVEMENT:
                row[minutes] = _minutes(act.seconds)
            # Still open or on comes first, then whatever happened most recently.
            found[kind].append(((act.now, act.moments[-1] if act.moments else stop), row))
            if kind != digest.SAFETY:
                moments += act.moments
    return found, gone, moments


def _top(rows: list[tuple[Any, dict[str, Any]]], limit: int) -> tuple[list[dict[str, Any]], int]:
    ranked = [row for _, row in sorted(rows, key=lambda item: item[0], reverse=True)]
    return ranked[:limit], max(0, len(ranked) - limit)


async def fetch(house: House, memory: Memory, hours: float) -> dict[str, Any]:
    """The digest of the last `hours`."""
    if not recorder_available():
        return {"error": "Home Assistant's recorder isn't available, so there is no history to read."}
    hours = max(MIN_HOURS, min(float(hours), MAX_HOURS))
    stop_at = dt_util.utcnow()
    start_at = stop_at - timedelta(hours=hours)
    start, stop = start_at.timestamp(), stop_at.timestamp()

    watched = [st for st in watched_entities(house, events=True) if st.domain != "sensor"]
    loads = [e for e in (house.options.get(CONF_LOAD_SENSORS) or []) if house.hass.states.get(e)]
    states = await fetch_day(house, start_at, stop_at, [st.entity_id for st in watched] + loads)
    series = {entity_id: [history_point(s) for s in items] for entity_id, items in states.items()}

    kinds = {st.entity_id: digest.kind_of(st.entity_id, house.info(st.entity_id, st).device_class) for st in watched}
    found, gone, moments = _rows(series, kinds, {st.entity_id: st.name for st in watched}, start, stop)

    raised, logged, ignored = raised_since(memory.records, start)
    out: dict[str, Any] = {
        "from": local_minute(start),
        "to": local_minute(stop),
        "hours": hours,
        "house_watch_raised": [
            {"when": local_minute(r.ts), "severity": r.severity, "said": r.headline, "sent": delivered(r)[0]}
            for r in raised[-MAX_RAISED:]
        ],
        "logged_quietly": logged,
        "ignored": ignored,
    }
    left_out = {"house_watch_raised": max(0, len(raised) - MAX_RAISED)}
    for kind, section in SECTIONS.items():
        out[section], left_out[section] = _top(found[kind], MAX_ROWS[kind])

    threshold = house.settings.tunables["load_running_watts"]
    out["appliances"] = []
    for entity_id in loads:
        st = house.hass.states.get(entity_id)
        unit = st.attributes.get("unit_of_measurement")
        watts = [(ts, w) for ts, state in series.get(entity_id, []) if (w := reading(state, unit)) is not None]
        runs = load_runs(watts, start, stop, threshold)
        if runs.runs:
            out["appliances"].append(
                {
                    "name": st.name,
                    "runs": runs.runs,
                    "minutes_running": _minutes(runs.seconds),
                    "longest_minutes": _minutes(runs.longest),
                    "running_now": runs.now,
                }
            )

    out["offline"], left_out["offline"] = _top(gone, MAX_ROWS["offline"])
    still = digest.still_stretch(moments, start, stop)
    if still:
        out["still"] = {
            "from": local_minute(still[0]),
            "to": local_minute(still[1]),
            "hours": round((still[1] - still[0]) / 3600, 1),
            "meaning": "nothing opened, moved or fired an event in this stretch",
        }
    out["left_out"] = {section: n for section, n in left_out.items() if n}
    return out
