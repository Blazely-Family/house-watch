"""Power node: is this supply carrying more than the known loads explain?

In:  the supplies kept in memory, one reading from a whole-house or
     per-phase meter (entity, watts, time), the loads (power/load_state.py),
     the Unexplained load threshold and how long it must last, and
     optionally how long extra load of a given size usually lasts.
Out: a SupplyEvent ("unexplained" once the extra has lasted long enough,
     "ended" when any extra goes away), or None.

How it works, one reading at a time:

1. A load that started around the time this supply stepped up by about the
   same amount is on this supply, for as long as it runs. So nobody has to
   say which appliance is on which phase.
2. What's left after taking those loads off is compared with the quiet
   level: the lowest that remainder has been in the last hour.
3. Extra at or above the threshold starts an episode. It is reported once,
   when it has lasted the hold time (or one and a half times as long as
   extra of that size usually lasts, when that is known and longer).
4. When the extra drops below half the threshold the episode ends, and its
   size and length are returned so the Learn stage can remember them.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from .load_state import Load, running_now

UNEXPLAINED = "unexplained"
ENDED = "ended"
HISTORY_SECONDS = 300  # readings kept for matching load starts to steps
BEFORE_SECONDS = 150  # how far before a load's first report its step may show on the supply
SETTLE_SECONDS = 90  # how long after a load starts or stops the two meters may disagree
MATCH_SHARE = 0.6  # the step must be at least this share of the load
QUIET_SECONDS = 3600  # the quiet level is the lowest remainder in this long
END_FACTOR = 0.5
USUAL_FACTOR = 1.5


@dataclass(slots=True)
class Supply:
    """One supply meter, as last seen."""

    history: deque[tuple[float, float]] = field(default_factory=deque)  # (time, watts)
    on_here: dict[str, float] = field(default_factory=dict)  # load entity -> when that run started
    quiet: deque[tuple[float, float]] = field(default_factory=deque)  # (time, remainder) while quiet
    over_since: float | None = None
    over_explained: float = 0.0  # watts the known loads accounted for when this episode began
    peak: float = 0.0  # biggest extra this episode
    flagged: bool = False


@dataclass(slots=True)
class SupplyEvent:
    """Extra load nobody can account for, or the end of an episode of extra load."""

    entity_id: str
    kind: str  # UNEXPLAINED or ENDED
    ts: float
    watts: float  # the biggest extra of the episode
    seconds: float  # how long the episode has lasted
    reason: str = ""
    running: list[str] = field(default_factory=list)  # known loads running now, for the brief
    reported: bool = False  # for ENDED: the episode had been reported as unexplained


def _step_around(history: deque[tuple[float, float]], when: float) -> float | None:
    """How far the supply rose around a moment: from its lowest just before, to its highest after that."""
    before = [p for p in history if when - BEFORE_SECONDS <= p[0] <= when] or [p for p in history if p[0] <= when][-1:]
    if not before:
        return None
    base_ts, base = min(before, key=lambda p: p[1])
    after = [w for t, w in history if t > base_ts]
    return max(after) - base if after else None


def _still_that_run(load: Load | None, since: float) -> bool:
    return load is not None and load.running and load.since == since


def _explained(
    supplies: dict[str, Supply], entity_id: str, supply: Supply, loads: dict[str, Load], watts: float, ts: float
) -> float:
    """Watts on this supply that the running known loads account for (step 1)."""
    for load_id in [k for k, since in supply.on_here.items() if not _still_that_run(loads.get(k), since)]:
        del supply.on_here[load_id]
    explained = 0.0
    floor = min((r for _, r in supply.quiet), default=watts)
    for load_id, load in loads.items():
        if not load.running:
            continue
        if load_id in supply.on_here:
            explained += load.watts
        elif any(load_id in other.on_here for key, other in supplies.items() if key != entity_id):
            continue  # that load is on another supply
        elif ts - load.since <= SETTLE_SECONDS:
            step = _step_around(supply.history, load.since)
            if step is not None and step >= load.watts * MATCH_SHARE:
                supply.on_here[load_id] = load.since
                explained += load.watts
        elif watts - explained - floor >= load.watts * MATCH_SHARE:
            explained += load.watts  # its start wasn't seen (a restart): give it the benefit of the doubt
    return explained


def _settling(supplies: dict[str, Supply], loads: dict[str, Load], ts: float) -> bool:
    """True just after a known load started (and isn't placed yet) or stopped: the meters may disagree."""
    for load_id, load in loads.items():
        if ts - load.since > SETTLE_SECONDS:
            continue
        if not load.running or not any(load_id in s.on_here for s in supplies.values()):
            return True
    return False


def note_supply(
    supplies: dict[str, Supply],
    entity_id: str,
    watts: float,
    ts: float,
    loads: dict[str, Load],
    *,
    threshold: float,
    hold_seconds: float,
    usual_seconds: Callable[[float], float | None] | None = None,
) -> SupplyEvent | None:
    """Update the supply with this reading; say so if extra load is unexplained, or has ended."""
    supply = supplies.setdefault(entity_id, Supply())
    supply.history.append((ts, watts))
    while supply.history and supply.history[0][0] < ts - HISTORY_SECONDS:
        supply.history.popleft()
    while supply.quiet and supply.quiet[0][0] < ts - QUIET_SECONDS:
        supply.quiet.popleft()

    explained = _explained(supplies, entity_id, supply, loads, watts, ts)
    remainder = watts - explained
    if not supply.quiet:
        # Nothing quiet for an hour (or the first reading): this is the new quiet level.
        supply.quiet.append((ts, remainder))
    extra = remainder - min(r for _, r in supply.quiet)

    if extra < threshold * END_FACTOR:
        supply.quiet.append((ts, remainder))
        if supply.over_since is None:
            return None
        event = SupplyEvent(entity_id, ENDED, ts, supply.peak, ts - supply.over_since, reported=supply.flagged)
        # An "episode" that ended because a known load turned out to account for it isn't one.
        absorbed = explained - supply.over_explained >= supply.peak * MATCH_SHARE
        supply.over_since, supply.peak, supply.flagged = None, 0.0, False
        return None if absorbed else event
    if supply.over_since is None:
        if extra < threshold or _settling(supplies, loads, ts):
            return None
        supply.over_since, supply.over_explained = ts, explained
    supply.peak = max(supply.peak, extra)
    lasted = ts - supply.over_since
    usual = usual_seconds(supply.peak) if usual_seconds else None
    if supply.flagged or lasted < max(hold_seconds, (usual or 0) * USUAL_FACTOR):
        return None
    supply.flagged = True
    reason = (
        f"about {supply.peak:,.0f} W more than its quiet level for {lasted / 60:.0f} min, and no known load explains it"
    )
    if usual:
        reason += f"; extra load this size usually stops within {max(1, round(usual / 60))} min"
    return SupplyEvent(entity_id, UNEXPLAINED, ts, supply.peak, lasted, reason, running_now(loads))
