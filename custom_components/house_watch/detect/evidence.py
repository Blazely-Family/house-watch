"""Detect stage helper: gather the evidence around one observation.

In:  the observation, the recent timeline, and how far back to look.
Out: an Evidence record listing what happened just before on the same
     device or in the same area: requests (someone asked for it) and
     presence (someone was there).

Detectors use it to tell "the gate opened because someone badged in" from
"the gate opened by itself". No Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Iterable

from ..kinds import is_presence, is_request
from ..models import Evidence, Observation


def gather(
    obs: Observation,
    timeline: Iterable[Observation],
    window_s: float,
    linked: Iterable[str] = (),
) -> Evidence:
    """Collect evidence from the timeline within window_s before obs.

    Related means same device, same area, or explicitly linked entities.
    """
    linked_set = set(linked)
    ev = Evidence()
    start = obs.ts - window_s
    for other in timeline:
        if other is obs or other.entity_id == obs.entity_id:
            continue
        if other.ts < start or other.ts > obs.ts + 1:
            continue
        same_device = obs.device_id is not None and other.device_id == obs.device_id
        same_area = obs.area_id is not None and other.area_id == obs.area_id
        if not (same_device or same_area or other.entity_id in linked_set):
            continue
        ev.related.append(other)
        if is_request(other):
            ev.requests.append(other)
        elif is_presence(other):
            ev.presence.append(other)
    return ev
