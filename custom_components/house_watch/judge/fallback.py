"""Judge node: what to do when the language model can't help.

In:  the candidates of a triage job, and why the LLM couldn't judge them.
Out: a plainly worded advisory Finding for each serious candidate (an
     unexplained opening, anything while away, voltage out of range, or
     load nothing explains). Everything else is skipped, so a dead LLM
     doesn't turn into a flood of noise.
"""

from __future__ import annotations

import logging
import time
import uuid

from ..const import SEVERITY_ADVISE
from ..models import Candidate, Finding

_LOGGER = logging.getLogger(__name__)


SERIOUS_WORDS = ("no request", "away", "supply voltage", "no known load explains")


def is_serious(cand: Candidate) -> bool:
    """Openings nobody asked for, anything while away, and the two power checks."""
    return any(word in r for r in cand.reasons for word in SERIOUS_WORDS)


def fallback_findings(candidates: list[Candidate], why: str, profile: str) -> list[Finding]:
    """Plain advisories for the serious candidates only."""
    out = []
    for cand in candidates:
        obs, reasons = cand.obs, cand.reasons
        if not is_serious(cand):
            _LOGGER.debug("House Watch skipped %s (%s): %s", obs.entity_id, why, reasons)
            continue
        where = f" in {obs.area_name}" if obs.area_name else ""
        out.append(
            Finding(
                id=uuid.uuid4().hex[:12],
                ts=time.time(),
                source="fallback",
                severity=SEVERITY_ADVISE,
                headline=f"{obs.name}{where}: {obs.new}. {reasons[0].capitalize()}.",
                reason=f"{'; '.join(reasons)} ({why}).",
                dedupe_key=f"fallback:{obs.entity_id}:{obs.new}",
                profile=profile,
                entity_ids=[obs.entity_id],
            )
        )
    return out
