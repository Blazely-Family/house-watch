"""Ingest enricher: the colour a camera detected.

In:  a Change, its Observation, the House.  Out: obs.attrs["colour"] when known.

Some camera integrations (UniFi Protect, for one) put the detected vehicle
colour in a nested `attributes.color.val` on the detection event.
"""

from __future__ import annotations

from ..house import House
from ..models import Observation
from .change import Change


def enrich(change: Change, obs: Observation, house: House) -> None:
    """Add the detected colour, if the event has one."""
    if not change.is_event:
        return
    colour = (change.new.attributes.get("attributes") or {}).get("color", {})
    if isinstance(colour, dict) and colour.get("val"):
        obs.attrs["colour"] = colour["val"]
