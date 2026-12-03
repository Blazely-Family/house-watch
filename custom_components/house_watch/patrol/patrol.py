"""Patrol runner: when the model looks, what it is shown, and what is done with its answer.

In:  a tick every minute, and (as a job on the queue) everything seen since
     its last look.
Out: its notebook updated, the look written in the patrol log, and anything
     the model would advise or alert on recorded as a finding. Nothing is ever
     sent to anyone from here: a patrol is recorded only.

Wiring for one look, in order:

1. What was seen       patrol/feed.py
2. The lines to read   patrol/digest.py   (nothing but routine: no look)
3. What it is about    patrol/subjects.py
4. The pages           patrol/notebook.py
5. The brief           patrol/prompt.py, then the LLM (judge/ask.py)
6. Check the answer    patrol/read_answer.py
7. Keep it             notebook, patrol log, a recorded finding

If the model doesn't answer, the look didn't happen: the same events are
shown again next time, for as long as the feed keeps them.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.core import callback
from homeassistant.util import dt as dt_util

from ..const import (
    CONF_HOUSE_NOTES,
    CONF_PERSONA,
    DEFAULT_PERSONA,
    SEVERITY_ADVISE,
    SEVERITY_ALERT,
    SEVERITY_IGNORE,
)
from ..house import weather
from ..judge.context import guidance_lines, right_now
from ..judge.jobs import Job, JobQueue
from ..judge.validate import normalise_key
from ..models import Finding, Observation
from .digest import Digest, build_digest
from .feed import since
from .notebook import plain
from .prompt import build_brief, structure
from .read_answer import Answer, read_answer
from .subjects import NOBODY_HOME, WET, WINDY, subjects_for

if TYPE_CHECKING:
    from ..deliver.delivery import Delivery
    from ..house import House
    from ..judge.ask import AskAI
    from ..memory import Memory

_LOGGER = logging.getLogger(__name__)

PATROL_PRIORITY = 5  # after the situation review, before the phrase bank
PATROL_TIMEOUT = 45
MAX_BEFORE_LINES = 15
MAX_RAISED_LINES = 4
QUEUED_FOR = 10 * 60  # a queued look that hasn't run after this long is taken as lost, and queued again
LOOKS_WITH_LINES = 40  # the latest looks keep the lines the model read, for checking what it said against them
RECORDED_ONLY = "patrol: recorded only, never sent"


def _clock(ts: float) -> str:
    return dt_util.as_local(dt_util.utc_from_timestamp(ts)).strftime("%H:%M:%S")


class Patrol:
    """Looks over the house every few minutes and keeps the notebook."""

    def __init__(
        self, house: House, memory: Memory, ask: AskAI, jobs: JobQueue, delivery: Delivery, notify: Callable[[], None]
    ) -> None:
        """Wire to the house, memory, the LLM, the job queue and Deliver's record-only door."""
        self.house = house
        self.memory = memory
        self.ask = ask
        self.jobs = jobs
        self.delivery = delivery
        self.notify = notify
        self.last_look = time.time()
        self._queued_at = 0.0  # when a look was last put on the queue and hasn't run yet (0 = none waiting)
        self._before: list[str] = []

    # ---- when to look ---------------------------------------------------

    @callback
    def tick(self, now: datetime) -> None:
        """Every minute: on the patrol interval, queue a look if anything was seen since the last one."""
        if not self.house.settings.switches["patrol"] or not self.ask.ready():
            return
        if time.time() - self._queued_at < QUEUED_FOR:
            return  # a look is already waiting its turn
        interval = max(1, int(self.house.settings.tunables["patrol_interval"]))
        if now.minute % interval or not since(self.memory.feed, self.last_look):
            return
        self._queued_at = time.time()
        self.jobs.put(Job(priority=PATROL_PRIORITY, created=time.time(), kind="patrol"))

    # ---- one look -------------------------------------------------------

    async def __call__(self, _job: Job | None = None) -> None:
        """Read what happened since the last look, judge it, and write up what it taught."""
        self._queued_at = 0.0
        started = time.time()
        digest = build_digest(since(self.memory.feed, self.last_look), _clock)
        if not digest.lines:
            self.last_look = started  # nothing but routine: no need to ask
            return
        book = self.memory.notebook
        subjects = subjects_for(digest.shown, self.house.plan, dt_util.now(), self._conditions())
        pages = book.pages(subjects)
        brief = build_brief(
            persona=self.house.options.get(CONF_PERSONA) or DEFAULT_PERSONA,
            house_notes=self.house.options.get(CONF_HOUSE_NOTES, ""),
            guidance=guidance_lines(self.memory),
            context=right_now(self.house),
            digest=digest,
            minutes=(started - self.last_look) / 60,
            before=self._before,
            pages=[note.line() for note in pages],
            struck=book.struck_about(subjects),
            raised=self._raised(),
            subjects=subjects,
        )
        # Optional: a patrol that runs out of time says nothing about whether the main model is working.
        raw = await self.ask("House Watch patrol", brief, struct=structure(), timeout=PATROL_TIMEOUT, optional=True)
        if raw is None:
            return  # no answer: show it the same events next time
        took = round(time.time() - started, 1)
        self.last_look = started
        self._before = digest.lines[-MAX_BEFORE_LINES:]
        answer = read_answer(raw, subjects, {note.id for note in pages})
        if answer is None:
            _LOGGER.debug("House Watch patrol answer was unusable: %r", raw)
            return
        self._keep(answer, digest, started, took)

    def _conditions(self) -> list[str]:
        """What holds right now that a note could be about."""
        found = []
        if not self.house.anyone_home:
            found.append(NOBODY_HOME)
        if weather.rain_now(self.house):
            found.append(WET)
        gust = weather.gust_kmh(self.house)
        if gust is not None and gust >= self.house.settings.tunables["windy_gust"]:
            found.append(WINDY)
        return found

    def _raised(self) -> list[str]:
        """What the model said on the latest looks that weren't ordinary, oldest first."""
        raised = [look for look in self.memory.patrols if look["verdict"] != SEVERITY_IGNORE]
        return [f'{_clock(look["ts"])} {look["verdict"]}: "{look["headline"]}"' for look in raised[-MAX_RAISED_LINES:]]

    # ---- what is done with the answer -----------------------------------

    def _keep(self, answer: Answer, digest: Digest, started: float, took: float) -> None:
        book, day = self.memory.notebook, dt_util.now().date().isoformat()
        book.agree(answer.agree, day)
        book.disagree(answer.disagree, day)
        wrote = [note for text, filed in answer.notes if (note := book.write(text, filed, started, day)) is not None]
        dropped = book.tidy(started)
        look: dict[str, Any] = {
            "ts": started,
            "verdict": answer.verdict,
            "headline": answer.headline,
            "reason": answer.reason,
            "about": answer.about,
            "read": digest.lines,
            "facts": [fact for facts in digest.facts for fact in facts],
            "routine": digest.routine,
            "wrote": [f"[{note.id}] {note.text} ({', '.join(note.subjects)})" for note in wrote],
            "agreed": sorted(answer.agree),
            "disagreed": sorted(answer.disagree),
            "dropped": [note.text for note in dropped],
            "took_s": took,
        }
        self.memory.patrols.append(look)
        for old in list(self.memory.patrols)[:-LOOKS_WITH_LINES]:
            old.pop("read", None)  # older looks keep what the model said, not what it read
            old.pop("facts", None)
        _LOGGER.log(
            logging.DEBUG if answer.verdict == SEVERITY_IGNORE else logging.INFO,
            "House Watch patrol read %d lines: %s%s; %d new notes",
            len(digest.lines),
            answer.verdict,
            f' "{answer.headline}"' if answer.headline else "",
            len(wrote),
        )
        if answer.verdict in (SEVERITY_ADVISE, SEVERITY_ALERT):
            self.delivery.record_only(self._finding(answer, digest, started, took), RECORDED_ONLY)
        self.memory.save_later()
        self.notify()

    def _finding(self, answer: Answer, digest: Digest, started: float, took: float) -> Finding:
        """What the model raised, as a finding the records, chat and sensors can show."""
        about = {plain(name) for name in answer.about}
        ids = [obs.entity_id for obs in digest.shown if _named(obs, about)]
        key = "patrol:" + (ids[0] if ids else normalise_key(answer.headline)[:60])
        return Finding(
            id=uuid.uuid4().hex[:12],
            ts=started,
            source="patrol",
            severity=answer.verdict,
            headline=answer.headline,
            reason=answer.reason,
            dedupe_key=key,
            profile=self.house.profile,
            entity_ids=list(dict.fromkeys(ids)),
            evidence={"items": digest.lines, "facts": [fact for facts in digest.facts for fact in facts]},
            llm={"latency_s": took},
            shadow=True,
        )


def _named(obs: Observation, about: set[str]) -> bool:
    """True when the observation is one of the things the model said the headline concerns."""
    return plain(obs.name) in about or (obs.area_name is not None and plain(obs.area_name) in about)
