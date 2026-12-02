"""Findings node: mark findings resolved when their situation clears.

* resolve_key: a whole situation (dedupe key) cleared, e.g. a rule's entity
  left the matching state, or House Watch's own health recovered.
* resolve_if_rested: an entity went back to a resting state (closed, off,
  locked...); any finding about it whose entities are all resting is done.
* resolve_about: a meter said its own situation is over (voltage back in
  range, extra load gone); findings about that meter alone are done.

In:  the findings, what cleared, and a way to stop pending escalations.
Out: True when anything changed. Resolved findings drop off the advisory list.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from ..learn.baseline import RESTING_STATES
from ..models import Finding


def resolve_key(records: Iterable[Finding], key: str, cancel_escalation: Callable[[str], None]) -> None:
    """Resolve every open finding for this situation."""
    for rec in records:
        if rec.dedupe_key == key and not rec.resolved:
            rec.resolved = True
            cancel_escalation(rec.id)


def resolve_if_rested(
    records: Iterable[Finding],
    entity_id: str,
    state: str,
    state_of: Callable[[str], str | None],
    cancel_escalation: Callable[[str], None],
) -> bool:
    """Resolve findings about `entity_id` once all their entities are resting."""
    if state not in RESTING_STATES:
        return False
    changed = False
    for rec in records:
        if (
            not rec.resolved
            and rec.entity_ids
            and entity_id in rec.entity_ids
            and all(state_of(e) in RESTING_STATES for e in rec.entity_ids)
        ):
            rec.resolved = True
            cancel_escalation(rec.id)
            changed = True
    return changed


def resolve_about(records: Iterable[Finding], entity_id: str, cancel_escalation: Callable[[str], None]) -> bool:
    """Resolve open findings that are about this entity and nothing else."""
    changed = False
    for rec in records:
        if not rec.resolved and rec.entity_ids and set(rec.entity_ids) == {entity_id}:
            rec.resolved = True
            cancel_escalation(rec.id)
            changed = True
    return changed
