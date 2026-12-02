"""Rules node: what a rule says when it fires.

In:  the rule, the entity's name and state, minutes in that state, whether
     this is a reminder, how many times this week, the style and phrase bank.
Out: (headline to deliver, plain version for the record).

Danger stays plain: the first alert about something is the bare facts.
Repeats and advisories get a fresh line from the phrase bank so people keep
listening, unless the personality is off or the bank has nothing.
"""

from __future__ import annotations

from ..const import SEVERITY_ALERT
from ..personality.phrase_bank import PhraseBank, fill, tier_for
from .rule import AlwaysRule


def headline(
    rule: AlwaysRule,
    *,
    name: str,
    state: str,
    minutes: float,
    reminder: bool,
    count: int,
    style: str,
    bank: PhraseBank,
) -> tuple[str, str]:
    """The line to deliver, and the plain facts."""
    plain = rule.headline(name, state, minutes)
    if style != "off" and (reminder or rule.severity != SEVERITY_ALERT):
        line = bank.pick(rule.rule_id, tier_for(count))
        if line:
            return fill(line, name=name, minutes=minutes, state=state, count=count), plain
    return plain, plain
