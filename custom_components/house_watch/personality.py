"""Personality: a nightly phrase bank, picked without repeating. No HA imports.

Lines are written by the LLM overnight, not at alert time, so speaking stays
instant and works with the LLM offline. Each line has fact slots ({name},
{minutes}, {state}) that are filled at delivery, so the facts are always
exact. Lines are validated before they are kept; anything odd is dropped and
the plain template is used instead.

Danger stays plain: the first alert about something is always the plain
facts. Personality is for advisories and repeat reminders, where the
household already knows the facts and a fresh line keeps them listening.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from typing import Any

STYLES = ["off", "mild", "cheeky", "snarky"]
DEFAULT_STYLE = "mild"
STYLE_HINTS = {
    "mild": "warm and lightly witty",
    "cheeky": "playful and cheeky, gentle teasing",
    "snarky": "dry and snarky, deadpan sarcasm, never mean",
}
TIERS = ("first", "repeat")
MAX_WORDS = 20
LINES_PER_TIER = 8
RECENT_MEMORY = 5
SLOT_RE = re.compile(r"\{(\w+)\}")
ALLOWED_SLOTS = {"name", "minutes", "state", "count"}
# Panels are heard by children; anything here voids the line.
BLOCKED_WORDS = {
    "arse",
    "ass",
    "bastard",
    "bitch",
    "bloody",
    "bollocks",
    "crap",
    "damn",
    "dick",
    "fuck",
    "hell",
    "idiot",
    "piss",
    "shit",
    "stupid",
}


def clean_line(line: Any, required: set[str]) -> str | None:
    """Return the line if it is safe to keep, else None."""
    if not isinstance(line, str):
        return None
    text = " ".join(line.split()).strip().strip('"').strip()
    if not text or len(text.split(" ")) > MAX_WORDS:
        return None
    slots = set(SLOT_RE.findall(text))
    if not required <= slots or slots - ALLOWED_SLOTS:
        return None
    words = {w.lower() for w in re.findall(r"[A-Za-z']+", SLOT_RE.sub("", text))}
    if words & BLOCKED_WORDS:
        return None
    try:
        text.format(name="x", minutes=1, state="x", count=1)
    except (KeyError, IndexError, ValueError):
        return None
    return text


def fill(line: str, *, name: str, minutes: float, state: str, count: int) -> str:
    """Put the facts into a line."""
    return line.format(name=name, minutes=int(minutes), state=state, count=count)


def tier_for(count_this_week: int) -> str:
    """First few times get the 'first' tier; after that, 'repeat' lines."""
    return "repeat" if count_this_week >= 3 else "first"


@dataclass
class PhraseBank:
    """Lines per situation key and tier, plus what was said recently."""

    lines: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    recent: dict[str, list[str]] = field(default_factory=dict)
    style: str = ""
    built_at: float | None = None

    def set_lines(self, key: str, tier: str, raw: list[Any], required: set[str]) -> int:
        """Validate and store lines; returns how many were kept."""
        kept: list[str] = []
        for line in raw:
            clean = clean_line(line, required)
            if clean and clean not in kept:
                kept.append(clean)
        if kept:
            self.lines.setdefault(key, {})[tier] = kept[:LINES_PER_TIER]
        return len(kept)

    def pick(self, key: str, tier: str, rng: random.Random | None = None) -> str | None:
        """Pick a line not heard recently, or None to use the plain template."""
        options = self.lines.get(key, {}).get(tier) or self.lines.get(key, {}).get("first") or []
        if not options:
            return None
        recent = self.recent.get(key, [])
        fresh = [line for line in options if line not in recent] or options
        choice = (rng or random).choice(fresh)
        self.recent[key] = ([*recent, choice])[-RECENT_MEMORY:]
        return choice

    def prune(self, keep: set[str]) -> None:
        """Forget situations that no longer exist."""
        for key in list(self.lines):
            if key not in keep:
                self.lines.pop(key, None)
                self.recent.pop(key, None)

    def to_dict(self) -> dict[str, Any]:
        """Serialise."""
        return {"lines": self.lines, "recent": self.recent, "style": self.style, "built_at": self.built_at}

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> PhraseBank:
        """Restore."""
        data = data or {}
        return cls(
            lines={k: {t: list(v) for t, v in tiers.items()} for k, tiers in data.get("lines", {}).items()},
            recent={k: list(v) for k, v in data.get("recent", {}).items()},
            style=data.get("style", ""),
            built_at=data.get("built_at"),
        )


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
