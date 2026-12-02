"""Deliver stage node: pick which speakers (wall panels) say an alert.

In:  the configured speakers with their areas, where motion was seen last,
     the profile, and whether this is an escalation.
Out: a list of media player ids, and the reason in words.

choose_panels is pure and has no Home Assistant imports, so the rule can be
read and tested on its own. panels_from_settings turns the options into Panels.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..const import CONF_QUIET_AREAS, CONF_SPEAKERS, PROFILE_AWAY, PROFILE_NIGHT

if TYPE_CHECKING:
    from ..house import House

# Motion older than this doesn't say where anyone is any more.
MOTION_FRESH_SECONDS = 10 * 60


@dataclass(slots=True, frozen=True)
class Panel:
    """A speaker that announcements can go to."""

    entity_id: str
    area_id: str | None
    sleeping: bool = False  # in a quiet area (a bedroom): quiet unless escalated


def panels_from_settings(house: House) -> list[Panel]:
    """The configured speakers, with their areas and whether each is in a quiet area."""
    quiet = set(house.options.get(CONF_QUIET_AREAS) or [])
    out = []
    for ent in house.options.get(CONF_SPEAKERS) or []:
        st = house.hass.states.get(ent)
        area = house.info(ent, st).area_id if st is not None else None
        out.append(Panel(entity_id=ent, area_id=area, sleeping=area in quiet))
    return out


def choose_panels(
    panels: list[Panel],
    *,
    last_motion: dict[str, float],
    now: float,
    profile: str,
    escalated: bool,
) -> tuple[list[str], str]:
    """Pick the panels for a spoken alert.

    * Away: none.
    * First attempt by day: the panel(s) in the area with the most recent
      motion; failing that, every panel not in a quiet area.
    * First attempt at night: every panel not in a quiet area (people may be
      anywhere, and bedrooms stay quiet).
    * Escalation: every panel, quiet areas included.
    """
    if profile == PROFILE_AWAY or not panels:
        return [], "no panels (away)" if profile == PROFILE_AWAY else "no panels configured"
    if escalated:
        return [p.entity_id for p in panels], "escalated: every panel"
    awake = [p for p in panels if not p.sleeping] or panels
    if profile == PROFILE_NIGHT:
        return [p.entity_id for p in awake], "night: every panel outside bedrooms"
    fresh = {a: ts for a, ts in last_motion.items() if now - ts <= MOTION_FRESH_SECONDS}
    by_area = {p.area_id for p in awake if p.area_id}
    for area, _ts in sorted(fresh.items(), key=lambda kv: kv[1], reverse=True):
        if area in by_area:
            return [p.entity_id for p in awake if p.area_id == area], "where motion was seen last"
    return [p.entity_id for p in awake], "no recent motion near a panel: every panel outside bedrooms"
