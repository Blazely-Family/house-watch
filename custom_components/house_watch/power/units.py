"""Power helper: read a meter in plain watts (or volts).

In:  a state string and its unit of measurement.
Out: the value in W (for W, kW, MW, mW) or V (for V, mV, kV), or None when
     it isn't a number.
"""

from __future__ import annotations

_SCALE = {"w": 1.0, "kw": 1000.0, "mw": 1_000_000.0, "v": 1.0, "kv": 1000.0}


def reading(state: str, unit: str | None) -> float | None:
    """The value in base units, or None."""
    try:
        value = float(state)
    except (TypeError, ValueError):
        return None
    text = (unit or "").strip()
    if text in ("mW", "mV"):  # milli, not mega: the only units where case matters
        return value / 1000.0
    return value * _SCALE.get(text.lower(), 1.0)
