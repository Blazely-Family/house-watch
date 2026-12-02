"""Ingest enricher: whose car a detected number plate belongs to.

In:  a Change, its Observation, the House.  Out: obs.attrs["vehicle_of"] when the
     plate (or a listed misread of it) is on the Known plates list with a name.

The model is told to call a vehicle with vehicle_of by that name instead of
"unfamiliar car".
"""

from __future__ import annotations

from ..house import House
from ..house.known_plates import norm_plate
from ..models import Observation
from .change import Change


def enrich(change: Change, obs: Observation, house: House) -> None:
    """Name the vehicle's owner when the plate is known and named."""
    plate = obs.attrs.get("license_plate")
    if not plate:
        return
    owner = house.known_plates().get(norm_plate(plate))
    if owner:
        obs.attrs["vehicle_of"] = owner
