"""Deliver stage gate: old news is pushed, not spoken.

In:  the route chosen for a finding, and whether its judgement arrived late.
Out: the same route, or one without panels.

"Someone's at the door" five minutes on helps nobody, so a judgement that
arrives later than the Late-speaking limit is still recorded and pushed,
but not spoken. Nothing is dropped.
"""

from __future__ import annotations

from .route import Route


def quiet_if_late(r: Route, late: bool) -> Route:
    """Take the panels off a late route."""
    if late and r.panels:
        return Route(panels=False, phones=True, advisory=True, reason=f"{r.reason}; late, so not spoken")
    return r
