"""Plain data types shared by House Watch. No Home Assistant imports."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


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
        }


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
