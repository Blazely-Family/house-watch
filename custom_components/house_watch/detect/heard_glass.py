"""Detector: a camera heard glass break.

In:  a Moment.  Out: a reason, or None.

Flags a glass-break sensor named on a Camera line of the layout turning
on, every time: it should be rare, and a house may not have watched it for
long enough yet to know that (detect/rare_for_time.py needs days of
history). What the layout says about it is already in the evidence
(detect/glass.py); whether it matters is left to the judge.
"""

from __future__ import annotations

from .moment import Moment


def detect(moment: Moment) -> str | None:
    """A glass-break sensor in the layout just fired."""
    return "a camera heard glass break" if moment.heard_glass else None
