"""Ingest enricher: whose car a detected number plate belongs to.

In:  a Change, its Observation, the House.
Out: when the plate is on the Known plates list (itself, a listed misread of
     it, or the likely plate from ingest/plate_guesses.py):
     obs.attrs["vehicle_of"] with the name it was given, or
     obs.attrs["known_vehicle"] = "yes" when it has no name.

The model is told that a vehicle with either is one the owners know, and to
call it by its name instead of "unfamiliar car".
"""

from __future__ import annotations

from ..house import House
from ..house.known_plates import norm_plate
from ..models import Observation
from .change import Change


def enrich(change: Change, obs: Observation, house: House) -> None:
    """Mark a known vehicle, by name when it has one."""
    plate = obs.attrs.get("likely_plate") or obs.attrs.get("license_plate")
    if not plate:
        return
    owner = house.known_plates().get(norm_plate(plate))
    if owner:
        obs.attrs["vehicle_of"] = owner
    elif owner is not None:
        obs.attrs["known_vehicle"] = "yes"
