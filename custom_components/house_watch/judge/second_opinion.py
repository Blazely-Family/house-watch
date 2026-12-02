"""Judge node: a second, slower opinion on anything worth telling someone.

In:  the brief the fast model was given, its verdict, and the entities it
     may name.
Out: an Opinion: the thinking model's verdict (checked by judge/validate.py),
     or none when it ran out of time or gave nothing usable, in which case
     the first answer stands. A verdict that comes back with no headline
     keeps the first headline.

Thinking is rationed by the clock, not switched on for everything. Only
"advise" and "alert" verdicts get a second look, and only for as long as
the Second opinion time limit allows. An advisory waits for it; an alert is
spoken first and checked after (judge/judge_events.py).

The entity picked in Configure can be either kind:

* an AI Task (thinking switched on): answers in the same fixed structure;
* a conversation agent: can also use the House Watch lookup tools (history,
  what else changed then, how often) before it answers, and must finish
  with one line: "VERDICT: <verdict> | <headline> | <reason>".
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..const import CONF_SECOND_OPINION, SEVERITY_ADVISE, SEVERITY_ALERT
from .prompt import structure
from .validate import validate

if TYPE_CHECKING:
    from ..house import House
    from .ask import AskAI

AGREED = "agreed"
CHANGED = "changed the verdict"
OUT_OF_TIME = "ran out of time"
UNUSABLE = "no usable answer"
VERDICT_MARK = "VERDICT:"

CHECK = """\
## Second look
A fast first pass judged this as:
- verdict: {verdict}
- headline: {headline}
- reason: {reason}

You have longer to think. Check that judgement against everything above:
what changed just before, how often this has happened, your earlier
findings, and what the household has said. Confirm it or correct it. Keep
the same dedupe key ({dedupe_key}) unless it is wrong.
"""

WITH_TOOLS = """\
You may use your House Watch tools to look things up first: one sensor's
history, what else changed around that moment, how often something happens.
Then finish with exactly one line in this form and nothing after it:
VERDICT: <ignore, log, advise or alert> | <headline, at most 25 words> | <reason, one or two sentences>
"""


@dataclass(slots=True)
class Opinion:
    """What the second look came back with."""

    verdict: dict[str, Any] | None  # a clean verdict, or None when the first answer stands
    outcome: str  # AGREED, CHANGED, OUT_OF_TIME or UNUSABLE
    seconds: float

    def summary(self, first: dict[str, Any]) -> dict[str, Any]:
        """For the finding's record, so chat can say what the second look thought."""
        out: dict[str, Any] = {"outcome": self.outcome, "seconds": self.seconds, "first_verdict": first["verdict"]}
        if self.verdict is not None:
            out |= {"verdict": self.verdict["verdict"], "reason": self.verdict["reason"]}
        return out


def parse_verdict_line(text: str, first: dict[str, Any]) -> dict[str, Any] | None:
    """The answer dict from a conversation agent's final "VERDICT: a | b | c" line, or None."""
    for line in reversed(text.splitlines()):
        if VERDICT_MARK in line:
            parts = [p.strip(" *`") for p in line.split(VERDICT_MARK, 1)[1].split("|", 2)]
            if len(parts) < 2:
                return None
            return {
                "verdict": parts[0].lower(),
                "headline": parts[1],
                "reason": parts[2] if len(parts) > 2 else "",
                "entity_ids": first["entity_ids"],
                "dedupe_key": first["dedupe_key"],
            }
    return None


class SecondOpinion:
    """Asks the thinking model to check a verdict, within a time limit."""

    def __init__(self, house: House, ask: AskAI) -> None:
        """Wire to the house (settings) and the LLM."""
        self.house = house
        self.ask = ask

    def wanted(self, severity: str) -> bool:
        """True for advise and alert, when the switch is on and an entity is picked."""
        return bool(
            severity in (SEVERITY_ADVISE, SEVERITY_ALERT)
            and self.house.settings.switches["second_opinion"]
            and self.house.options.get(CONF_SECOND_OPINION)
        )

    async def __call__(self, brief: str, first: dict[str, Any], allowed: set[str]) -> Opinion:
        """Ask once, within the time limit."""
        entity_id = str(self.house.options[CONF_SECOND_OPINION])
        limit = self.house.settings.tunables["second_opinion_seconds"]
        text = brief + "\n" + CHECK.format(**first)
        started = time.monotonic()
        if entity_id.startswith("conversation."):
            said = await self.ask.converse(entity_id, text + "\n" + WITH_TOOLS, timeout=limit)
            answer = parse_verdict_line(said, first) if said else None
        else:
            answer = await self.ask(
                "House Watch second opinion",
                text,
                struct=structure(),
                timeout=limit,
                entity_id=entity_id,
                optional=True,
            )
            if isinstance(answer, dict) and not answer.get("dedupe_key"):
                answer["dedupe_key"] = first["dedupe_key"]
        # A model that stands a verdict down often leaves the headline blank ("nothing to say").
        # The verdict is still good, so keep the first headline rather than throw the answer away.
        if isinstance(answer, dict) and not str(answer.get("headline") or "").strip():
            answer["headline"] = first["headline"]
        seconds = round(time.monotonic() - started, 1)
        verdict = validate(answer, allowed) if answer is not None else None
        if verdict is None:
            return Opinion(None, OUT_OF_TIME if seconds >= limit - 0.5 else UNUSABLE, seconds)
        if not verdict["entity_ids"]:
            verdict["entity_ids"] = first["entity_ids"]
        return Opinion(verdict, AGREED if verdict["verdict"] == first["verdict"] else CHANGED, seconds)
