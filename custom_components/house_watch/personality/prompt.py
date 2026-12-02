"""Personality node: the instructions for writing one rule's lines. No HA imports.

In:  the situation in words, its plain version, the style and persona.
Out: instructions and the answer structure (first and repeat tiers).
"""

from __future__ import annotations

from typing import Any

from .phrase_bank import DEFAULT_STYLE, LINES_PER_TIER, STYLE_HINTS


def bank_structure() -> dict[str, Any]:
    """AI Task structure for one situation's lines."""
    return {
        "first": {
            "description": f"{LINES_PER_TIER} lines for the first time today.",
            "required": True,
            "selector": {"text": {"multiple": True}},
        },
        "repeat": {
            "description": f"{LINES_PER_TIER} lines for when it keeps happening.",
            "required": True,
            "selector": {"text": {"multiple": True}},
        },
    }


def bank_instructions(*, situation: str, plain: str, style: str, persona: str) -> str:
    """Instructions for writing one situation's lines."""
    hint = STYLE_HINTS.get(style, STYLE_HINTS[DEFAULT_STYLE])
    return (
        "Write short spoken announcements for a family home's wall panels.\n"
        f"Situation: {situation}\n"
        f"Plain version: {plain}\n"
        f"Voice: {persona} Tone: {hint}.\n"
        "Rules: each line at most 20 words; it must contain the placeholder {name} "
        "exactly as written (curly braces), and may use {minutes} (minutes so far) "
        "and {count} (times this week). No other placeholders. Say the fact in the "
        "first few words. Family friendly: no swearing, no insults, nothing a child "
        "shouldn't hear. Vary the wording; don't start every line the same way.\n"
        "'first' lines are for the first time today; 'repeat' lines are for when "
        "it keeps happening and can acknowledge that."
    )
