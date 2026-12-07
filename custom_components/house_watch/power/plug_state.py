"""Power node: is this plug drawing close to what it is rated for?

In:  the plugs kept in memory, one reading from a plug's own meter (entity,
     watts, time), the Plug rating setting and the Plug near rating margin
     (a percentage).
Out: a PlugEvent ("near its rating" on the first reading inside the margin
     or over the rating, "normal" when it has dropped back), or None.

One event per episode, raised straight away: a plug carrying nearly all it
can is worth knowing about while it happens. The episode ends below nine
tenths of the line, so a reading that hovers at the line doesn't flap. The
peak and the length are reported when it ends.
"""

from __future__ import annotations

from dataclasses import dataclass

NEAR_RATING = "near its rating"
NORMAL = "normal"
END_FACTOR = 0.9


@dataclass(slots=True)
class Plug:
    """One plug, as last seen."""

    near_since: float | None = None  # when it came within the margin
    peak: float = 0.0  # highest reading this episode


@dataclass(slots=True)
class PlugEvent:
    """A plug came close to its rating, or dropped back."""

    entity_id: str
    kind: str  # NEAR_RATING or NORMAL
    ts: float
    watts: float  # the reading that raised it, or the peak of the episode
    seconds: float  # how long the episode lasted (0 when it starts)
    reason: str


def near_line(rating: float, margin_percent: float) -> float:
    """The watts at which a plug counts as near its rating."""
    return rating * (1 - margin_percent / 100)


def note_plug(
    plugs: dict[str, Plug], entity_id: str, watts: float, ts: float, rating: float, margin_percent: float
) -> PlugEvent | None:
    """Update the plug with this reading; say so if it is near its rating, or back."""
    plug = plugs.setdefault(entity_id, Plug())
    line = near_line(rating, margin_percent)
    if plug.near_since is None:
        if watts < line:
            return None
        plug.near_since, plug.peak = ts, watts
        how = "over" if watts > rating else f"within {margin_percent:g}% of"
        reason = f"drawing {watts:,.0f} W, {how} the {rating:,.0f} W a plug like this is rated for"
        return PlugEvent(entity_id, NEAR_RATING, ts, watts, 0.0, reason)
    plug.peak = max(plug.peak, watts)
    if watts >= line * END_FACTOR:
        return None
    event = PlugEvent(entity_id, NORMAL, ts, plug.peak, ts - plug.near_since, "back well below its rating")
    plug.near_since, plug.peak = None, 0.0
    return event
