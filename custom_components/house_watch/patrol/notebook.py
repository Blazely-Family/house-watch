"""Patrol data: the model's notebook. No Home Assistant imports.

A note is one thing the model has learned about this house ("The back door
usually opens a few times after 7 on weekday mornings"), written once and
filed under every subject it is about: a door, a room, a time of day, the
weather. Code keeps the book; the model only writes in it.

* write:     add a note under its subjects. Writing a note that is already
             there counts as it holding again; one the household struck out
             is not written back.
* pages:     the notes filed under any of these subjects, most proven first.
             These are what the model is handed on a look.
* agree / disagree: the model said what just happened fits a note, or goes against
             it. Each is counted once per day, so a note that "held on 9
             days" really was seen on nine different days.
* tidy:      drop a note that never held again within a week of being
             written, and one that has gone wrong more often than right.
* strike / keep_only: the household removes a note; it is remembered so the model
             is told not to write it again.

A subject holds at most MAX_PER_SUBJECT notes; past that the least proven
one makes way.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

MAX_NOTE_CHARS = 200
MAX_PER_SUBJECT = 8
MAX_NOTES = 300
MAX_PAGE_NOTES = 30
MAX_STRUCK = 50
UNPROVEN_DAYS = 7  # a note that has only held on the day it was written is dropped after this long
WRONG_AT_LEAST = 3  # ...and one that has gone against the facts this many days, and more often than it held


def plain(text: str) -> str:
    """A name with case, spacing and the style of apostrophe ignored."""
    return " ".join(text.lower().replace("’", "'").split())


@dataclass(slots=True)
class Note:
    """One thing the model has learned, and how well it has held up."""

    id: str  # "n12"
    text: str
    subjects: list[str]  # the things it is filed under, as they were named
    written: float
    held: int = 1  # the number of days it has held, counting the day it was written
    against: int = 0  # the number of days something went against it
    held_on: str = ""  # the last day it held (ISO date), so a day counts once
    against_on: str = ""

    def about(self, wanted: set[str]) -> bool:
        """True when it is filed under any of these subjects (plain names)."""
        return any(plain(subject) in wanted for subject in self.subjects)

    def strength(self) -> tuple[int, float]:
        """How proven it is: days held less days against; of two the same, the newer is the stronger."""
        return self.held - self.against, self.written

    def line(self) -> str:
        """The note as the model reads it: its number, what it is filed under, and its record."""
        if self.held <= 1 and not self.against:
            record = "new, not proven yet"
        else:
            record = f"held on {self.held} days"
            if self.against:
                record += f", went wrong on {self.against}"
        return f"[{self.id}] {', '.join(self.subjects)}: {self.text} ({record})"


@dataclass(slots=True)
class Notebook:
    """Every note, and the ones the household struck out."""

    notes: list[Note] = field(default_factory=list)
    struck: list[dict[str, Any]] = field(default_factory=list)  # {"text": ..., "subjects": [...]}
    next_id: int = 1

    # ---- reading --------------------------------------------------------

    def pages(self, subjects: list[str]) -> list[Note]:
        """The notes about any of these subjects, most proven first."""
        wanted = {plain(s) for s in subjects}
        found = [note for note in self.notes if note.about(wanted)]
        return sorted(found, key=Note.strength, reverse=True)[:MAX_PAGE_NOTES]

    def struck_about(self, subjects: list[str]) -> list[str]:
        """Notes the household struck out that were about any of these subjects."""
        wanted = {plain(s) for s in subjects}
        return [item["text"] for item in self.struck if wanted & {plain(s) for s in item.get("subjects", [])}]

    def find(self, note_id: str) -> Note | None:
        """A note by its number."""
        return next((note for note in self.notes if note.id == note_id), None)

    # ---- writing --------------------------------------------------------

    def write(self, text: str, subjects: list[str], now: float, day: str) -> Note | None:
        """File a new note. Returns it, or None when it wasn't written (empty, struck out, or already there)."""
        text = " ".join(text.split())[:MAX_NOTE_CHARS]
        subjects = list(dict.fromkeys(s for s in subjects if s.strip()))
        if not text or not subjects:
            return None
        same = plain(text)
        if any(plain(item["text"]) == same for item in self.struck):
            return None
        for note in self.notes:
            if plain(note.text) == same:
                self._count(note, day, held=True)
                note.subjects = list(dict.fromkeys(note.subjects + subjects))
                return None
        note = Note(id=f"n{self.next_id}", text=text, subjects=subjects, written=now, held_on=day)
        self.next_id += 1
        self.notes.append(note)
        self._make_room(note)
        return note

    def agree(self, note_ids: set[str], day: str) -> None:
        """What happened fits these notes: each holds for today."""
        for note in self.notes:
            if note.id in note_ids:
                self._count(note, day, held=True)

    def disagree(self, note_ids: set[str], day: str) -> None:
        """What happened goes against these notes."""
        for note in self.notes:
            if note.id in note_ids:
                self._count(note, day, held=False)

    def tidy(self, now: float) -> list[Note]:
        """Drop notes that never proved themselves or have gone wrong too often. Returns the dropped ones."""
        dropped = []
        for note in list(self.notes):
            unproven = note.held <= 1 and now - note.written > UNPROVEN_DAYS * 86400
            wrong = note.against >= WRONG_AT_LEAST and note.against > note.held
            if unproven or wrong:
                self.notes.remove(note)
                dropped.append(note)
        return dropped

    def strike(self, note_id: str) -> Note | None:
        """The household removes a note. It is remembered, so it isn't written again."""
        note = self.find(note_id)
        if note is None:
            return None
        self.notes.remove(note)
        self.struck.append({"text": note.text, "subjects": list(note.subjects)})
        del self.struck[:-MAX_STRUCK]
        return note

    def keep_only(self, note_ids: set[str]) -> list[Note]:
        """Strike every note not in this set (from Configure). Returns the struck ones."""
        gone = [note for note in self.notes if note.id not in note_ids]
        return [struck for note in gone if (struck := self.strike(note.id)) is not None]

    def _count(self, note: Note, day: str, *, held: bool) -> None:
        if held and note.held_on != day:
            note.held, note.held_on = note.held + 1, day
        elif not held and note.against_on != day:
            note.against, note.against_on = note.against + 1, day

    def _make_room(self, new: Note) -> None:
        """Keep each subject, and the whole book, within its limit: the least proven note makes way."""
        for subject in new.subjects:
            under = [n for n in self.notes if n is not new and n.about({plain(subject)})]
            if len(under) >= MAX_PER_SUBJECT:
                self.notes.remove(min(under, key=Note.strength))
        while len(self.notes) > MAX_NOTES:
            self.notes.remove(min((n for n in self.notes if n is not new), key=Note.strength))

    # ---- persistence ----------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """Serialise for storage."""
        return {"notes": [asdict(note) for note in self.notes], "struck": self.struck, "next_id": self.next_id}

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> Notebook:
        """Restore from storage, ignoring unknown keys."""
        book = cls()
        if not data:
            return book
        for item in data.get("notes", []):
            known = {k: v for k, v in item.items() if k in Note.__dataclass_fields__}
            book.notes.append(Note(**known))
        book.struck = list(data.get("struck", []))
        book.next_id = int(data.get("next_id", len(book.notes) + 1))
        return book
