"""Lookup node: what has House Watch learned about one entity?

In:  the baseline, the findings, and an entity id.
Out: a dict for the model: for each state it has been seen entering, how
     many times, how long it usually lasts and the hours it most often
     happens; and how its earlier findings were judged.

No Home Assistant imports; no history is read. This is the picture of
normal House Watch already keeps (learn/baseline.py).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from ..learn.baseline import Baseline
from ..models import Finding

MAX_STATES = 8
BUSIEST_HOURS = 3


def how_often(baseline: Baseline, records: Iterable[Finding], entity_id: str) -> dict[str, Any]:
    """What is known about how often this entity does each thing."""
    learned = []
    states = baseline.counts.get(entity_id, {})
    for state, slots in sorted(states.items(), key=lambda kv: -sum(kv[1].values()))[:MAX_STATES]:
        hours: dict[str, int] = {}
        for slot, n in slots.items():
            hours[slot[:2]] = hours.get(slot[:2], 0) + n
        row: dict[str, Any] = {
            "state": state,
            "times_seen": sum(slots.values()),
            "busiest_hours": [f"{h}:00" for h in sorted(hours, key=lambda h: -hours[h])[:BUSIEST_HOURS]],
        }
        usual = baseline.typical_duration(entity_id, state)
        if usual:
            row["usually_lasts_up_to_minutes"] = round(usual / 60, 1)
        learned.append(row)
    findings: dict[str, int] = {}
    for rec in records:
        if entity_id in rec.entity_ids:
            findings[rec.severity] = findings.get(rec.severity, 0) + 1
    out: dict[str, Any] = {"entity_id": entity_id, "learned": learned, "earlier_findings": findings}
    if not learned:
        out["note"] = "House Watch hasn't learned anything about this yet. Try its history instead."
    return out
