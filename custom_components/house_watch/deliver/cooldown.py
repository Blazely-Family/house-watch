"""Deliver stage gate: don't raise the same situation twice in a row.

In:  a finding's dedupe key and time.
Out: True when the same situation was delivered within the Cooldown setting.

Reminders from always-tell-me rules skip this gate; they have their own
repeat interval. A situation that clears is forgotten here (clear), so if
it happens again it is raised again straight away.
"""

from __future__ import annotations


class Cooldown:
    """When each situation was last delivered."""

    def __init__(self) -> None:
        """Nothing delivered yet."""
        self._last: dict[str, float] = {}

    def recently_raised(self, key: str, now: float, minutes: float) -> bool:
        """True when `key` was delivered less than `minutes` ago."""
        return now - self._last.get(key, 0) < minutes * 60

    def note(self, key: str, now: float) -> None:
        """Remember that `key` was just delivered."""
        self._last[key] = now

    def clear(self, key: str) -> None:
        """The situation cleared; raise it straight away if it comes back."""
        self._last.pop(key, None)
