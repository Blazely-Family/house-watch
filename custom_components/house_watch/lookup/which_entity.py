"""Lookup node: which entity does the model mean?

In:  the house and some text: an entity id, or a name as people say it.
Out: the entity id, or a dict with an error (and suggestions when the name
     fits several), which the tool hands straight back to the model.

Only entities House Watch watches can be looked up: the watched domains,
not ignored, plus meters picked in Configure. People are left out, so chat
can't be used to track where someone has been; event entities are left out
of single-entity history because their state is only a timestamp.

A name often fits an appliance's relay or plug rather than its meter (the
switch is "Water heater", the meter "Water heater power"). When everything
the name fits sits on one device, and exactly one meter picked in Configure
belongs to that appliance, the meter is what was meant: it is the entity
House Watch has learned starts, stops and run lengths for. A meter belongs
to the appliance when it is on the same device, or on a device that hangs
off it (some meters put each channel on its own sub-device) and its own
name fits what was asked for.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.core import State

from ..const import NUMERIC_DEVICE_CLASSES, WATCHED_DOMAINS

if TYPE_CHECKING:
    from ..house import House

NO_HISTORY_DOMAINS = {"person", "event"}
MAX_SUGGESTIONS = 8


def can_look_up(house: House, st: State, *, events: bool = False) -> bool:
    """True when House Watch watches this entity (and so may read its history)."""
    if house.power_role(st.entity_id):
        return True
    if st.domain not in WATCHED_DOMAINS or st.domain == "person" or (st.domain == "event" and not events):
        return False
    info = house.info(st.entity_id, st)
    if info.excluded:
        return False
    return st.domain != "sensor" or info.device_class in NUMERIC_DEVICE_CLASSES


def watched_entities(house: House, *, events: bool = False) -> list[State]:
    """Every entity that may be looked up."""
    return [st for st in house.hass.states.async_all() if can_look_up(house, st, events=events)]


def picked_meter_meant(house: House, want: str, matches: list[State], watched: list[State]) -> str | None:
    """The one picked meter on the appliance every match sits on, or None."""
    devices = {house.info(s.entity_id, s).device_id for s in matches}
    if len(devices) != 1 or None in devices:
        return None
    device = devices.pop()
    meters = []
    for s in watched:
        if not house.power_role(s.entity_id):
            continue
        info = house.info(s.entity_id, s)
        on_it = info.device_id == device
        under_it = info.parent_device_id == device and want in s.name.lower()
        if on_it or under_it:
            meters.append(s.entity_id)
    return meters[0] if len(meters) == 1 else None


def which_entity(house: House, text: str) -> str | dict[str, Any]:
    """The entity id for an id or a name, or an error dict."""
    want = " ".join(str(text).split()).lower()
    if not want:
        return {"error": "Say which sensor or device, by name or entity id."}
    st = house.hass.states.get(want) if "." in want else None
    if st is not None:
        if can_look_up(house, st):
            return st.entity_id
        return {"error": f"House Watch doesn't watch {st.entity_id}, so it can't look it up."}
    watched = watched_entities(house)
    exact = [s for s in watched if s.name.lower() == want]
    matches = exact or [s for s in watched if want in s.name.lower()]
    if not matches:
        return {"error": f"Nothing House Watch watches is called '{text}'."}
    meter = picked_meter_meant(house, want, matches, watched)
    if meter is not None:
        return meter
    if len(matches) == 1:
        return matches[0].entity_id
    matches.sort(key=lambda s: not house.power_role(s.entity_id))  # picked meters first: the likeliest meaning
    return {
        "error": f"'{text}' fits more than one thing. Ask again with one of these entity ids.",
        "did_you_mean": [{"entity_id": s.entity_id, "name": s.name} for s in matches[:MAX_SUGGESTIONS]],
    }
