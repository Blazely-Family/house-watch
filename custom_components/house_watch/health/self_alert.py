"""Health loop: speak up when House Watch itself has been unwell for a few minutes.

In:  the health result, every minute.
Out: one alert ("House Watch needs a look: ...") after 3 minutes of
     trouble, sent straight to Deliver; resolved when health is ok again.
     It doesn't repeat while the state stays the same.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from typing import Any

from ..const import SEVERITY_ALERT
from ..models import Finding

HEALTH_GRACE_MINUTES = 3
HEALTH_KEY = "self:health"


class SelfAlert:
    """Tracks how long health has been bad, and whether it has been announced."""

    def __init__(self, emit: Callable[..., None], resolve: Callable[[str], None]) -> None:
        """Healthy so far."""
        self.emit = emit
        self.resolve = resolve
        self.bad_since: float | None = None
        self.announced = "ok"

    def update(self, state: str, checks: dict[str, Any], profile: str) -> None:
        """Feed one health result."""
        now = time.time()
        if state == "ok":
            self.bad_since = None
            if self.announced != "ok":
                self.announced = "ok"
                self.resolve(HEALTH_KEY)
            return
        if self.bad_since is None:
            self.bad_since = now
            return
        if now - self.bad_since < HEALTH_GRACE_MINUTES * 60 or self.announced == state:
            return
        self.announced = state
        problems = checks.get("problems") or ["something is wrong"]
        self.emit(
            Finding(
                id=uuid.uuid4().hex[:12],
                ts=now,
                source="self-check",
                severity=SEVERITY_ALERT,
                headline=f"House Watch needs a look: {'; '.join(problems)}.",
                reason=f"Health is {state}: {checks}",
                dedupe_key=HEALTH_KEY,
                profile=profile,
            ),
            from_llm=False,
            reminder=True,
        )
