"""Smart routing: which panels and which phones. No Home Assistant imports.

The watcher hands in plain facts (panels with their areas, where motion was
seen last, who caused an event) and gets back targets. Keeping this pure
means the rules can be read and tested on their own.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .const import PROFILE_AWAY, PROFILE_NIGHT, SEVERITY_ALERT

# Motion older than this doesn't say where anyone is any more.
MOTION_FRESH_SECONDS = 10 * 60


@dataclass(slots=True, frozen=True)
class Panel:
    """A speaker that announcements can go to."""

    entity_id: str
    area_id: str | None
    floor_id: str | None = None
    sleeping: bool = False  # in a bedroom: quiet unless escalated at night


@dataclass(slots=True, frozen=True)
class Phone:
    """A phone to push to, optionally tied to a person."""

    service: str
    person: str | None = None


@dataclass(slots=True)
class Targets:
    """Where one delivery goes."""

    panels: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    why: list[str] = field(default_factory=list)


def _awake(panels: list[Panel]) -> list[Panel]:
    return [p for p in panels if not p.sleeping]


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
      motion; failing that, the same floor; failing that, every panel not in
      a bedroom.
    * First attempt at night: every panel not in a bedroom (people may be
      anywhere, and bedrooms stay quiet).
    * Escalation: every panel, bedrooms included.
    """
    if profile == PROFILE_AWAY or not panels:
        return [], "no panels (away)" if profile == PROFILE_AWAY else "no panels configured"
    if escalated:
        return [p.entity_id for p in panels], "escalated: every panel"
    awake = _awake(panels) or panels
    if profile == PROFILE_NIGHT:
        return [p.entity_id for p in awake], "night: every panel outside bedrooms"
    fresh = {a: ts for a, ts in last_motion.items() if now - ts <= MOTION_FRESH_SECONDS}
    by_area = {p.area_id for p in awake if p.area_id}
    for area, _ts in sorted(fresh.items(), key=lambda kv: kv[1], reverse=True):
        if area in by_area:
            return [p.entity_id for p in awake if p.area_id == area], "where motion was seen last"
    return [p.entity_id for p in awake], "no recent motion near a panel: every panel outside bedrooms"


def choose_phones(
    phones: list[Phone],
    *,
    profile: str,
    severity: str,
    actor_people: set[str],
    escalated: bool,
) -> tuple[list[str], str]:
    """Pick phones.

    When the event was caused by a known person (an access grant, say), tell
    them first and only widen it if nobody acknowledges. Away or escalated,
    everyone hears about it.
    """
    if not phones:
        return [], "no phones configured"
    everyone = [p.service for p in phones]
    if escalated or profile == PROFILE_AWAY:
        return everyone, "everyone" if escalated else "away: everyone"
    mine = [p.service for p in phones if p.person and p.person in actor_people]
    if mine and severity == SEVERITY_ALERT:
        return mine, "the person who caused it"
    return everyone, "everyone"


def needs_escalation(
    severity: str,
    profile: str,
    *,
    first_panels: list[str],
    all_panels: list[str],
    first_phones: list[str],
    all_phones: list[str],
) -> bool:
    """True when an unacknowledged alert has somewhere wider to go."""
    if severity != SEVERITY_ALERT:
        return False
    if profile != PROFILE_AWAY and set(all_panels) - set(first_panels):
        return True
    return bool(set(all_phones) - set(first_phones))
