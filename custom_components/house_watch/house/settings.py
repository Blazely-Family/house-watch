"""The household's live settings: switches, numbers, profile override and style.

These are changed from House Watch's own switch, number and select entities
and read by the nodes. They are not options (Configure); they change at run
time and are restored by the entities after a restart.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..const import PROFILE_AUTO, SWITCHES, TUNABLES
from ..personality.phrase_bank import DEFAULT_STYLE


@dataclass(slots=True)
class Settings:
    """Switches (on/off), tunables (numbers), the profile override and the personality style."""

    switches: dict[str, bool] = field(default_factory=lambda: dict(SWITCHES))
    tunables: dict[str, float] = field(default_factory=lambda: {k: v[0] for k, v in TUNABLES.items()})
    profile_override: str = PROFILE_AUTO
    style: str = DEFAULT_STYLE
