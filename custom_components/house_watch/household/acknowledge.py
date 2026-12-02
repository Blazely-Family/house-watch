"""Household node: someone has seen an alert, so stop escalating it.

In:  the findings, a finding id (or None for the latest pushed, unacknowledged one).
Out: True when something was acknowledged. Every open finding for the same
     situation is acknowledged together, and their escalations stop.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable

from ..models import Finding


def acknowledge(records: Iterable[Finding], finding_id: str | None, cancel_escalation: Callable[[str], None]) -> bool:
    """Acknowledge a finding and everything else about the same situation."""
    records = list(records)
    target = None
    for rec in reversed(records):
        if (finding_id is None and rec.acked is None and rec.delivery.get("phone_targets")) or rec.id == finding_id:
            target = rec
            break
    if target is None:
        return False
    now = time.time()
    for rec in records:
        if rec.dedupe_key == target.dedupe_key and rec.acked is None:
            rec.acked = now
            cancel_escalation(rec.id)
    return True
