"""Judge data and workers: the queue of jobs waiting for the language model.

A Job is one call's worth of work:

* "triage": a batch of candidates to judge (from batch/).
* "review": things on or open longer than usual (from review/).
* "bank":   write the nightly phrase bank (from personality/).
* "patrol": read everything since the last look (from patrol/).

Lower priority numbers run first: camera looks (0), people / plates / away
(1), other candidates (3), review (4), patrol (5), phrase bank (9). Two workers run at
once, so a camera look never waits behind a routine judgement.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from ..models import Candidate

_LOGGER = logging.getLogger(__name__)

WORKERS = 2  # matches OLLAMA_NUM_PARALLEL=2: vision and triage don't wait on each other
WORKER_NAME = "house_watch_worker"


@dataclass(order=True)
class Job:
    """One piece of LLM work."""

    priority: int
    created: float
    kind: str = field(compare=False)  # "triage" | "review" | "bank" | "patrol"
    items: list[Candidate] = field(compare=False, default_factory=list)
    looks: list[tuple[str, str]] = field(compare=False, default_factory=list)  # (camera, kind)
    lines: list[str] = field(compare=False, default_factory=list)
    entity_ids: list[str] = field(compare=False, default_factory=list)


class JobQueue:
    """A priority queue of Jobs and the workers that run them."""

    def __init__(self) -> None:
        """Empty queue, no workers yet."""
        self.queue: asyncio.PriorityQueue[Job] = asyncio.PriorityQueue()
        self.tasks: list[asyncio.Task[Any]] = []

    def put(self, job: Job) -> None:
        """Add a job."""
        self.queue.put_nowait(job)

    def depth(self) -> int:
        """Jobs waiting."""
        return self.queue.qsize()

    def start_workers(
        self, hass: HomeAssistant, entry: ConfigEntry, run: Callable[[Job], Awaitable[None]], after: Callable[[], None]
    ) -> None:
        """Start the workers. Each runs one job at a time and calls `after` when it's done."""
        for n in range(WORKERS):
            self.tasks.append(entry.async_create_background_task(hass, self._worker(run, after), f"{WORKER_NAME}_{n}"))

    def workers_stopped(self) -> bool:
        """True when every worker has died (the health check raises this)."""
        workers = [t for t in self.tasks if t.get_name().startswith(WORKER_NAME)]
        return bool(workers) and all(t.done() for t in workers)

    def stop(self) -> None:
        """Cancel the workers."""
        for task in self.tasks:
            task.cancel()

    async def _worker(self, run: Callable[[Job], Awaitable[None]], after: Callable[[], None]) -> None:
        while True:
            job = await self.queue.get()
            try:
                await run(job)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - never let one job kill the watcher
                _LOGGER.exception("House Watch job failed")
            finally:
                after()
