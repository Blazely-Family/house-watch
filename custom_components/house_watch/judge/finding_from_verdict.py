"""Judge node: turn a validated verdict into a Finding.

In:  the verdict, where it came from (triage or review), the evidence shown
     to the model, the entities to fall back on, the profile, shadow mode,
     and the LLM's latency.
Out: a Finding, or None for an "ignore" when shadow mode is off.

In shadow mode even ignores are recorded, so the household can see what
House Watch skipped and why.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from ..const import SEVERITY_IGNORE
from ..models import Finding


def finding_from_verdict(
    verdict: dict[str, Any],
    source: str,
    *,
    evidence: dict[str, Any],
    default_ids: list[str],
    profile: str,
    shadow: bool,
    latency: float | None,
) -> Finding | None:
    """The Finding for this verdict."""
    if verdict["verdict"] == SEVERITY_IGNORE and not shadow:
        return None
    return Finding(
        id=uuid.uuid4().hex[:12],
        ts=time.time(),
        source=source,
        severity=verdict["verdict"],
        headline=verdict["headline"],
        reason=verdict["reason"],
        dedupe_key=verdict["dedupe_key"],
        profile=profile,
        entity_ids=verdict["entity_ids"] or default_ids,
        evidence=evidence,
        rarity=None,
        llm={"latency_s": latency},
        shadow=shadow,
    )
