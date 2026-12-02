"""Review data: one entity that is currently holding an active state."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.core import State

from ..models import EntityInfo


@dataclass(slots=True)
class Held:
    """An entity, its info, and how long it has been in its current state."""

    state: State
    info: EntityInfo
    elapsed: float  # seconds in the current state (survives restarts, see learn/state_since.py)

    @property
    def minutes(self) -> int:
        """Whole minutes held."""
        return int(self.elapsed / 60)
