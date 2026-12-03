"""Patrol stage: every few minutes the model reads what happened, judges it as a whole, and keeps a notebook.

The detectors (detect/) decide one change at a time whether it is worth a
judgement. The patrol is the other way round: nothing is picked for it.
Everything that happened since its last look is laid out, with the facts
code can work out exactly (where a door leads, whether a walk fits, whether
anyone was seen inside first), and the model reads it the way someone who
lives there would. What it learns goes in its own notebook, filed under the
things it is about, and the pages about what just happened are handed back
on the next look.

    what was seen   feed.py        everything since the last look, with its facts
    -> digest.py    the lines the model reads: repeats folded, the routine summed up
    -> subjects.py  the things this look is about (the folders the model may file under)
    -> notebook.py  its notes, counted by the day; the pages for those subjects
    -> prompt.py    the brief and the answer structure
    -> read_answer.py  check what came back before anything is kept
    -> patrol.py    the runner: when to look, and what to do with the answer

A patrol is recorded, never delivered: nothing the model says here is spoken or
pushed. Only patrol.py imports Home Assistant.
"""
