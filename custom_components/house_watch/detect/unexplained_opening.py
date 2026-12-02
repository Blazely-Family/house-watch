"""Detector: a door, gate or window opened with no explanation.

In:  a Moment.  Out: a reason, or None.

Only at night or while away, and only when nothing asked for it (no access
grant, unlock, command or button press just before, see detect/evidence.py).
At night, someone nearby (motion or a person) explains it; while away, an
opening is always worth a look.
"""

from __future__ import annotations

from ..const import PROFILE_AWAY, PROFILE_NIGHT
from ..kinds import is_opening
from .moment import Moment


def detect(moment: Moment) -> str | None:
    """Opened with no request, at night with nobody nearby, or while away."""
    if not is_opening(moment.obs) or moment.evidence.explained:
        return None
    if not moment.evidence.presence and moment.profile in (PROFILE_NIGHT, PROFILE_AWAY):
        return "opened with no request and no one detected nearby"
    if moment.profile == PROFILE_AWAY:
        return "opened while everyone is away"
    return None
