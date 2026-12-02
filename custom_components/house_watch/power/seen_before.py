"""Power helper: has this supply carried extra load like this before?

In:  the baseline, a supply meter's entity id and the size of the extra load.
Out: the name the Learn stage files an episode under ("extra 2500 W", to
     the nearest 500 W), how many times extra load about that size has been
     seen, and how long it usually lasts.

Sizes are compared a bucket either side, so 2,240 W and 2,260 W count as
the same thing. Durations need five examples before "usual" means anything.
"""

from __future__ import annotations

from ..learn.baseline import Baseline

BUCKET_WATTS = 500
MIN_EXAMPLES = 5


def bucket(watts: float) -> str:
    """The state an episode of this size is learned under."""
    return f"extra {max(1, round(watts / BUCKET_WATTS)) * BUCKET_WATTS} W"


def _near(watts: float) -> list[str]:
    centre = max(1, round(watts / BUCKET_WATTS)) * BUCKET_WATTS
    return [f"extra {w} W" for w in (centre - BUCKET_WATTS, centre, centre + BUCKET_WATTS) if w > 0]


def times_seen(baseline: Baseline, entity_id: str, watts: float) -> int:
    """How many episodes of about this size have been seen."""
    return sum(baseline.times_seen(entity_id, state) for state in _near(watts))


def usual_seconds(baseline: Baseline, entity_id: str, watts: float) -> float | None:
    """How long extra load about this size usually lasts (90th percentile), or None."""
    values = sorted(d for state in _near(watts) for d in baseline.durations.get(entity_id, {}).get(state, []))
    if len(values) < MIN_EXAMPLES:
        return None
    return values[min(len(values) - 1, int(len(values) * 0.9))]
