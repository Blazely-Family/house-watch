"""Batch node: grab a camera frame the moment a candidate appears.

In:  a candidate, plus the cameras it would be looked at through.
Out: a snapshot task started for each camera that hasn't had one in the
     last 15 seconds.

By the time the batch is judged (20 s or more later) a passing car may be
gone, so the frame is kept now (vision/snapshot.py).
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from ..models import Candidate
from ..vision.snapshot import Snapshots

SNAP_GAP_SECONDS = 15


def snap_now(hass: HomeAssistant, snapshots: Snapshots, cand: Candidate, cameras: list[tuple[str, str]]) -> None:
    """Start a snapshot on each camera that hasn't just had one."""
    for cam, _kind in cameras:
        if not snapshots.taken_within(cam, SNAP_GAP_SECONDS, cand.obs.ts):
            hass.async_create_task(snapshots.take(cam), eager_start=True)
