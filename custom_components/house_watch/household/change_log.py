"""Household node: a short log of changes made by chat, so they can be undone.

In:  the change list, what kind of change, a summary in words, the data
     needed to reverse it, and who made it.
Out: the list updated in place (newest last, at most 30 kept).
"""

from __future__ import annotations

import time
from typing import Any

MAX_CHANGES = 30


def log_change(changes: list[dict[str, Any]], kind: str, summary: str, data: dict[str, Any], by: str | None) -> None:
    """Append one change."""
    changes.append({"kind": kind, "summary": summary, "data": data, "by": by, "ts": time.time()})
    del changes[:-MAX_CHANGES]
