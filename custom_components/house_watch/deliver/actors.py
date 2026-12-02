"""Deliver stage node: who caused the thing a finding is about.

In:  the finding, the recent timeline, and the house (for person names).
Out: a set of person entity ids.

Looks at requests in the 10 minutes before the finding on the same entity,
device or area: an access-control actor ("actor") or the Home Assistant user
who pressed the button ("by"). Names are matched to people by full name, or
by first name.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from ..kinds import is_request
from ..models import Finding, Observation

if TYPE_CHECKING:
    from ..house import House

LOOK_BACK_SECONDS = 600


def actors(finding: Finding, timeline: Iterable[Observation], house: House) -> set[str]:
    """People who asked for whatever this finding is about, if known."""
    ids = set(finding.entity_ids)
    if not ids:
        return set()
    timeline = list(timeline)
    subjects = [o for o in timeline if o.entity_id in ids]
    devices = {o.device_id for o in subjects if o.device_id}
    areas = {o.area_id for o in subjects if o.area_id}
    names: set[str] = set()
    for o in timeline:
        if o.ts < finding.ts - LOOK_BACK_SECONDS or not is_request(o):
            continue
        if o.entity_id in ids or o.device_id in devices or o.area_id in areas:
            for key in ("by", "actor"):
                if o.attrs.get(key):
                    names.add(str(o.attrs[key]).strip().lower())
    people: set[str] = set()
    for st in house.hass.states.async_all("person"):
        full = st.name.strip().lower()
        first = full.split(" ")[0] if full else ""
        if any(n == full or (first and n.split(" ")[0] == first) for n in names):
            people.add(st.entity_id)
    return people
