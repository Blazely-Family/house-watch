"""Learn node: an entity was given a new entity id. Keep what was learned.

In:  memory, the old entity id and the new one.
Out: memory with everything that was filed under the old id moved to the
     new one: how often it does each thing and for how long, its usual
     readings, when it was first seen, when it entered its current state,
     which changes it follows, a picked meter's learned runs, earlier
     findings about it, and any snooze on a situation named after it.

Without this a renamed door looks like a door never seen before, and the
weeks of "this is normal at 7 am" are lost. If the new id already has
something learned (it was there before), that is kept and the old id's
copy is dropped. No Home Assistant imports.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..memory import Memory


def _move(table: dict[str, Any], old: str, new: str) -> None:
    """Refile one entry of a table keyed by entity id."""
    if old in table:
        value = table.pop(old)
        table.setdefault(new, value)


def _swap_in_keys(table: dict[str, Any], old: str, new: str) -> None:
    """Refile entries whose key mentions the old id as a whole id ("door|on", "left-open:door")."""
    whole = re.compile(re.escape(old) + r"(?![a-z0-9_])")
    for key in [k for k in table if whole.search(k)]:
        table.setdefault(whole.sub(new, key), table.pop(key))


def carry_over(memory: Memory, old: str, new: str) -> None:
    """Move everything learned about `old` to `new`."""
    if not old or not new or old == new:
        return
    baseline, pairs = memory.baseline, memory.pairs
    for table in (baseline.counts, baseline.durations, baseline.numeric, baseline.first_seen, memory.since):
        _move(table, old, new)
    for table in (memory.loads, memory.supplies, memory.volts, memory.plugs):
        _move(table, old, new)
    for table in (pairs.seen, pairs.labels, pairs.follows, *pairs.follows.values()):
        _swap_in_keys(table, old, new)
    for supply in memory.supplies.values():
        _move(supply.on_here, old, new)
    _swap_in_keys(memory.suppressed, old, new)
    _swap_in_keys(memory.fired, old, new)
    memory.power_learned = sorted({new if e == old else e for e in memory.power_learned})
    for rec in memory.records:
        rec.entity_ids = [new if e == old else e for e in rec.entity_ids]
    memory.save_later()
