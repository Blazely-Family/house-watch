"""Ingest data: one raw state change from Home Assistant, before any judgement.

Made from a state_changed event (Change.from_event). Gates read it; the
observation builder turns what survives into an Observation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from homeassistant.core import Event, EventStateChangedData, State
from homeassistant.util import dt as dt_util

# Domains whose changes are kept only as evidence for other changes (someone
# pressed a button or ran a script), never judged on their own.
EVIDENCE_ONLY_DOMAINS = {"button", "input_button", "script"}


@dataclass(slots=True)
class Change:
    """A state change, with the moment it was seen."""

    entity_id: str
    domain: str
    old: State | None
    new: State
    now: datetime
    ts: float

    @property
    def is_event(self) -> bool:
        """True for event entities, whose state is the time the event happened."""
        return self.domain == "event"

    @property
    def evidence_only(self) -> bool:
        """True for buttons and scripts: evidence for other changes, not judged themselves."""
        return self.domain in EVIDENCE_ONLY_DOMAINS

    @classmethod
    def from_event(cls, event: Event[EventStateChangedData]) -> Change | None:
        """Build from a state_changed event; None when the entity was removed."""
        new: State | None = event.data["new_state"]
        if new is None:
            return None
        now = dt_util.now()
        return cls(
            entity_id=new.entity_id,
            domain=new.domain,
            old=event.data["old_state"],
            new=new,
            now=now,
            ts=now.timestamp(),
        )
