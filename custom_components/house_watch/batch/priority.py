"""Batch node: how urgently a chunk should be judged.

In:  a chunk of candidates and the camera looks it needs.
Out: 0 when it needs a camera look (the moment is passing), 1 when it
     involves people, a number plate or the house being empty, else 3.
     Lower runs first (judge/jobs.py).
"""

from __future__ import annotations

from ..kinds import is_presence
from ..models import Candidate

LOOK = 0
URGENT = 1
ROUTINE = 3


def priority(chunk: list[Candidate], looks: list[tuple[str, str]]) -> int:
    """The chunk's priority."""
    if looks:
        return LOOK
    urgent = any(is_presence(c.obs) or "license_plate" in c.obs.attrs or "away" in " ".join(c.reasons) for c in chunk)
    return URGENT if urgent else ROUTINE
