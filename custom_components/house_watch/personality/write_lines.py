"""Personality loop: write the phrase bank, overnight.

In:  the always-tell-me rules, the style and persona.
Out: memory.bank filled with checked lines for each rule (first and repeat
     tiers); lines for deleted rules are dropped.

Runs at 3:17 AM, and soon after a new rule appears, as a low-priority job,
so nothing waits on the model at alert time. Each line must keep its {name}
slot, be at most 20 words and be family-safe (personality/phrase_bank.py).
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from ..const import CONF_PERSONA, DEFAULT_PERSONA
from ..rules.rule import AlwaysRule
from .prompt import bank_instructions, bank_structure

if TYPE_CHECKING:
    from ..house import House
    from ..judge.ask import AskAI
    from ..memory import Memory

BANK_TIMEOUT = 120


def describe_rule(rule: AlwaysRule) -> str:
    """The rule's situation in words, for the prompt."""
    parts = [f"'{rule.title}': something is {' or '.join(rule.states)}"]
    if rule.only_when_dark:
        parts.append("after dark")
    if rule.for_minutes:
        parts.append(f"for at least {int(rule.for_minutes)} minutes")
    return " ".join(parts)


async def write_lines(house: House, memory: Memory, ask: AskAI, rules: list[AlwaysRule]) -> None:
    """Ask for fresh lines for every rule, and keep the ones that pass the checks."""
    persona = house.options.get(CONF_PERSONA) or DEFAULT_PERSONA
    style = house.settings.style
    for rule in rules:
        plain = rule.headline("{name}", rule.states[0], max(rule.for_minutes, 1))
        answer = await ask(
            "House Watch phrase bank",
            bank_instructions(situation=describe_rule(rule), plain=plain, style=style, persona=persona),
            struct=bank_structure(),
            timeout=BANK_TIMEOUT,
        )
        if not isinstance(answer, dict):
            continue
        for tier in ("first", "repeat"):
            raw = answer.get(tier) or []
            memory.bank.set_lines(rule.rule_id, tier, raw if isinstance(raw, list) else [raw], {"name"})
    memory.bank.prune({r.rule_id for r in rules})
    memory.bank.style = style
    memory.bank.built_at = time.time()
    memory.save_later()
