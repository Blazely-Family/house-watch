"""Judge node: judge the situation review.

In:  a review Job: lines describing things on, open or running longer than
     usual (from review/), and their entity ids.
Out: at most one Finding (the single most important thing), handed to Deliver.

If the model doesn't answer, or answers badly, nothing happens: the review
runs again in a few minutes.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from ..const import CONF_HOUSE_NOTES, CONF_PERSONA, DEFAULT_PERSONA
from .context import earlier_lines, feedback_lines, guidance_lines, recent_lines, right_now
from .finding_from_verdict import finding_from_verdict
from .jobs import Job
from .prompt import build_instructions, structure
from .validate import validate

if TYPE_CHECKING:
    from ..house import House
    from ..memory import Memory
    from .ask import AskAI

RECENT_MINUTES = 15


class JudgeReview:
    """Judges the long-running situation."""

    def __init__(self, house: House, memory: Memory, ask: AskAI, emit: Callable[..., None]) -> None:
        """Wire to the house, memory, the LLM and Deliver."""
        self.house = house
        self.memory = memory
        self.ask = ask
        self.emit = emit

    async def __call__(self, job: Job) -> None:
        """Pick the most important long-running thing, or ignore them all."""
        instructions = build_instructions(
            task="Things on, open or running longer than usual (pick the single most important, or ignore)",
            persona=self.house.options.get(CONF_PERSONA) or DEFAULT_PERSONA,
            house_notes=self.house.options.get(CONF_HOUSE_NOTES, ""),
            context=right_now(self.house),
            items=job.lines,
            recent=recent_lines(self.memory, RECENT_MINUTES),
            feedback=feedback_lines(self.memory, set(job.entity_ids)),
            guidance=guidance_lines(self.memory),
            earlier=earlier_lines(self.memory, set(job.entity_ids)),
        )
        answer = await self.ask("House Watch situation review", instructions, struct=structure())
        if answer is None:
            return
        verdict = validate(answer, set(job.entity_ids))
        if verdict is None:
            return
        finding = finding_from_verdict(
            verdict,
            "review",
            evidence={"items": job.lines},
            default_ids=[],
            profile=self.house.profile,
            shadow=self.house.settings.switches["shadow_mode"],
            latency=self.ask.last_latency,
        )
        if finding is not None:
            self.emit(finding, from_llm=True)
