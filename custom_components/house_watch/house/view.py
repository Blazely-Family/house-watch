"""A read-only view of the house right now.

Every node that needs to know something about Home Assistant asks this
object: the options, the live settings, an entity's name and area, who's
home, whether it's dark, the Home / Night / Away profile. Nodes read
through it; they never change Home Assistant through it.
"""

from __future__ import annotations

from time import monotonic
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import area_registry as ar

from ..const import (
    CONF_ALARM_PANEL,
    CONF_DARK_ENTITY,
    CONF_IGNORE_LABEL,
    CONF_KNOWN_PLATES,
    CONF_LAYOUT,
    CONF_PERSONS,
    DEFAULT_IGNORE_LABEL,
    PRESENCE_DEVICE_CLASSES,
)
from ..layout.match import Plan, make_plan
from ..layout.read_layout import read_layout
from ..models import EntityInfo
from ..power.roles import is_plug, role_of
from .entity_info import look_up
from .guard import guard_line, lived_in
from .known_plates import parse_known_plates
from .profile import effective_profile
from .settings import Settings

_LAYOUT_DOMAINS = ("binary_sensor", "cover")
_PLAN_RETRY = 60  # seconds
_OPEN_STATES = {"on", "open", "opening"}


class House:
    """What the house looks like right now, from House Watch's point of view."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, settings: Settings) -> None:
        """Wrap Home Assistant, this entry's options and the live settings."""
        self.hass = hass
        self.entry = entry
        self.settings = settings
        self._info_cache: dict[str, EntityInfo] = {}
        self._plan: Plan | None = None
        self._plan_at = 0.0
        self._motion_in: dict[str, tuple[bool | None, float]] = {}

    @property
    def options(self) -> dict[str, Any]:
        """The options set in Configure."""
        return dict(self.entry.options)

    # ---- states -------------------------------------------------------------

    def state(self, entity_id: str | None) -> str | None:
        """An entity's state, or None when it doesn't exist."""
        if not entity_id:
            return None
        st = self.hass.states.get(entity_id)
        return st.state if st else None

    def number(self, entity_id: str | None) -> tuple[float, str] | None:
        """(value, unit) of a numeric entity, or None."""
        st = self.hass.states.get(entity_id or "")
        if st is None:
            return None
        try:
            return float(st.state), str(st.attributes.get("unit_of_measurement") or "")
        except ValueError:
            return None

    # ---- entities -------------------------------------------------------------

    def info(self, entity_id: str, state: State) -> EntityInfo:
        """Name, area, device and ignore flag for an entity (cached until the registry changes)."""
        cached = self._info_cache.get(entity_id)
        if cached is None:
            label = self.options.get(CONF_IGNORE_LABEL, DEFAULT_IGNORE_LABEL)
            cached = self._info_cache[entity_id] = look_up(self.hass, entity_id, state, label)
        return cached

    def power_role(self, entity_id: str) -> str | None:
        """What a meter picked in Configure is for: load, supply, voltage, or None."""
        return role_of(self.entry.options, entity_id)

    def is_plug(self, entity_id: str) -> bool:
        """True when this meter was picked in Configure as a plug's own meter."""
        return is_plug(self.entry.options, entity_id)

    def forget(self, entity_id: str) -> None:
        """Drop a cached lookup after the entity registry changes."""
        self._info_cache.pop(entity_id, None)
        self._plan = None  # a renamed door may now match (or stop matching) the layout
        self._motion_in.clear()

    # ---- layout ---------------------------------------------------------------

    @property
    def plan(self) -> Plan:
        """The layout from Configure, tied to this house's door, window and cover entities.

        Kept until the entity registry changes. While a sensor named in the
        layout has no entity yet (Home Assistant still starting), it is built
        again once a minute.
        """
        waiting = self._plan is not None and self._plan.missing and monotonic() - self._plan_at > _PLAN_RETRY
        if self._plan is None or waiting:
            things = [(st.entity_id, st.name) for st in self.hass.states.async_all(_LAYOUT_DOMAINS)]
            self._plan = make_plan(read_layout(str(self.options.get(CONF_LAYOUT, ""))), things)
            self._plan_at = monotonic()
        return self._plan

    def has_motion_sensor(self, place: str) -> bool | None:
        """Whether the room of this name has a motion sensor House Watch watches. None when no room has the name.

        The name is matched to a Home Assistant area with case and spacing
        ignored. A yes is kept until the entity registry changes; anything
        else is looked up again after a minute, as sensors may still be
        loading.
        """
        key = " ".join(place.lower().split())
        known = self._motion_in.get(key)
        if known is not None and (known[0] or monotonic() - known[1] < _PLAN_RETRY):
            return known[0]
        areas = {" ".join(area.name.lower().split()) for area in ar.async_get(self.hass).async_list_areas()}
        found: bool | None = None
        if key in areas:
            found = False
            for st in self.hass.states.async_all("binary_sensor"):
                if st.attributes.get("device_class") not in PRESENCE_DEVICE_CLASSES:
                    continue
                info = self.info(st.entity_id, st)
                if not info.excluded and " ".join((info.area_name or "").lower().split()) == key:
                    found = True
                    break
        self._motion_in[key] = (found, monotonic())
        return found

    def is_open(self, entity_id: str) -> bool:
        """True when a door, window or cover is open right now."""
        return self.state(entity_id) in _OPEN_STATES

    def known_plates(self) -> dict[str, str]:
        """Known plates, each mapped to whose vehicle it is ('' when unnamed)."""
        return parse_known_plates(str(self.options.get(CONF_KNOWN_PLATES, "")))

    # ---- people and time of day ------------------------------------------------

    def person_ids(self) -> list[str]:
        """The people to consider: the configured ones, else every person."""
        return self.options.get(CONF_PERSONS) or [s.entity_id for s in self.hass.states.async_all("person")]

    def person_states(self) -> list[str]:
        """Each considered person's state (home, not_home, a zone, unknown)."""
        return [self.state(p) or STATE_UNKNOWN for p in self.person_ids()]

    @property
    def anyone_home(self) -> bool:
        """True unless every known person is away."""
        known = [s for s in self.person_states() if s not in (STATE_UNKNOWN, STATE_UNAVAILABLE)]
        return not known or any(s == "home" for s in known)

    def person_for_user(self, user_id: str) -> str | None:
        """The name of the person linked to a Home Assistant user."""
        for st in self.hass.states.async_all("person"):
            if st.attributes.get("user_id") == user_id:
                return st.name
        return None

    @property
    def dark(self) -> bool:
        """True when the configured darkness entity is on (else uses the sun)."""
        ent = self.options.get(CONF_DARK_ENTITY)
        if ent:
            return self.state(ent) == "on"
        return self.state("sun.sun") == "below_horizon"

    @property
    def alarm(self) -> str | None:
        """The alarm panel's state, if one is configured."""
        return self.state(self.options.get(CONF_ALARM_PANEL))

    @property
    def guard(self) -> str:
        """Who is in and whether the alarm is set, in words: "someone is home, no alarm is armed"."""
        return guard_line(self.anyone_home, self.alarm)

    @property
    def lived_in(self) -> bool:
        """True when someone is home and no alarm is armed."""
        return lived_in(self.anyone_home, self.alarm)

    @property
    def profile(self) -> str:
        """Effective Home / Night / Away profile."""
        return effective_profile(self.settings.profile_override, self.alarm, self.person_states(), self.dark)
