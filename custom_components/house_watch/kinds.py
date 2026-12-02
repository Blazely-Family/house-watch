"""What kind of thing an observation is: an opening, presence, or a request.

These three questions are asked all over House Watch (detectors, evidence,
routing, batching), so they live here once. Each takes an Observation and
returns True or False. They look at shapes (domain, device class, state),
never at names, so they work for any house. No Home Assistant imports.
"""

from __future__ import annotations

from .const import OPENING_DEVICE_CLASSES, PRESENCE_DEVICE_CLASSES
from .models import Observation

_OPEN_STATES = {"on", "open", "opening"}
_ACCESS_GRANTED = {"access", "granted", "success", "unlocked"}
_LOCK_OPEN = {"unlocked", "unlocking", "open", "opening"}


def is_opening(obs: Observation) -> bool:
    """True when the observation is a door, gate, window or similar opening."""
    if obs.new not in _OPEN_STATES:
        return False
    if obs.domain == "cover":
        return obs.device_class in OPENING_DEVICE_CLASSES or obs.device_class is None
    return obs.domain == "binary_sensor" and obs.device_class in OPENING_DEVICE_CLASSES


def is_presence(obs: Observation) -> bool:
    """True for motion, occupancy or person detection turning on."""
    if obs.new != "on" or obs.domain != "binary_sensor":
        return False
    if obs.device_class in PRESENCE_DEVICE_CLASSES:
        return True
    return "person" in obs.entity_id


def is_request(obs: Observation) -> bool:
    """True when the observation is something asking for an opening.

    Generic: an access-control event that granted entry, a lock unlocking,
    a cover being commanded open, or a button press. The integrations that
    produce these differ, so this looks at shapes, not names.
    """
    if obs.domain == "event":
        result = str(obs.attrs.get("result", "")).lower()
        auth = str(obs.attrs.get("authentication", "")).lower()
        if auth.endswith("_close"):
            return False
        if result in _ACCESS_GRANTED:
            return True
        etype = str(obs.attrs.get("event_type", "")).lower()
        return any(word in etype for word in ("access", "unlock", "entry", "press"))
    if obs.domain == "lock":
        return obs.new in _LOCK_OPEN
    if obs.domain == "cover":
        return obs.new in {"opening", "open"} and obs.old not in {"opening", "open"}
    return obs.domain in {"button", "input_button", "script"}
