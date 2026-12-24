"""Judge node: how long one LLM call may take.

In:  the call's normal limit (seconds), whether the model has answered
     since it last failed (`warm`), and the warm-up limit (seconds).
Out: the limit to use for this call, in seconds.

A model that has just restarted has to load before it can answer, and
that can take a minute or more. If House Watch gives up first, the
connection closes and Ollama throws the half-finished load away, so the
next call starts loading again from scratch and is cut short the same
way. Until the model has answered once, every call gets at least the
warm-up limit, so a load can finish. After that, calls go back to their
normal limits.
"""

from __future__ import annotations


def time_limit(normal: float, *, warm: bool, warm_up: float) -> float:
    """The normal limit once the model is warm, else at least the warm-up limit."""
    return normal if warm else max(normal, warm_up)
