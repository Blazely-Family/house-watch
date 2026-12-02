"""Judge stage: ask the local language model whether candidates matter.

In:  Jobs from the queue (judge/jobs.py).
Out: Findings, handed to Deliver.

* judge_events.py: a batch of candidates (with camera looks first).
* judge_review.py: things on or open longer than usual.
* fallback.py:     no LLM, so only the clearest cases, plainly worded.

All model calls go through judge/ask.py; answers are checked by
judge/validate.py before anything acts on them.
"""
