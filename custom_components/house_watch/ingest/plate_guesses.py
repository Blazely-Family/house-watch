"""Ingest enricher: a misread of a known plate, going by the camera's own runner-up readings.

In:  a Change, its Observation, the House.
Out: obs.attrs["likely_plate"], set to a plate on the Known plates list,
     when the plate the camera settled on isn't known but one of its own
     runner-up readings is.

Some camera integrations (UniFi Protect, for one) send the readings they
weighed along with the one they picked, in a nested
`attributes.topKCandidate` list of `{"name": ..., "confidence": ...}`. A
household's own car is read many times a day, and now and then the camera
picks a wrong reading; the right one is nearly always among the runners-up.
Listing every misread by hand never ends, so the camera's own doubt is used
instead. The first known plate among the runners-up wins.
"""

from __future__ import annotations

from typing import Any

from ..house import House
from ..house.known_plates import norm_plate
from ..models import Observation
from .change import Change


def runners_up(attributes: Any) -> list[str]:
    """The camera's other readings of a plate, normalised, in the order it gave them."""
    nested = attributes.get("attributes") if isinstance(attributes, dict) else None
    guesses = nested.get("topKCandidate") if isinstance(nested, dict) else None
    if not isinstance(guesses, list):
        return []
    names = [norm_plate(guess.get("name", "")) for guess in guesses if isinstance(guess, dict)]
    return [name for name in names if name]


def enrich(change: Change, obs: Observation, house: House) -> None:
    """Name the known plate this is most likely a misread of."""
    plate = obs.attrs.get("license_plate")
    if not plate or not change.is_event:
        return
    known = house.known_plates()
    if norm_plate(plate) in known:
        return
    likely = next((guess for guess in runners_up(dict(change.new.attributes)) if guess in known), None)
    if likely:
        obs.attrs["likely_plate"] = likely
