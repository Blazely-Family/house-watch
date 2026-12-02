"""Household node: silence a situation for some hours, or for good.

In:  the snooze list (dedupe key -> until; 0 means forever), a dedupe key, hours.
Out: the list updated in place.

A snoozed finding is still recorded (marked shadow) so "why didn't you tell
me?" has an answer; it just isn't delivered. See deliver/delivery.py.
"""

from __future__ import annotations

import time


def is_snoozed(suppressed: dict[str, float], key: str, now: float | None = None) -> bool:
    """True when a situation is snoozed or set to never."""
    until = suppressed.get(key)
    now = time.time() if now is None else now
    return until is not None and (until == 0 or until > now)


def snooze(suppressed: dict[str, float], key: str, hours: float) -> float | None:
    """Silence `key` for `hours` (0 or less = until un-snoozed). Returns the previous value, for undo."""
    prev = suppressed.get(key)
    suppressed[key] = 0 if hours <= 0 else time.time() + hours * 3600
    return prev


def unsnooze(suppressed: dict[str, float], key: str) -> None:
    """Remove a snooze or a 'never'."""
    suppressed.pop(key, None)
