"""Judge gate: check the model's answer before anything acts on it. No Home Assistant imports.

In:  the model's raw answer, and the entity ids that were in the brief.
Out: a clean verdict dict (verdict, headline, reason, entity_ids,
     dedupe_key), or None when the answer is unusable.

The model can only name entities it was shown, headlines are capped at 25
words, and dedupe keys are stripped of times and numbers so the same
situation keeps the same key.
"""

from __future__ import annotations

import re
from typing import Any

from ..const import SEVERITIES, SEVERITY_IGNORE

MAX_HEADLINE_WORDS = 25

_TIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{1,2}:\d{2}(?::\d{2})?)?|\d{1,2}:\d{2}(?::\d{2})?|\d{3,}|\b\d+\b")


def normalise_key(raw: Any) -> str:
    """A stable dedupe key: no dates, times or stray numbers, which change each time."""
    text = _TIME_RE.sub("", str(raw or "")).lower()
    text = re.sub(r"[\s_:\-]+", "_", text).strip("_")
    return text[:120]


def validate(answer: Any, allowed_entities: set[str]) -> dict[str, Any] | None:
    """Return a clean verdict dict, or None if the answer is unusable."""
    if not isinstance(answer, dict):
        return None
    verdict = str(answer.get("verdict", "")).strip().lower()
    if verdict not in SEVERITIES:
        return None
    headline = " ".join(str(answer.get("headline", "")).split())
    if not headline and verdict != SEVERITY_IGNORE:
        return None
    words = headline.split(" ")
    if len(words) > MAX_HEADLINE_WORDS:
        headline = " ".join(words[:MAX_HEADLINE_WORDS]) + "..."
    raw_ids = answer.get("entity_ids") or []
    if isinstance(raw_ids, str):
        raw_ids = [raw_ids]
    # Only keep entities that were actually in the brief; the model can't
    # invent new ones.
    ids = [e for e in (str(x).strip() for x in raw_ids) if e in allowed_entities]
    key = normalise_key(answer.get("dedupe_key", ""))
    if not key:
        key = "llm:" + (ids[0] if ids else headline[:40].lower())
    return {
        "verdict": verdict,
        "headline": headline,
        "reason": " ".join(str(answer.get("reason", "")).split())[:500],
        "entity_ids": ids,
        "dedupe_key": key,
    }
