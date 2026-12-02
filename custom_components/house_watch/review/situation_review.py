"""Review loop runner: collect what's been held too long, and queue it for judging.

In:  every state in the house, every minute (acting every Review interval).
Out: a review Job on the queue, only when the list (or the weather) changed
     since last time, so the model isn't asked the same question twice.

Wiring for each entity, in order:

1. In scope?             review/in_scope.py
2. Wet or windy opening  review/wet_or_windy_opening.py (wins outright)
3. Always on?            review/always_on.py (skip)
4. Longer than usual     review/longer_than_usual.py

Then once over all the covers: review/relatives_disagree.py (a cover and the
cover it hangs off saying opposite things).
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import TYPE_CHECKING

from homeassistant.core import callback

from ..house import weather
from ..judge.jobs import Job, JobQueue
from ..learn.state_since import since_ts
from . import longer_than_usual, relatives_disagree, wet_or_windy_opening
from .always_on import is_its_normal
from .held import Held
from .in_scope import in_scope

if TYPE_CHECKING:
    from ..house import House
    from ..memory import Memory

MAX_LINES = 30
REVIEW_PRIORITY = 4


class SituationReview:
    """Builds the review list and queues it when it changes."""

    def __init__(self, house: House, memory: Memory, jobs: JobQueue) -> None:
        """Wire to the house, memory and the job queue."""
        self.house = house
        self.memory = memory
        self.jobs = jobs
        self._last_sig: str | None = None

    def long_running(self) -> tuple[list[str], list[str]]:
        """Lines for the model, and the entity ids they're about."""
        now = time.time()
        wet = weather.wet_or_windy(self.house)
        floor = self.house.settings.tunables["long_running_minutes"]
        baseline = self.memory.baseline
        lines: list[str] = []
        ids: list[str] = []
        covers = [
            Held(state=st, info=self.house.info(st.entity_id, st), elapsed=now - since_ts(self.memory.since, st))
            for st in self.house.hass.states.async_all("cover")
        ]
        for line, pair in relatives_disagree.check(covers, self.house.settings.tunables["relatives_disagree_minutes"]):
            lines.append(line)
            ids += [entity_id for entity_id in pair if entity_id not in ids]
        for st in self.house.hass.states.async_all():
            info = in_scope(st, self.house.info)
            if info is None:
                continue
            held = Held(state=st, info=info, elapsed=now - since_ts(self.memory.since, st))
            line = wet_or_windy_opening.check(held, wet)
            if line is None:
                if is_its_normal(held, baseline):
                    continue
                line = longer_than_usual.check(held, baseline, floor)
            if line is None:
                continue
            lines.append(line)
            ids.append(st.entity_id)
            if len(lines) >= MAX_LINES:
                break
        return lines, ids

    @callback
    def tick(self, now: datetime) -> None:
        """Every minute: on the review interval, queue the list if it changed."""
        if not self.house.settings.switches["situation_review"]:
            return
        interval = max(1, int(self.house.settings.tunables["review_interval"]))
        if now.minute % interval:
            return
        lines, ids = self.long_running()
        if not lines:
            self._last_sig = None
            return
        sig = "|".join(sorted(ids)) + f"|{weather.wet_or_windy(self.house)}"
        if sig == self._last_sig:
            return
        self._last_sig = sig
        self.jobs.put(Job(priority=REVIEW_PRIORITY, created=time.time(), kind="review", lines=lines, entity_ids=ids))
