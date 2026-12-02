"""Review check: anything open while it's raining or gusting.

In:  a Held and the current wet-or-windy weather (None when calm and dry).
Out: a line for the model, or None.

When the weather turns, every open door, window and gate is worth a look,
however long it has been open. This check runs first and skips the
"always on" and "longer than usual" rules.
"""

from __future__ import annotations

from ..const import OPENING_DEVICE_CLASSES
from .held import Held


def check(held: Held, weather: str | None) -> str | None:
    """A line when an opening is open in bad weather."""
    if not weather:
        return None
    if held.info.device_class not in OPENING_DEVICE_CLASSES or held.state.domain not in ("binary_sensor", "cover"):
        return None
    st = held.state
    return f"{st.entity_id} — {held.info.name}: {st.state} for {held.minutes} min, in {weather}"
