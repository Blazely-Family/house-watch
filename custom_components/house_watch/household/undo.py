"""Household node: reverse the latest change made by chat.

In:  the change log, the guidance list and the snooze list.
Out: the summary of what was undone, or None when there's nothing to undo.

Handles the three kinds of chat change: guidance added, guidance removed,
and a snooze (which restores whatever snooze was there before).
"""

from __future__ import annotations

from typing import Any


def undo_last_change(
    changes: list[dict[str, Any]], guidance: list[dict[str, Any]], suppressed: dict[str, float]
) -> str | None:
    """Undo the newest change."""
    if not changes:
        return None
    change = changes.pop()
    data = change["data"]
    if change["kind"] == "guidance_add":
        guidance[:] = [g for g in guidance if g["id"] != data["id"]]
    elif change["kind"] == "guidance_remove":
        guidance.append(data["item"])
    elif change["kind"] == "snooze":
        if data.get("prev") is None:
            suppressed.pop(data["key"], None)
        else:
            suppressed[data["key"]] = data["prev"]
    return change["summary"]
