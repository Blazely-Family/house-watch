"""Deliver stage node: pick which phones get a push.

In:  the configured notify services with their owners, the profile, the
     severity, the people who caused the event, and whether this is an escalation.
Out: a list of notify service names, and the reason in words.

Phones are matched to people through each person's mobile app device
trackers, so nothing has to be typed twice. choose_phones is pure.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import slugify

from ..const import CONF_NOTIFY_SERVICES, PROFILE_AWAY, SEVERITY_ALERT

if TYPE_CHECKING:
    from ..house import House


@dataclass(slots=True, frozen=True)
class Phone:
    """A phone to push to, optionally tied to a person."""

    service: str
    person: str | None = None


def phone_owners(house: House) -> dict[str, str]:
    """mobile_app notify service -> person entity, from each person's trackers."""
    ent_reg = er.async_get(house.hass)
    dev_reg = dr.async_get(house.hass)
    owners: dict[str, str] = {}
    for st in house.hass.states.async_all("person"):
        for tracker in st.attributes.get("device_trackers") or []:
            entry = ent_reg.async_get(tracker)
            if entry is None or entry.device_id is None or entry.platform != "mobile_app":
                continue
            device = dev_reg.async_get(entry.device_id)
            if device is None:
                continue
            for name in (device.name, device.name_by_user):
                if name:
                    owners[f"mobile_app_{slugify(name)}"] = st.entity_id
    return owners


def phones_from_settings(house: House) -> list[Phone]:
    """The configured notify services, each tied to its owner where known."""
    owners = phone_owners(house)
    return [
        Phone(service=svc.removeprefix("notify."), person=owners.get(svc.removeprefix("notify.")))
        for svc in house.options.get(CONF_NOTIFY_SERVICES) or []
    ]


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
