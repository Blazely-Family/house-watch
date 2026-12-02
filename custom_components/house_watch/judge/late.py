"""Judge node: did this judgement take too long to be worth speaking?

In:  when the job was created, and the Late-speaking limit setting.
Out: True when the answer arrives later than the limit plus the 20 s batching wait.

Late judgements are still made, recorded and pushed; deliver/too_late.py
just stops them being spoken.
"""

from __future__ import annotations

import time

from ..batch.batcher import COALESCE_SECONDS


def is_late(created: float, stale_after: float) -> bool:
    """True when the job has waited longer than the limit."""
    return time.time() - created > stale_after + COALESCE_SECONDS
