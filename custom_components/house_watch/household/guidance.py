"""Household node: standing guidance, read before every judgement.

Guidance is plain sentences from the household, such as "The gate opening
at 8 on weekdays is the school run". It goes into every prompt
(judge/context.py), and is listed by the guidance sensor.

In:  the guidance list (and the change log, for undo).
Out: the list updated in place.

* add_guidance / remove_guidance: from chat or services; logged for undo.
* set_guidance: from Configure; replaces the list, keeping ids of unchanged lines.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from .change_log import log_change

MAX_GUIDANCE = 50
MAX_CHARS = 300


def add_guidance(
    guidance: list[dict[str, Any]], changes: list[dict[str, Any]], text: str, by: str | None
) -> dict[str, Any]:
    """Remember a standing instruction."""
    item = {"id": uuid.uuid4().hex[:8], "text": text, "ts": time.time(), "by": by}
    guidance.append(item)
    del guidance[:-MAX_GUIDANCE]
    log_change(changes, "guidance_add", f"remember: {text}", {"id": item["id"]}, by)
    return item


def remove_guidance(
    guidance: list[dict[str, Any]], changes: list[dict[str, Any]], guidance_id: str, by: str | None
) -> bool:
    """Forget a standing instruction."""
    item = next((g for g in guidance if g["id"] == guidance_id), None)
    if item is None:
        return False
    guidance.remove(item)
    log_change(changes, "guidance_remove", f"forget: {item['text']}", {"item": item}, by)
    return True


def set_guidance(guidance: list[dict[str, Any]], texts: list[str]) -> None:
    """Replace the whole list (from Configure), keeping ids of unchanged lines."""
    by_text = {g["text"]: g for g in guidance}
    new = []
    for text in texts:
        text = " ".join(text.split())[:MAX_CHARS]
        if text:
            new.append(by_text.get(text) or {"id": uuid.uuid4().hex[:8], "text": text, "ts": time.time(), "by": None})
    guidance[:] = new[-MAX_GUIDANCE:]
