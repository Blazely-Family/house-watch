"""Detector: a number plate that isn't known and isn't a regular.

In:  a Moment.  Out: a reason, or None.  Also remembers the sighting.

A plate is news when all of these hold:

* it isn't on the Known plates list (listed misreads included), and the
  camera's own runner-up readings don't include a plate that is
  (ingest/plate_guesses.py);
* it isn't the same visit: sightings within 15 minutes of the last one count once;
* it hasn't been seen on three or more earlier days (regular visitors stop
  being news on their own).

Every sighting is remembered (memory.plates, memory.plate_seen), flagged or
not. A likely misread of a known plate is remembered as that plate, so
misreads don't pile up as vehicles of their own.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.util import dt as dt_util

from ..house.known_plates import norm_plate
from .moment import Moment

if TYPE_CHECKING:
    from ..house import House
    from ..memory import Memory

PLATE_VISIT_SECONDS = 15 * 60
PLATE_MEMORY = 60  # sightings kept per plate
FAMILIAR_PLATE_DAYS = 3


class UnknownPlate:
    """Remembers plates and flags unfamiliar ones."""

    def __init__(self, house: House, memory: Memory) -> None:
        """Wire to the Known plates option and the sighting memory."""
        self.house = house
        self.memory = memory

    def __call__(self, moment: Moment) -> str | None:
        """Remember the sighting; flag it when the plate is unfamiliar."""
        plate = moment.obs.attrs.get("likely_plate") or moment.obs.attrs.get("license_plate")
        if not plate:
            return None
        norm = norm_plate(plate)
        known = self.house.known_plates()
        self.memory.plates[norm] = self.memory.plates.get(norm, 0) + 1
        times = self.memory.plate_seen.get(norm, [])
        this_visit = bool(times) and moment.obs.ts - times[-1] < PLATE_VISIT_SECONDS
        days = {dt_util.as_local(dt_util.utc_from_timestamp(t)).date() for t in times}
        self.memory.plate_seen[norm] = [*times, moment.obs.ts][-PLATE_MEMORY:]
        if norm not in known and not this_visit and len(days) < FAMILIAR_PLATE_DAYS:
            return f"vehicle plate not on the known list (seen on {len(days)} earlier days)"
        return None
