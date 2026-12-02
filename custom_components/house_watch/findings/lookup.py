"""Findings node: look findings up for entities, services and chat. Read-only.

* find:            by id, or the latest one worth talking about.
* last_finding:    the latest at log level or above (the "last finding" sensor).
* open_advisories: delivered, unresolved findings for the advisory list. LLM
                   findings drop off after two hours; rule findings stay
                   until their situation clears.
"""

from __future__ import annotations

import time
from collections.abc import Iterable

from ..const import SEVERITIES, SEVERITY_IGNORE, SEVERITY_LOG
from ..models import Finding

LLM_FINDING_TTL = 2 * 60 * 60
MAX_ADVISORIES = 20


def find(records: Iterable[Finding], finding_id: str | None) -> Finding | None:
    """A finding by id, or the latest one that isn't an ignore."""
    for rec in reversed(list(records)):
        if finding_id:
            if rec.id == finding_id:
                return rec
        elif rec.severity != SEVERITY_IGNORE:
            return rec
    return None


def last_finding(records: Iterable[Finding]) -> Finding | None:
    """Most recent finding above log level."""
    for rec in reversed(list(records)):
        if SEVERITIES.index(rec.severity) >= SEVERITIES.index(SEVERITY_LOG):
            return rec
    return None


def open_advisories(records: Iterable[Finding]) -> list[Finding]:
    """Delivered, unresolved findings worth showing."""
    now = time.time()
    out = []
    for rec in records:
        if rec.resolved or rec.shadow or not rec.delivery.get("advisory"):
            continue
        if rec.source in ("triage", "review", "fallback") and now - rec.ts > LLM_FINDING_TTL:
            continue
        out.append(rec)
    return out[-MAX_ADVISORIES:]
