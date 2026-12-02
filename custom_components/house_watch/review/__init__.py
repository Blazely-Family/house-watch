"""Situation review: every few minutes, look at what's been on or open too long.

Each check takes a Held (an entity, its state and info, and how long it has
held that state) and returns a line for the model, or None. The first check
that writes a line wins (see review/situation_review.py).
"""
