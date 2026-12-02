"""Vision node: look through one allowed camera and describe what's there.

In:  a camera entity id and the kind of look ("person" or "vehicle").
Out: a dict (description, people, look, vehicle, camera, camera_name,
     latency_s), or None when the model gave nothing usable.

Uses the early frame from the moment of detection when there is one
(vision/snapshot.py), else the camera's live image. The latest result is
kept as `last_seen` for the "last seen" sensor.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

from .prompt import validate_vision, vision_instructions, vision_structure
from .snapshot import Snapshots

if TYPE_CHECKING:
    from ..house import House
    from ..judge.ask import AskAI

VISION_TIMEOUT = 12


class Look:
    """Describes camera frames with the vision model."""

    def __init__(self, house: House, ask: AskAI, snapshots: Snapshots) -> None:
        """Wire to the LLM and the early frames."""
        self.house = house
        self.ask = ask
        self.snapshots = snapshots
        self.last_seen: dict[str, Any] | None = None

    async def __call__(self, camera: str, kind: str) -> dict[str, Any] | None:
        """One look through one camera."""
        st = self.house.hass.states.get(camera)
        name = st.name if st else camera
        started = time.monotonic()
        answer = await self.ask(
            "House Watch look",
            vision_instructions(kind, name, {"time": dt_util.now().strftime("%H:%M"), "dark": self.house.dark}),
            struct=vision_structure(),
            attachments=[{"media_content_id": self.snapshots.media_for(camera), "media_content_type": "image/jpeg"}],
            timeout=VISION_TIMEOUT,
        )
        seen = validate_vision(answer)
        if seen is None:
            return None
        seen |= {"camera": camera, "camera_name": name, "latency_s": round(time.monotonic() - started, 2)}
        self.last_seen = seen | {"ts": time.time()}
        return seen
