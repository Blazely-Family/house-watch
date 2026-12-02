"""Judge node: judge a batch of candidates.

In:  a triage Job (candidates, camera looks) and whether it's late.
Out: one Finding handed to Deliver (or fallback advisories when the LLM
     fails), then talk-back if the cameras saw someone.

Wiring, in order: look through the cameras -> describe each candidate with
its reasons and evidence -> build the prompt -> ask -> validate -> second
opinion -> finding -> deliver -> talk back.

The second opinion (judge/second_opinion.py) is only for advise and alert.
An advisory waits for it, since nobody is waiting on an advisory. An alert
is delivered first and checked after: if the second look disagrees, the
alert is stood down (closed, and it stops escalating).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from ..const import CONF_HOUSE_NOTES, CONF_PERSONA, DEFAULT_PERSONA, SEVERITY_ALERT
from ..models import Candidate, Finding
from ..power.observe import LOAD_DOMAIN, METER_DOMAIN
from .context import earlier_lines, feedback_lines, guidance_lines, recent_lines, right_now
from .fallback import fallback_findings
from .finding_from_verdict import finding_from_verdict
from .jobs import Job
from .late import is_late
from .prompt import build_instructions, structure
from .validate import validate

if TYPE_CHECKING:
    from ..deliver.talk_back import TalkBack
    from ..house import House
    from ..memory import Memory
    from ..vision.look import Look
    from .ask import AskAI
    from .second_opinion import SecondOpinion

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
    if not ev_text and obs.domain not in (LOAD_DOMAIN, METER_DOMAIN):
        ev_text.append("no related requests or presence found")
    ev_text += ev.facts
    return f"{obs.entity_id} — {obs.short()}. Flagged because: {'; '.join(cand.reasons)}." + (
        f" Evidence: {' | '.join(ev_text)}." if ev_text else ""
    )


class JudgeEvents:
    """Judges batches of candidates."""

    def __init__(
        self,
        house: House,
        memory: Memory,
        ask: AskAI,
        look: Look,
        talk_back: TalkBack,
        emit: Emit,
        second_opinion: SecondOpinion,
        stand_down: Callable[[Finding], None],
    ) -> None:
        """Wire to the house, memory, the LLM, camera looks, talk-back, Deliver and the second opinion."""
        self.house = house
        self.memory = memory
        self.ask = ask
        self.look = look
        self.talk_back = talk_back
        self.emit = emit
        self.second_opinion = second_opinion
        self.stand_down = stand_down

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
            earlier=earlier_lines(self.memory, allowed),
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
        # Second opinion: an advisory waits for it; an alert goes out first and is checked after.
        first, opinion = verdict, None
        check = self.second_opinion.wanted(first["verdict"])
        check_after = check and first["verdict"] == SEVERITY_ALERT
        if check and not check_after:
            opinion = await self.second_opinion(instructions, first, allowed)
            verdict = opinion.verdict or first
            late = late or is_late(job.created, self.house.settings.tunables["stale_after"])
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
        if opinion is not None and finding.llm is not None:
            finding.llm["second_opinion"] = opinion.summary(first)
        self.emit(finding, from_llm=True, late=late)
        if seen and not late:
            await self.talk_back(finding, seen)
        if check_after and finding.llm is not None:
            opinion = await self.second_opinion(instructions, first, allowed)
            finding.llm["second_opinion"] = opinion.summary(first)
            if opinion.verdict is not None and opinion.verdict["verdict"] != SEVERITY_ALERT:
                finding.llm["second_opinion"]["stood_down"] = True
                self.stand_down(finding)
            self.memory.save_later()
