"""Layout node: tie the sensor names in the layout text to entities.

In:  a Layout, and the (entity id, name) of every door, window and cover
     entity in the house.
Out: a Plan: the layout, which entity each sensor name means (and the other
     way round), the names nothing matched, and the names more than one
     entity answers to.

A name in [square brackets] matches an entity when it is that entity's id,
or its name with case, spacing and the style of apostrophe ignored. A name
shared by two entities matches neither: write the entity id instead. A
door's second sensor is tied to the door's first name, so either entity
opening is that door opening. No Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from .read_layout import Layout


@dataclass(slots=True)
class Plan:
    """The layout, tied to the entities of this house."""

    layout: Layout
    entity_of: dict[str, str] = field(default_factory=dict)  # sensor name in the text -> entity id
    label_of: dict[str, str] = field(default_factory=dict)  # entity id -> the name its door or window goes by
    called: dict[str, str] = field(default_factory=dict)  # sensor name in the text -> the entity's own name
    missing: list[str] = field(default_factory=list)  # names no entity answers to
    shared: list[str] = field(default_factory=list)  # names more than one entity answers to

    @property
    def empty(self) -> bool:
        """True when no layout has been written."""
        return not self.layout.ways


def _plain(text: str) -> str:
    return " ".join(text.lower().replace("\u2019", "'").split())


def make_plan(layout: Layout, entities: Iterable[tuple[str, str]]) -> Plan:
    """Match every sensor name in the layout to one entity."""
    by_id: dict[str, str] = {}
    by_name: dict[str, list[str]] = {}
    names: dict[str, str] = {}
    for entity_id, name in entities:
        by_id[entity_id.lower()] = entity_id
        names[entity_id] = name
        by_name.setdefault(_plain(name), []).append(entity_id)
    plan = Plan(layout)
    for label in layout.sensors():
        named = by_name.get(_plain(label), [])
        entity_id = by_id.get(label.strip().lower()) or (named[0] if len(named) == 1 else None)
        if entity_id:
            plan.entity_of[label] = entity_id
            plan.label_of[entity_id] = layout.also.get(label, label)
            if label not in layout.also:
                plan.called[label] = names[entity_id] or label
        elif named:
            plan.shared.append(label)
        else:
            plan.missing.append(label)
    return plan
