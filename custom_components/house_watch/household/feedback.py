"""Household node: was a finding useful?

In:  the findings, the snooze list, a finding id (None = latest), and a
     verdict: useful, not_useful or never.
Out: True when applied. Feedback also acknowledges the finding (stops
     escalation). "never" silences that situation for good.

Feedback is shown to the model before similar judgements (judge/context.py),
which is how "not useful" teaches it.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable

from ..models import Finding

VERDICTS = ("useful", "not_useful", "never")


def give_feedback(
    records: Iterable[Finding],
    suppressed: dict[str, float],
    finding_id: str | None,
    verdict: str,
    cancel_escalation: Callable[[str], None],
) -> bool:
    """Apply household feedback to a finding."""
    if verdict not in VERDICTS:
        return False
    target = None
    for rec in reversed(list(records)):
        if finding_id is None or rec.id == finding_id:
            target = rec
            break
    if target is None:
        return False
    target.feedback = verdict
    if target.acked is None:
        target.acked = time.time()
    cancel_escalation(target.id)
    if verdict == "never":
        suppressed[target.dedupe_key] = 0
    return True
