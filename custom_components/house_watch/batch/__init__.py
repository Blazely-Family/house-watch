"""Batch stage: gather candidates for a few seconds, then queue them for judging.

In:  candidates (an observation plus the reasons it might matter).
Out: Jobs on the judging queue.

Wiring (batch/batcher.py): early snapshot -> wait 20 s -> split into
chunks of at most 12 -> give each chunk a priority -> queue.
"""
