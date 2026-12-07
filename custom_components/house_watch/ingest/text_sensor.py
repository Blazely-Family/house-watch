"""Ingest gate: of all sensors, only numeric ones are watched.

In:  a Change.  Out: a reason to drop it, or None.

Text sensors (last notification, firmware version, a forecast summary)
change constantly and say nothing about the house. Numeric sensors with a
known device class (temperature, power, humidity...) are judged by value.
A meter picked in Configure (power/roles.py) is always let through.
"""

from __future__ import annotations

from ..const import NUMERIC_DEVICE_CLASSES
from ..house import House
from .change import Change


def check(change: Change, house: House) -> str | None:
    """Drop sensors that aren't numeric measurements."""
    if house.power_role(change.entity_id) or house.is_plug(change.entity_id):
        return None
    if (
        change.domain == "sensor"
        and house.info(change.entity_id, change.new).device_class not in NUMERIC_DEVICE_CLASSES
    ):
        return "not a numeric sensor"
    return None
