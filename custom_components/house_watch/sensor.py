"""Sensors: profile, last finding, open advisories, health, guidance, last seen."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HouseWatchConfigEntry
from .const import PROFILES
from .entity import HouseWatchEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: HouseWatchConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add sensors."""
    w = entry.runtime_data
    async_add_entities(
        [
            ProfileSensor(w),
            LastFindingSensor(w),
            AdvisoriesSensor(w),
            HealthSensor(w),
            GuidanceSensor(w),
            LastSeenSensor(w),
        ]
    )


class ProfileSensor(HouseWatchEntity, SensorEntity):
    """Effective Home / Night / Away profile."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = PROFILES

    def __init__(self, watcher) -> None:
        super().__init__(watcher, "profile")

    @property
    def native_value(self) -> str:
        return self.watcher.profile

    @property
    def should_poll(self) -> bool:
        # Profile follows presence, alarm and darkness; a light poll keeps it fresh.
        return True


class LastFindingSensor(HouseWatchEntity, SensorEntity):
    """Headline of the latest finding, with its explanation as attributes."""

    def __init__(self, watcher) -> None:
        super().__init__(watcher, "last_finding")

    @property
    def native_value(self) -> str | None:
        f = self.watcher.last_finding
        return f.headline[:255] if f else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        f = self.watcher.last_finding
        if f is None:
            return None
        d = f.as_dict()
        d.pop("evidence", None)
        return d


class AdvisoriesSensor(HouseWatchEntity, SensorEntity):
    """Count of open advisories; the list is in attributes for cards."""

    _attr_native_unit_of_measurement = None

    def __init__(self, watcher) -> None:
        super().__init__(watcher, "open_advisories")

    @property
    def native_value(self) -> int:
        return len(self.watcher.open_advisories())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "items": [
                {
                    "id": f.id,
                    "severity": f.severity,
                    "headline": f.headline,
                    "entity_ids": f.entity_ids,
                    "ts": f.ts,
                    "dedupe_key": f.dedupe_key,
                }
                for f in reversed(self.watcher.open_advisories())
            ]
        }


class HealthSensor(HouseWatchEntity, SensorEntity):
    """ok / degraded / failed, with each check as an attribute."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["ok", "degraded", "failed"]

    def __init__(self, watcher) -> None:
        super().__init__(watcher, "health")

    @property
    def should_poll(self) -> bool:
        return True

    @property
    def native_value(self) -> str:
        return self.watcher.health()[0]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.watcher.health()[1]


class GuidanceSensor(HouseWatchEntity, SensorEntity):
    """How many standing instructions the household has given; the list is in attributes."""

    def __init__(self, watcher) -> None:
        super().__init__(watcher, "guidance")

    @property
    def native_value(self) -> int:
        return len(self.watcher.guidance)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"items": self.watcher.guidance}


class LastSeenSensor(HouseWatchEntity, SensorEntity):
    """The latest camera description, for cards and for checking vision speed."""

    def __init__(self, watcher) -> None:
        super().__init__(watcher, "last_seen")

    @property
    def native_value(self) -> str | None:
        seen = self.watcher.last_seen
        return seen["description"][:255] if seen else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return self.watcher.last_seen
