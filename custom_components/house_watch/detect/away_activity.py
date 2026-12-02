"""Detector: someone or something moving while everyone is away.

In:  a Moment.  Out: a reason, or None.

Motion, occupancy or person detection turning on while the profile is Away.
"""

from __future__ import annotations

from ..const import PROFILE_AWAY
from ..kinds import is_presence
from .moment import Moment


def detect(moment: Moment) -> str | None:
    """Presence detected while away."""
    if is_presence(moment.obs) and moment.profile == PROFILE_AWAY:
        return "activity detected while everyone is away"
    return None
