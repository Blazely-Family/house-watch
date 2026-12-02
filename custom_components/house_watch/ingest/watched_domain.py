"""Ingest gate: only the device domains worth watching.

In:  a Change.  Out: a reason to drop it, or None.

Watched domains (doors, locks, covers, motion, events...) are listed in
const.WATCHED_DOMAINS. Buttons and scripts are let through as evidence only.
Everything else (automations, sun, zones, helpers...) is dropped.
"""

from __future__ import annotations

from ..const import IGNORED_DOMAINS, WATCHED_DOMAINS
from ..house import House
from .change import EVIDENCE_ONLY_DOMAINS, Change


def check(change: Change, house: House) -> str | None:
    """Drop domains House Watch doesn't watch."""
    if change.domain in IGNORED_DOMAINS - EVIDENCE_ONLY_DOMAINS:
        return "domain ignored"
    if change.domain not in WATCHED_DOMAINS and change.domain not in EVIDENCE_ONLY_DOMAINS:
        return "domain not watched"
    return None
