"""Buttons: acknowledge and feedback on the latest finding."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HouseWatchConfigEntry
from .entity import HouseWatchEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: HouseWatchConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add feedback buttons."""
    w = entry.runtime_data
    async_add_entities(
        [
            AcknowledgeButton(w),
            FeedbackButton(w, "useful"),
            FeedbackButton(w, "not_useful"),
            FeedbackButton(w, "never"),
        ]
    )


class AcknowledgeButton(HouseWatchEntity, ButtonEntity):
    """Got it: stop escalating the latest alert."""

    def __init__(self, watcher) -> None:
        super().__init__(watcher, "acknowledge")

    async def async_press(self) -> None:
        self.watcher.acknowledge(None)


class FeedbackButton(HouseWatchEntity, ButtonEntity):
    """Mark the latest finding."""

    def __init__(self, watcher, verdict: str) -> None:
        super().__init__(watcher, f"feedback_{verdict}")
        self._verdict = verdict

    async def async_press(self) -> None:
        self.watcher.feedback(None, self._verdict)
