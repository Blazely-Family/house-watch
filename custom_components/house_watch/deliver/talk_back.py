"""Deliver stage output: say one fixed line through an outdoor camera's speaker.

In:  a delivered finding and what the cameras saw.
Out: a TTS line on the camera's own speaker, noted in finding.delivery.

Only for a real (not shadow) alert, at night or while away, with a person in
view, when Talk back is switched on. At most once per camera per visit
(15 minutes). Only the clothing is filled in; the line is fixed and
configurable, never written by the model.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from homeassistant.helpers import entity_registry as er

from ..const import CONF_TALKBACK_MESSAGE, CONF_TTS_ENTITY, PROFILE_AWAY, PROFILE_NIGHT, SEVERITY_ALERT
from ..models import Finding

if TYPE_CHECKING:
    from ..house import House

_LOGGER = logging.getLogger(__name__)

TALKBACK_GAP = 15 * 60
DEFAULT_TALKBACK = "Hello{to_you}. You're on camera, and the household has been told you're here."


def talkback_line(template: str, seen: dict[str, Any]) -> str:
    """A fixed, clean line for an outdoor speaker. Only the look is filled in."""
    look = seen.get("look") or ""
    to_you = f", you in the {look}" if look else ""
    try:
        return (template or DEFAULT_TALKBACK).format(to_you=to_you, look=look)
    except (KeyError, IndexError, ValueError):
        return DEFAULT_TALKBACK.format(to_you=to_you)


def speaker_for_camera(house: House, camera: str) -> str | None:
    """The media player on the same device as the camera, if it has one."""
    ent_reg = er.async_get(house.hass)
    entry = ent_reg.async_get(camera)
    if entry is None or entry.device_id is None:
        return None
    for other in er.async_entries_for_device(ent_reg, entry.device_id):
        if other.domain == "media_player" and not other.disabled_by:
            return other.entity_id
    return None


class TalkBack:
    """Remembers when each camera last spoke, so it speaks once per visit."""

    def __init__(self, house: House, notify: Callable[[], None]) -> None:
        """Nothing said yet."""
        self.house = house
        self.notify = notify
        self._last: dict[str, float] = {}

    async def __call__(self, finding: Finding, seen: list[dict[str, Any]]) -> None:
        """Night or away, a real alert, someone in view: one clean line, once per visit."""
        if not self.house.settings.switches["talk_back"] or finding.shadow or finding.severity != SEVERITY_ALERT:
            return
        if finding.profile not in (PROFILE_NIGHT, PROFILE_AWAY):
            return
        tts = self.house.options.get(CONF_TTS_ENTITY)
        if not tts:
            return
        now = time.time()
        for look in seen:
            cam = look["camera"]
            if not look.get("people") or now - self._last.get(cam, 0) < TALKBACK_GAP:
                continue
            speaker = speaker_for_camera(self.house, cam)
            if speaker is None:
                continue
            self._last[cam] = now
            line = talkback_line(self.house.options.get(CONF_TALKBACK_MESSAGE, ""), look)
            try:
                await self.house.hass.services.async_call(
                    "tts",
                    "speak",
                    {"media_player_entity_id": speaker, "message": line},
                    target={"entity_id": tts},
                    blocking=False,
                )
            except Exception as err:  # noqa: BLE001 - one speaker failing must not stop the others
                _LOGGER.warning("House Watch could not talk back on %s: %s", speaker, err)
                continue
            finding.delivery.setdefault("talk_back", []).append({"speaker": speaker, "said": line})
        self.notify()
