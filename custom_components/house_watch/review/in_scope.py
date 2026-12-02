"""Review gate: which entities the situation review looks at.

In:  an entity's State and EntityInfo.
Out: True when it's worth reviewing.

Out of scope: unwatched domains; sensors, events and people (they have no
"left on"); resting states (off, closed, locked...); a media player that's
merely on; ignored entities; and motion / occupancy / presence sensors and
unclassed binary sensors (being "on" a long time is normal for them).
"""

from __future__ import annotations

from collections.abc import Callable

from homeassistant.core import State

from ..const import WATCHED_DOMAINS
from ..learn.baseline import RESTING_STATES
from ..models import EntityInfo

NOT_REVIEWED_DOMAINS = {"sensor", "event", "person"}
NOT_REVIEWED_BINARY_CLASSES = ("motion", "occupancy", "presence", None)


def in_scope(st: State, info_of: Callable[[str, State], EntityInfo]) -> EntityInfo | None:
    """The entity's info when it should be reviewed, else None."""
    if st.domain not in WATCHED_DOMAINS or st.domain in NOT_REVIEWED_DOMAINS:
        return None
    if st.state in RESTING_STATES or (st.state == "on" and st.domain == "media_player"):
        return None
    info: EntityInfo = info_of(st.entity_id, st)
    if info.excluded:
        return None
    if st.domain == "binary_sensor" and info.device_class in NOT_REVIEWED_BINARY_CLASSES:
        return None
    return info
