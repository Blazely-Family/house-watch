"""Deliver stage node: a daily limit on how often the LLM may speak.

In:  the Daily speaking budget setting.
Out: how many spoken LLM alerts are left today; spend() uses one.

Rules and self-checks don't spend it. When it's gone, LLM alerts become
advisories (see deliver/route.py). Resets at local midnight.
"""

from __future__ import annotations

from homeassistant.util import dt as dt_util


class SpeakingBudget:
    """Spoken LLM alerts used today."""

    def __init__(self) -> None:
        """Nothing spoken yet."""
        self._day = ""
        self._used = 0

    def left(self, budget: float) -> int:
        """How many more LLM alerts may be spoken today."""
        today = dt_util.now().date().isoformat()
        if self._day != today:
            self._day, self._used = today, 0
        return int(budget) - self._used

    def spend(self) -> None:
        """One LLM alert was spoken."""
        self._used += 1
