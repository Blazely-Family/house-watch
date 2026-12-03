"""Patrol gate: check what the model answered before anything is kept. No Home Assistant imports.

In:  the model's raw answer, the subjects this look was about, and the
     numbers of the notes the model was shown.
Out: an Answer (verdict, headline, reason, what it is about, the new notes
     with the subjects each is filed under, the notes the model agreed and
     disagreed with), or None when the answer is unusable.

What is checked:

* the verdict is one of the four, and anything but "ignore" has a headline
  (capped at 25 words);
* a note is filed only under subjects from this look. The model names them before
  a colon ("Back Door, weekday mornings: usually opens a few times after
  7"); a subject the model names that isn't on the list is dropped, and a note
  that names none is filed under the subjects its own words mention. A note
  that ends up under nothing isn't kept;
* a note with a clock time in it ("at 16:47") is a diary entry, not
  something learned, and isn't kept;
* at most MAX_NEW_NOTES notes per look;
* the model can only agree or disagree with notes the model was shown, and not both.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..const import SEVERITIES, SEVERITY_IGNORE
from .notebook import plain

MAX_HEADLINE_WORDS = 25
MAX_NEW_NOTES = 3
_CLOCK = re.compile(r"\b\d{1,2}[:.]\d{2}\b")
_NOTE_ID = re.compile(r"\bn\d+\b", re.IGNORECASE)
_SPLIT = re.compile(r"[,;/]")


@dataclass(slots=True)
class Answer:
    """What the model said about one look, cleaned up."""

    verdict: str
    headline: str = ""
    reason: str = ""
    about: list[str] = field(default_factory=list)  # subjects, as named on the list
    notes: list[tuple[str, list[str]]] = field(default_factory=list)  # (text, the subjects it is filed under)
    agree: set[str] = field(default_factory=set)
    disagree: set[str] = field(default_factory=set)


def _strings(raw: Any) -> list[str]:
    if isinstance(raw, str):
        raw = [raw]
    return [str(item).strip() for item in raw or [] if str(item).strip()]


def _mentioned(text: str, by_plain: dict[str, str]) -> list[str]:
    """The subjects whose names appear in the text as whole words."""
    low = f" {plain(re.sub(r'[^\w\s’\']', ' ', text))} "
    return [name for key, name in by_plain.items() if len(key) >= 3 and f" {key} " in low]


def file_note(raw: str, by_plain: dict[str, str]) -> tuple[str, list[str]] | None:
    """One note as (text, subjects), or None when it can't be filed."""
    head, colon, body = raw.partition(":")
    named = [by_plain[plain(part)] for part in _SPLIT.split(head) if plain(part) in by_plain] if colon else []
    text = body.strip() if named else raw.strip()
    subjects = list(dict.fromkeys(named or _mentioned(text, by_plain)))
    if not text or not subjects or _CLOCK.search(text):
        return None
    return text, subjects


def _ids(raw: Any, shown: set[str]) -> set[str]:
    found = {m.lower() for item in _strings(raw) for m in _NOTE_ID.findall(item)}
    return found & shown


def read_answer(answer: Any, subjects: list[str], shown_notes: set[str]) -> Answer | None:
    """A clean Answer, or None if the model's answer is unusable."""
    if not isinstance(answer, dict):
        return None
    verdict = str(answer.get("verdict", "")).strip().lower()
    if verdict not in SEVERITIES:
        return None
    headline = " ".join(str(answer.get("headline") or "").split())
    if not headline and verdict != SEVERITY_IGNORE:
        return None
    words = headline.split(" ")
    if len(words) > MAX_HEADLINE_WORDS:
        headline = " ".join(words[:MAX_HEADLINE_WORDS]) + "..."
    by_plain = {plain(name): name for name in subjects}
    notes = [filed for raw in _strings(answer.get("notes")) if (filed := file_note(raw, by_plain)) is not None]
    agree, disagree = _ids(answer.get("agree"), shown_notes), _ids(answer.get("disagree"), shown_notes)
    return Answer(
        verdict=verdict,
        headline=headline,
        reason=" ".join(str(answer.get("reason") or "").split())[:500],
        about=[by_plain[plain(name)] for name in _strings(answer.get("about")) if plain(name) in by_plain],
        notes=notes[:MAX_NEW_NOTES],
        agree=agree - disagree,
        disagree=disagree - agree,
    )
