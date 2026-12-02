"""Batch stage runner: collect candidates, then queue them as judging jobs.

In:  candidates, one at a time (add).
Out: Jobs on the queue, 20 seconds after the first candidate of a burst (flush).

Candidates that arrive close together are judged together, so "the gate
opened" and "a car arrived" reach the model as one story.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING

from homeassistant.core import callback
from homeassistant.helpers.event import async_call_later

from ..judge.jobs import Job, JobQueue
from ..models import Candidate
from ..vision.cameras import looks_for
from ..vision.snapshot import Snapshots
from .early_snapshot import snap_now
from .priority import priority
from .split import split

if TYPE_CHECKING:
    from ..house import House
    from ..judge.ask import AskAI

COALESCE_SECONDS = 20


class Batcher:
    """Holds candidates for a few seconds, then queues them."""

    def __init__(
        self, house: House, ask: AskAI, snapshots: Snapshots, jobs: JobQueue, notify: Callable[[], None]
    ) -> None:
        """Wire to the house, the LLM (is it ready?), early snapshots and the job queue."""
        self.house = house
        self.ask = ask
        self.snapshots = snapshots
        self.jobs = jobs
        self.notify = notify
        self.pending: list[Candidate] = []
        self._timer: Callable[[], None] | None = None

    def add(self, cand: Candidate) -> None:
        """Hold a candidate; snapshot its cameras now; start the 20 s timer if it isn't running."""
        self.pending.append(cand)
        snap_now(self.house.hass, self.snapshots, cand, looks_for([cand], self.house, self.ask.ready()))
        if self._timer is None:
            self._timer = async_call_later(self.house.hass, COALESCE_SECONDS, self.flush)

    @callback
    def flush(self, _now: datetime | None = None) -> None:
        """Queue everything held, split and prioritised."""
        self._timer = None
        pending, self.pending = self.pending, []
        for chunk in split(pending):
            looks = looks_for(chunk, self.house, self.ask.ready())
            self.jobs.put(
                Job(priority=priority(chunk, looks), created=time.time(), kind="triage", items=chunk, looks=looks)
            )
        self.notify()

    def stop(self) -> None:
        """Cancel the timer."""
        if self._timer:
            self._timer()
            self._timer = None
