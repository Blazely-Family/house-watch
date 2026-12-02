"""Power node: is the supply voltage inside its range?

In:  the voltage states kept in memory, one reading (entity, volts, time),
     and the Voltage low / Voltage high settings.
Out: a VoltageEvent ("out of range" once it has stayed out for a minute,
     "normal" when it comes back after that), or None.

One event per excursion. A single stray reading is ignored: the voltage
has to stay out for HOLD_SECONDS first.
"""

from __future__ import annotations

from dataclasses import dataclass

OUT_OF_RANGE = "out of range"
NORMAL = "normal"
HOLD_SECONDS = 60


@dataclass(slots=True)
class Voltage:
    """One voltage sensor, as last seen."""

    out_since: float | None = None  # when it left the range
    flagged: bool = False  # an event was raised for this excursion
    worst: float = 0.0  # furthest reading this excursion


@dataclass(slots=True)
class VoltageEvent:
    """The voltage left its range, or came back."""

    entity_id: str
    kind: str  # OUT_OF_RANGE or NORMAL
    ts: float
    volts: float  # the worst reading of the excursion
    seconds: float  # how long it has been (or was) out
    reason: str


def note_voltage(
    volts: dict[str, Voltage], entity_id: str, value: float, ts: float, low: float, high: float
) -> VoltageEvent | None:
    """Update the sensor with this reading; say so if it is out of range, or back."""
    state = volts.setdefault(entity_id, Voltage())
    if low <= value <= high:
        was = state.out_since
        flagged, worst = state.flagged, state.worst
        state.out_since, state.flagged, state.worst = None, False, 0.0
        if flagged and was is not None:
            return VoltageEvent(entity_id, NORMAL, ts, worst, ts - was, "back inside the range")
        return None
    if state.out_since is None:
        state.out_since, state.worst = ts, value
    elif abs(value - (low + high) / 2) > abs(state.worst - (low + high) / 2):
        state.worst = value
    held = ts - state.out_since
    if state.flagged or held < HOLD_SECONDS:
        return None
    state.flagged = True
    side, limit = ("above", high) if value > high else ("below", low)
    reason = f"supply voltage {state.worst:.0f} V has been {side} {limit:.0f} V for {held / 60:.0f} min"
    return VoltageEvent(entity_id, OUT_OF_RANGE, ts, state.worst, held, reason)
