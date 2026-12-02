"""Review check: two covers that are the same thing, saying opposite things.

In:  every cover in the house as a Held (whatever its state), and how many
     minutes a disagreement has to last.
Out: (line for the model, the two entity ids) for each pair that disagrees.

Some doors and gates are in Home Assistant twice: the cover the hardware
reports, and a second cover on a device that hangs off it (a travel timer,
a wrapper that adds a position). They are one physical thing, so one
saying open while the other says closed for more than a few minutes means
one of them is wrong: a stuck sensor, or the door was moved some other way.
Only a cover on a device and a cover on the device it hangs off are
compared; two covers on one device are usually two different doors. A
cover that is moving, unavailable or ignored is left out.
"""

from __future__ import annotations

from .held import Held

_SAYS = {"open": "open", "closed": "closed"}


def check(covers: list[Held], minutes: float) -> list[tuple[str, list[str]]]:
    """A line for each cover that disagrees with the cover it hangs off."""
    by_device: dict[str, list[Held]] = {}
    for held in covers:
        if held.info.device_id and not held.info.excluded:
            by_device.setdefault(held.info.device_id, []).append(held)
    out: list[tuple[str, list[str]]] = []
    for child in covers:
        says = _SAYS.get(child.state.state)
        if says is None or child.info.excluded or not child.info.parent_device_id:
            continue
        for parent in by_device.get(child.info.parent_device_id, []):
            other = _SAYS.get(parent.state.state)
            lasted = min(child.elapsed, parent.elapsed)
            if other is None or other == says or lasted < minutes * 60:
                continue
            line = (
                f"{child.state.entity_id} — {child.info.name} says {says}, but {parent.info.name} "
                f"({parent.state.entity_id}), the device it is linked to, says {other}. They are one thing and "
                f"have disagreed for {int(lasted / 60)} min, so one of them is wrong"
            )
            out.append((line, [child.state.entity_id, parent.state.entity_id]))
    return out
