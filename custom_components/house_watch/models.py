"""The plain data that flows between House Watch's nodes. No Home Assistant imports.

* EntityInfo: what House Watch knows about an entity (name, area, ignored?).
* Observation: one change in the house, made by the Ingest stage.
* Evidence: what happened around an observation, found by the Detect stage.
* Candidate: an observation plus the reasons it might matter, for Batch.
* Finding: a decision, made by Judge or a rule, handed to Deliver.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class EntityInfo:
    """Registry facts about one entity, looked up once and cached."""

    excluded: bool  # True when House Watch should never watch it (see house/entity_info.py)
    name: str
    device_class: str | None
    area_id: str | None
    area_name: str | None
    device_id: str | None
    parent_device_id: str | None = None  # the device this one hangs off (a meter channel under its relay)


@dataclass(slots=True)
class Observation:
    """One normalised change in the house.

    Built from a Home Assistant state change. Only the facts the watcher
    reasons with are kept, so the record is small enough to hand to an LLM.
    """

    ts: float
    entity_id: str
    domain: str
    name: str
    old: str | None
    new: str
    device_class: str | None = None
    area_id: str | None = None
    area_name: str | None = None
    device_id: str | None = None
    parent_device_id: str | None = None  # the device this one hangs off, if any
    attrs: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        """Return a plain dict."""
        return asdict(self)

    def short(self) -> str:
        """Return a one-line description for prompts and logs."""
        where = f" in {self.area_name}" if self.area_name else ""
        extra = ""
        if self.attrs:
            extra = " (" + ", ".join(f"{k}={v}" for k, v in self.attrs.items()) + ")"
        return f"{self.name}{where}: {self.old} -> {self.new}{extra}"


@dataclass(slots=True)
class Evidence:
    """What else happened around an observation."""

    requests: list[Observation] = field(default_factory=list)
    presence: list[Observation] = field(default_factory=list)
    related: list[Observation] = field(default_factory=list)
    # Joined dots, as plain sentences for the model (detect/just_before.py, learn/pairs.py, power/).
    facts: list[str] = field(default_factory=list)

    @property
    def explained(self) -> bool:
        """True when something plausibly asked for this change."""
        return bool(self.requests)

    def summary(self) -> dict[str, Any]:
        """Return a compact, serialisable summary."""
        return {
            "requests": [o.short() for o in self.requests],
            "presence": [o.short() for o in self.presence],
            "related": [o.short() for o in self.related[-10:]],
            "facts": list(self.facts),
        }


@dataclass(slots=True)
class Candidate:
    """An observation that a detector thinks might matter, waiting to be judged."""

    obs: Observation
    reasons: list[str]
    evidence: Evidence = field(default_factory=Evidence)


@dataclass(slots=True)
class Finding:
    """Something the watcher decided about, delivered or not."""

    id: str
    ts: float
    source: str  # "rule:<id>", "triage", "review"
    severity: str
    headline: str
    reason: str
    dedupe_key: str
    profile: str
    entity_ids: list[str] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)
    rarity: float | None = None
    llm: dict[str, Any] | None = None
    delivery: dict[str, Any] = field(default_factory=dict)
    shadow: bool = False
    feedback: str | None = None
    resolved: bool = False
    acked: float | None = None

    def as_dict(self) -> dict[str, Any]:
        """Return a plain dict."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Finding:
        """Build from a stored dict, ignoring unknown keys."""
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)
