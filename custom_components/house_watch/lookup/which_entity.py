"""Lookup node: which entity does the model mean?

In:  the house and some text: an entity id, or a name as people say it.
Out: the entity id, or a dict with an error (and suggestions when the name
     fits several), which the tool hands straight back to the model.

Only entities House Watch watches can be looked up: the watched domains,
not ignored, plus meters picked in Configure. People are left out, so chat
can't be used to track where someone has been; event entities are left out
of single-entity history because their state is only a timestamp.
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
    if len(matches) == 1:
        return matches[0].entity_id
    if not matches:
        return {"error": f"Nothing House Watch watches is called '{text}'."}
    return {
        "error": f"'{text}' fits more than one thing. Ask again with one of these entity ids.",
        "did_you_mean": [{"entity_id": s.entity_id, "name": s.name} for s in matches[:MAX_SUGGESTIONS]],
    }
