"""Learn node: which changes usually follow which.

In:  the pairs kept in memory, an observation, and what changed just before
     it (detect/just_before.py).
Out: the counts updated (learn_pair), or the dots joined as sentences
     (usual_partners): "usually follows the doorbell (12 of 14 times)", and
     "normally follows the doorbell (9 of 10 times), but not this time".

Counted, not configured: nobody tells House Watch that the gate follows the
doorbell. Each change keeps only its most frequent partners, so the store
stays small. No Home Assistant imports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..models import Observation
from .baseline import RESTING_STATES

KEEP_PARTNERS = 12
PRUNE_ABOVE = 24
USUAL_MIN_SEEN = 5
USUAL_SHARE = 0.7
MISSING_MIN_SEEN = 8
MISSING_SHARE = 0.85


@dataclass
class Pairs:
    """How often each change has been seen, and what came just before it."""

    seen: dict[str, int] = field(default_factory=dict)  # "entity|state" -> times seen
    follows: dict[str, dict[str, int]] = field(default_factory=dict)  # change -> earlier change -> times
    labels: dict[str, str] = field(default_factory=dict)  # "entity|state" -> "Name state", for sentences

    def to_dict(self) -> dict[str, Any]:
        """Serialise for storage."""
        return {"seen": self.seen, "follows": self.follows, "labels": self.labels}

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> Pairs:
        """Restore from storage."""
        data = data or {}
        return cls(
            seen=dict(data.get("seen", {})),
            follows={k: dict(v) for k, v in data.get("follows", {}).items()},
            labels=dict(data.get("labels", {})),
        )


def key(obs: Observation) -> str:
    """The change an observation counts as."""
    return f"{obs.entity_id}|{obs.new}"


def worth_pairing(obs: Observation) -> bool:
    """Only changes into an active state are paired: 'door opened', not 'door closed'."""
    return obs.domain != "sensor" and obs.new not in RESTING_STATES


def learn_pair(pairs: Pairs, obs: Observation, before: list[Observation]) -> None:
    """Count this change, and each active change that came just before it."""
    if not worth_pairing(obs):
        return
    k = key(obs)
    pairs.seen[k] = pairs.seen.get(k, 0) + 1
    pairs.labels[k] = f"{obs.name} {obs.new}"
    partners = pairs.follows.setdefault(k, {})
    for other in before:
        if worth_pairing(other):
            ok = key(other)
            partners[ok] = partners.get(ok, 0) + 1
            pairs.labels[ok] = f"{other.name} {other.new}"
    if len(partners) > PRUNE_ABOVE:
        keep = sorted(partners, key=lambda p: -partners[p])[:KEEP_PARTNERS]
        pairs.follows[k] = {p: partners[p] for p in keep}


def usual_partners(pairs: Pairs, obs: Observation, before: list[Observation]) -> list[str]:
    """What this change usually follows: the partners that were there, and the ones that weren't."""
    k = key(obs)
    seen = pairs.seen.get(k, 0)
    if seen < USUAL_MIN_SEEN:
        return []
    present = {key(o) for o in before}
    out = []
    for partner, n in sorted(pairs.follows.get(k, {}).items(), key=lambda p: -p[1]):
        share = n / seen
        label = pairs.labels.get(partner, partner)
        if partner in present and share >= USUAL_SHARE:
            out.append(f"usually follows {label} ({n} of {seen} times), as it did now")
        elif partner not in present and seen >= MISSING_MIN_SEEN and share >= MISSING_SHARE:
            out.append(f"normally follows {label} ({n} of {seen} times), but not this time")
    return out[:3]
