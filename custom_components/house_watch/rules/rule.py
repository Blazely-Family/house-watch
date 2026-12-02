"""'Always tell me' rules: the deterministic safety floor. No HA imports.

Each rule is configured in the UI: which entities, which states count,
how long the state must last, whether only when dark, in which profiles,
how severe, and how often to remind. Nothing here names a real device.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..const import (
    PROFILES,
    RULE_ENTITIES,
    RULE_FOR_MINUTES,
    RULE_MESSAGE,
    RULE_ONLY_DARK,
    RULE_PROFILES,
    RULE_REPEAT_MINUTES,
    RULE_SEVERITY,
    RULE_STATES,
    SEVERITY_ALERT,
)


@dataclass(slots=True)
class AlwaysRule:
    """A user-nominated rule."""

    rule_id: str
    title: str
    entities: list[str]
    states: list[str]
    for_minutes: float = 0
    only_when_dark: bool = False
    profiles: list[str] = field(default_factory=lambda: list(PROFILES))
    severity: str = SEVERITY_ALERT
    repeat_minutes: float = 0
    message: str = ""

    @classmethod
    def from_subentry(cls, rule_id: str, title: str, data: dict[str, Any]) -> AlwaysRule:
        """Build from a config subentry's data."""
        states = [s.strip() for s in str(data.get(RULE_STATES, "on")).split(",") if s.strip()]
        return cls(
            rule_id=rule_id,
            title=title,
            entities=list(data.get(RULE_ENTITIES, [])),
            states=states or ["on"],
            for_minutes=float(data.get(RULE_FOR_MINUTES, 0) or 0),
            only_when_dark=bool(data.get(RULE_ONLY_DARK, False)),
            profiles=list(data.get(RULE_PROFILES) or PROFILES),
            severity=str(data.get(RULE_SEVERITY, SEVERITY_ALERT)),
            repeat_minutes=float(data.get(RULE_REPEAT_MINUTES, 0) or 0),
            message=str(data.get(RULE_MESSAGE, "") or ""),
        )

    def matches(
        self,
        *,
        state: str,
        state_since: float,
        now: float,
        dark: bool,
        profile: str,
    ) -> bool:
        """True when this entity's current state should fire the rule."""
        if state not in self.states:
            return False
        if self.only_when_dark and not dark:
            return False
        if profile not in self.profiles:
            return False
        return now - state_since >= self.for_minutes * 60

    def due(self, last_fired: float | None, now: float) -> bool:
        """True when the rule may fire (first time, or a reminder is due)."""
        if last_fired is None:
            return True
        if self.repeat_minutes <= 0:
            return False
        return now - last_fired >= self.repeat_minutes * 60

    def headline(self, name: str, state: str, minutes: float) -> str:
        """Plain, factual message. `{name}`, `{state}` and `{minutes}` fill in."""
        template = self.message or "{name} is {state}{for_text}."
        for_text = f" for {int(minutes)} minutes" if minutes >= 1 else ""
        try:
            return template.format(name=name, state=state, minutes=int(minutes), for_text=for_text)
        except (KeyError, IndexError, ValueError):
            return f"{name} is {state}{for_text}."
