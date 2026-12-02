"""Judge node: judge a batch of candidates.

In:  a triage Job (candidates, camera looks) and whether it's late.
Out: one Finding handed to Deliver (or fallback advisories when the LLM
     fails), then talk-back if the cameras saw someone.

Wiring, in order: look through the cameras -> describe each candidate with
its reasons and evidence -> build the prompt -> ask -> validate ->
finding -> deliver -> talk back.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from ..const import CONF_HOUSE_NOTES, CONF_PERSONA, DEFAULT_PERSONA
from ..models import Candidate, Finding
from .context import feedback_lines, guidance_lines, recent_lines, right_now
from .fallback import fallback_findings
from .finding_from_verdict import finding_from_verdict
from .jobs import Job
from .prompt import build_instructions, structure
from .validate import validate

if TYPE_CHECKING:
    from ..deliver.talk_back import TalkBack
    from ..house import House
    from ..memory import Memory
    from ..vision.look import Look
    from .ask import AskAI

_LOGGER = logging.getLogger(__name__)

Emit = Callable[..., None]


def describe(cand: Candidate) -> str:
    """One line for the prompt: what changed, why it was flagged, and the evidence."""
    obs, ev = cand.obs, cand.evidence
    ev_text = []
    if ev.requests:
        ev_text.append("requests just before: " + "; ".join(o.short() for o in ev.requests))
    if ev.presence:
        ev_text.append("presence nearby: " + "; ".join(o.short() for o in ev.presence))
    return f"{obs.entity_id} — {obs.short()}. Flagged because: {'; '.join(cand.reasons)}." + (
        f" Evidence: {' | '.join(ev_text)}." if ev_text else " No related requests or presence found."
    )


class JudgeEvents:
    """Judges batches of candidates."""

    def __init__(self, house: House, memory: Memory, ask: AskAI, look: Look, talk_back: TalkBack, emit: Emit) -> None:
        """Wire to the house, memory, the LLM, camera looks, talk-back and Deliver."""
        self.house = house
        self.memory = memory
        self.ask = ask
        self.look = look
        self.talk_back = talk_back
        self.emit = emit

    def fall_back(self, job: Job, why: str) -> None:
        """Hand the serious candidates to Deliver as plain advisories."""
        for finding in fallback_findings(job.items, why, self.house.profile):
            self.emit(finding, from_llm=False)

    async def __call__(self, job: Job, *, late: bool = False) -> None:
        """Judge one batch."""
        seen: list[dict[str, Any]] = []
        if job.looks:
            results = await asyncio.gather(*(self.look(cam, kind) for cam, kind in job.looks))
            seen = [r for r in results if r]
        items_text = [describe(c) for c in job.items]
        allowed = {c.obs.entity_id for c in job.items}
        instructions = build_instructions(
            task="Events to judge",
            persona=self.house.options.get(CONF_PERSONA) or DEFAULT_PERSONA,
            house_notes=self.house.options.get(CONF_HOUSE_NOTES, ""),
            context=right_now(self.house),
            items=items_text,
            recent=recent_lines(self.memory),
            feedback=feedback_lines(self.memory, allowed),
            guidance=guidance_lines(self.memory),
            seen=[f"{s['camera_name']}: {s['description']}" for s in seen],
        )
        answer = await self.ask("House Watch triage", instructions, struct=structure())
        if answer is None:
            self.fall_back(job, "LLM unavailable")
            return
        verdict = validate(answer, allowed)
        if verdict is None:
            _LOGGER.debug("House Watch: unusable LLM answer: %s", answer)
            self.fall_back(job, "LLM answer unusable")
            return
        finding: Finding | None = finding_from_verdict(
            verdict,
            "triage",
            evidence={"items": items_text, "evidence": job.items[0].evidence.summary(), "seen": seen},
            default_ids=[c.obs.entity_id for c in job.items],
            profile=self.house.profile,
            shadow=self.house.settings.switches["shadow_mode"],
            latency=self.ask.last_latency,
        )
        if finding is None:
            return
        self.emit(finding, from_llm=True, late=late)
        if seen and not late:
            await self.talk_back(finding, seen)
