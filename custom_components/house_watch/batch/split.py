"""Batch node: split a burst into chunks the model can handle.

In:  every candidate gathered in the last 20 seconds.
Out: chunks of at most 12. A busy burst becomes several judgements, never a
     truncated one.
"""

from __future__ import annotations

from ..models import Candidate

BATCH_SIZE = 12


def split(pending: list[Candidate]) -> list[list[Candidate]]:
    """Chunks of at most BATCH_SIZE, in arrival order."""
    return [pending[start : start + BATCH_SIZE] for start in range(0, len(pending), BATCH_SIZE)]
