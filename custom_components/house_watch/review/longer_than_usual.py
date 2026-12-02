"""Review check: on, open or running for longer than usual.

In:  a Held, the baseline, and the Long-running threshold setting (minutes).
Out: a line for the model, or None.

"Longer than usual" means past one and a half times this entity's typical
duration in this state, and never sooner than the threshold. Climate
entities say what they're doing (heating, cooling, idle).
"""

from __future__ import annotations

from ..learn.baseline import Baseline
from .held import Held

USUAL_FACTOR = 1.5


def check(held: Held, baseline: Baseline, floor_minutes: float) -> str | None:
    """A line when the entity has held its state longer than usual."""
    st, info = held.state, held.info
    floor = floor_minutes * 60
    typical = baseline.typical_duration(st.entity_id, st.state)
    limit = max(floor, typical * USUAL_FACTOR) if typical else floor
    if held.elapsed < limit:
        return None
    usual = f", usually under {int(typical / 60)} min" if typical else ""
    where = f" in {info.area_name}" if info.area_name else ""
    extra = f" (action: {st.attributes.get('hvac_action', 'unknown')})" if st.domain == "climate" else ""
    return f"{st.entity_id} — {info.name}{where}: {st.state}{extra} for {held.minutes} min{usual}"
