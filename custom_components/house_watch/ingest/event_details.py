"""Ingest enricher: keep the useful details of an event.

In:  a Change, its Observation, the House.  Out: obs.attrs updated.

Event entities (access control, doorbells, camera detections) carry their
meaning in attributes: what kind of event, whether access was granted, who,
which plate, how confident. Only these are kept, so prompts stay short.
"""

from __future__ import annotations

from ..house import House
from ..models import Observation
from .change import Change

KEPT_EVENT_ATTRS = (
    "event_type",
    "result",
    "authentication",
    "license_plate",
    "confidence",
    "actor",
)


def enrich(change: Change, obs: Observation, house: House) -> None:
    """Copy the kept event attributes that have a value."""
    if not change.is_event:
        return
    attrs = change.new.attributes
    for key in KEPT_EVENT_ATTRS:
        if key in attrs and attrs[key] not in (None, ""):
            obs.attrs[key] = attrs[key]
