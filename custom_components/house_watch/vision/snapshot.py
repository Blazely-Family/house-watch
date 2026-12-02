"""Vision node: keep a camera frame from the moment of detection.

In:  a camera entity id.
Out: a saved JPEG under <local media>/house_watch/, remembered per camera.

By the time the model gets to look, a passing car may be gone, so the frame
is grabbed when the candidate is first seen (batch/early_snapshot.py) and
the look uses it if it's under two minutes old. Only the newest 40 frames
are kept on disk.
"""

from __future__ import annotations

import contextlib
import logging
import os
import time

from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

SNAP_FOLDER = "house_watch"
SNAP_KEEP = 40
FRESH_SECONDS = 120  # a frame older than this is no longer "the moment"


class Snapshots:
    """The latest early frame from each camera."""

    def __init__(self, hass: HomeAssistant) -> None:
        """No frames yet."""
        self.hass = hass
        self.latest: dict[str, tuple[float, str]] = {}  # camera -> (when, media-source id)

    def taken_within(self, camera: str, seconds: float, now: float) -> bool:
        """True when a frame from this camera was kept in the last `seconds`."""
        last = self.latest.get(camera)
        return last is not None and now - last[0] <= seconds

    def media_for(self, camera: str) -> str:
        """The fresh early frame if there is one, else the camera's live image."""
        snap = self.latest.get(camera)
        if snap and time.time() - snap[0] < FRESH_SECONDS:
            return snap[1]
        return f"media-source://camera/{camera}"

    async def take(self, camera: str) -> None:
        """Save a frame now. Failures are logged at debug level and ignored."""
        base = self.hass.config.media_dirs.get("local")
        if not base or not self.hass.services.has_service("camera", "snapshot"):
            return
        now = time.time()
        name = f"{camera.split('.', 1)[1]}-{int(now)}.jpg"
        folder = os.path.join(base, SNAP_FOLDER)
        try:
            await self.hass.async_add_executor_job(_prepare_folder, folder)
            await self.hass.services.async_call(
                "camera", "snapshot", {"entity_id": camera, "filename": os.path.join(folder, name)}, blocking=True
            )
        except Exception:  # noqa: BLE001 - a missing frame only means the model sees the live image
            _LOGGER.debug("House Watch couldn't keep a snapshot from %s", camera, exc_info=True)
            return
        self.latest[camera] = (now, f"media-source://media_source/local/{SNAP_FOLDER}/{name}")


def _prepare_folder(folder: str) -> None:
    """Make the snapshot folder and keep only the newest few frames."""
    os.makedirs(folder, exist_ok=True)
    files = sorted(
        (f for f in os.listdir(folder) if f.endswith(".jpg")), key=lambda f: os.path.getmtime(os.path.join(folder, f))
    )
    for f in files[:-SNAP_KEEP]:
        with contextlib.suppress(OSError):
            os.remove(os.path.join(folder, f))
