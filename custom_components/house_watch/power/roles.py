"""Power helper: what a meter picked in Configure is for.

In:  the options and an entity id.
Out: "load" (an appliance's own meter), "supply" (a whole-house or
     per-phase meter), "voltage", or None when the entity wasn't picked.

A picked meter is always watched for that job, even if it also carries the
ignore label, and it skips the "unusual value for this hour" detector.

is_plug answers a separate question: was this meter picked as a plug's own
meter? That isn't a role, because a plug can also be an appliance meter (a
fridge on a smart plug), and one that isn't is still judged by value.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..const import (
    CONF_LOAD_SENSORS,
    CONF_PLUG_SENSORS,
    CONF_SUPPLY_SENSORS,
    CONF_VOLTAGE_SENSORS,
    ROLE_LOAD,
    ROLE_SUPPLY,
    ROLE_VOLTAGE,
)

_ROLE_OPTIONS = (
    (ROLE_LOAD, CONF_LOAD_SENSORS),
    (ROLE_SUPPLY, CONF_SUPPLY_SENSORS),
    (ROLE_VOLTAGE, CONF_VOLTAGE_SENSORS),
)


def role_of(options: Mapping[str, Any], entity_id: str) -> str | None:
    """The role this entity was given in Configure, or None."""
    for role, key in _ROLE_OPTIONS:
        if entity_id in (options.get(key) or ()):
            return role
    return None


def is_plug(options: Mapping[str, Any], entity_id: str) -> bool:
    """True when this meter was picked in Configure as a plug's own meter."""
    return entity_id in (options.get(CONF_PLUG_SENSORS) or ())
