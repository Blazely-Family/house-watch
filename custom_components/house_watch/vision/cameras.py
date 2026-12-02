"""Vision node: decide which allowed cameras to look through for some candidates.

In:  a batch of candidates, the house, and whether the LLM is ready.
Out: up to three (camera entity id, "person" | "vehicle") pairs.

* wants_vision: does this observation call for a look, and of what kind?
  Vehicles any time; people only at night or while away; never animals.
* looks_for: for each candidate that wants a look, the allowed camera on the
  same device, else in the same area. One look per camera per batch, and a
  person look wins over a vehicle look on the same camera.

Only cameras listed in Configure are ever used; never indoor or bedroom ones.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..const import CONF_CAMERAS, PROFILE_AWAY, PROFILE_NIGHT
from ..models import Candidate, Observation

if TYPE_CHECKING:
    from ..house import House

VEHICLE_WORDS = ("vehicle", "car", "plate", "licen")
ANIMAL_WORDS = ("animal", "pet", "dog", "cat")
MAX_LOOKS = 3


def wants_vision(obs: Observation) -> str | None:
    """What kind of look this observation calls for, if any."""
    text = f"{obs.entity_id} {obs.name} {obs.new} {obs.attrs.get('event_type', '')}".lower()
    vehicle = obs.attrs.get("license_plate") or any(w in text for w in VEHICLE_WORDS)
    if vehicle and (obs.new == "on" or obs.domain == "event"):
        return "vehicle"
    if any(w in text for w in ANIMAL_WORDS):
        return None
    if (
        obs.domain == "binary_sensor"
        and obs.new == "on"
        and ("person" in text or obs.device_class in ("occupancy", "motion"))
    ):
        return "person"
    if obs.domain == "event" and "person" in text:
        return "person"
    return None


def allowed_cameras(house: House) -> dict[str, tuple[str | None, str | None]]:
    """Allowed cameras -> (device_id, area_id)."""
    out: dict[str, tuple[str | None, str | None]] = {}
    for cam in house.options.get(CONF_CAMERAS) or []:
        st = house.hass.states.get(cam)
        if st is None:
            continue
        info = house.info(cam, st)
        out[cam] = (info.device_id, info.area_id)
    return out


def looks_for(candidates: list[Candidate], house: House, llm_ready: bool) -> list[tuple[str, str]]:
    """Which allowed cameras to look through for these candidates, and for what."""
    if not house.settings.switches["vision"] or not llm_ready:
        return []
    cams = allowed_cameras(house)
    if not cams:
        return []
    profile = house.profile
    looks: dict[str, str] = {}
    for cand in candidates:
        obs = cand.obs
        kind = wants_vision(obs)
        if kind is None or (kind == "person" and profile not in (PROFILE_NIGHT, PROFILE_AWAY)):
            continue
        match = [c for c, (dev, _a) in cams.items() if dev and dev == obs.device_id]
        if not match:
            match = [c for c, (_d, area) in cams.items() if area and area == obs.area_id]
        for cam in match[:1]:
            if cam not in looks or kind == "person":
                looks[cam] = kind
    return list(looks.items())[:MAX_LOOKS]
