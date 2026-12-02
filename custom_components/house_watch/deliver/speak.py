"""Deliver stage output: say a message out loud.

In:  the message and, optionally, which speakers.
Out: an announcement (nothing returned; failures are logged, never raised).

With an announcement script, the script gets `message` and, when specific
panels were chosen, `speakers`. A script that ignores `speakers` simply
announces everywhere. Without a script, House Watch uses the TTS entity on
the chosen speakers (or all configured speakers).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from ..const import CONF_ANNOUNCE_SCRIPT, CONF_SPEAKERS, CONF_TTS_ENTITY

if TYPE_CHECKING:
    from ..house import House

_LOGGER = logging.getLogger(__name__)


async def speak(house: House, message: str, speakers: list[str] | None = None) -> None:
    """Announce a message through the script, or TTS on the speakers."""
    script = house.options.get(CONF_ANNOUNCE_SCRIPT)
    try:
        if script:
            data: dict[str, Any] = {"message": message}
            if speakers:
                data["speakers"] = speakers
            await house.hass.services.async_call("script", script.split(".", 1)[1], data, blocking=False)
            return
        tts = house.options.get(CONF_TTS_ENTITY)
        targets = speakers or house.options.get(CONF_SPEAKERS) or []
        if tts and targets:
            await house.hass.services.async_call(
                "tts",
                "speak",
                {"media_player_entity_id": targets, "message": message},
                target={"entity_id": tts},
                blocking=False,
            )
    except Exception as err:  # noqa: BLE001 - a failed announcement must not stop delivery
        _LOGGER.warning("House Watch could not speak: %s", err)
