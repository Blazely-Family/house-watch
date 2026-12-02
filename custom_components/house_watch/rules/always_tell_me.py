"""Rules loop: check always-tell-me rules and fire them.

In:  a rule entity's state (on every change, and every 30 seconds for all of them).
Out: a Finding handed straight to Deliver (no LLM), or the rule's situation
     resolved when the entity leaves the matching state.

Wiring for one rule and one entity, in order:

1. Matches?  state, after dark, profile, held for long enough (rules/rule.py).
   No, and it has left the matching state -> resolve the situation.
2. Due?      first time, or the reminder interval has passed.
3. Count     how many times this week (for "it keeps happening" lines).
4. Headline  plain first, phrase-bank line for repeats (rules/headline.py).
5. Deliver.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING

from homeassistant.core import State, callback

from ..learn.state_since import since_ts
from ..models import Finding
from .headline import headline
from .rule import AlwaysRule

if TYPE_CHECKING:
    from ..house import House
    from ..memory import Memory

WEEK = 7 * 24 * 3600
MAX_FIRED_KEPT = 100


def count_fired(fired: dict[str, list[float]], key: str, now: float) -> int:
    """Record a firing and return how many times this week, this one included."""
    times = [t for t in fired.get(key, []) if now - t < WEEK]
    times.append(now)
    fired[key] = times[-MAX_FIRED_KEPT:]
    return len(times)


class AlwaysTellMe:
    """The configured rules, and when each last fired for each entity."""

    def __init__(
        self,
        house: House,
        memory: Memory,
        rules: list[AlwaysRule],
        emit: Callable[..., None],
        resolve: Callable[[str], None],
    ) -> None:
        """Wire to the house, memory, Deliver, and the resolver."""
        self.house = house
        self.memory = memory
        self.rules = rules
        self.entities = {e for r in rules for e in r.entities}
        self.emit = emit
        self.resolve = resolve
        self.fired_at: dict[tuple[str, str], float] = {}  # (rule id, entity id) -> last fired

    def check_entity(self, entity_id: str, state: State) -> None:
        """Check every rule that covers this entity."""
        if entity_id not in self.entities:
            return
        for rule in self.rules:
            if entity_id in rule.entities:
                self.evaluate(rule, entity_id, state)

    @callback
    def tick(self, _now: datetime | None = None) -> None:
        """Check every rule against every entity's current state (catches 'held for N minutes')."""
        for rule in self.rules:
            for entity_id in rule.entities:
                st = self.house.hass.states.get(entity_id)
                if st is not None:
                    self.evaluate(rule, entity_id, st)

    def evaluate(self, rule: AlwaysRule, entity_id: str, state: State) -> None:
        """Fire, remind or resolve one rule for one entity."""
        key = (rule.rule_id, entity_id)
        dedupe = f"rule:{rule.rule_id}:{entity_id}"
        now = time.time()
        since = since_ts(self.memory.since, state)
        profile = self.house.profile
        if not rule.matches(state=state.state, state_since=since, now=now, dark=self.house.dark, profile=profile):
            if state.state not in rule.states and key in self.fired_at:
                self.fired_at.pop(key, None)
                self.resolve(dedupe)
            return
        previous = self.fired_at.get(key)
        if not rule.due(previous, now):
            return
        self.fired_at[key] = now
        minutes = (now - since) / 60
        count = count_fired(self.memory.fired, dedupe, now)
        line, plain = headline(
            rule,
            name=state.name,
            state=state.state,
            minutes=minutes,
            reminder=previous is not None,
            count=count,
            style=self.house.settings.style,
            bank=self.memory.bank,
        )
        self.emit(
            Finding(
                id=uuid.uuid4().hex[:12],
                ts=now,
                source=f"rule:{rule.title}",
                severity=rule.severity,
                headline=line,
                reason=f"Always-tell-me rule '{rule.title}' matched: {plain}",
                dedupe_key=dedupe,
                profile=self.house.profile,
                entity_ids=[entity_id],
                evidence={"times_this_week": count, "reminder": previous is not None},
            ),
            from_llm=False,
            reminder=True,
        )
