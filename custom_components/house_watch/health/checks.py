"""Health node: check every part House Watch depends on.

In:  the house, the LLM caller, the job queue, the batcher, bootstrap
     state, the baseline and when the last event arrived.
Out: ("ok" | "degraded" | "failed", details). details["problems"] lists
     what's wrong in plain words; one problem is degraded, more is failed.

Checks: the language model answers; the announcement script or TTS exists;
not every speaker is offline; judgements aren't piling up; the workers are
alive; the house has reported something in the last half hour.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from homeassistant.const import STATE_UNAVAILABLE

from ..const import CONF_AI_TASK_ENTITY, CONF_ANNOUNCE_SCRIPT, CONF_SPEAKERS, CONF_TTS_ENTITY
from ..house import House

MAX_QUEUE = 10
QUIET_HOUSE_SECONDS = 1800


@dataclass(slots=True)
class Vitals:
    """The facts the checks need from the rest of House Watch."""

    llm_available: bool | None
    llm_latency: float | None
    queue_depth: int
    workers_stopped: bool
    bootstrap_state: str
    baseline_entities: int
    last_event_ts: float | None


def check_health(house: House, vitals: Vitals) -> tuple[str, dict[str, Any]]:
    """Overall health and per-check detail."""
    checks: dict[str, Any] = {}
    problems: list[str] = []
    ai = house.options.get(CONF_AI_TASK_ENTITY)
    if not ai:
        checks["llm"] = "not configured"
    elif not house.settings.switches["llm_triage"]:
        checks["llm"] = "switched off"
    else:
        st = house.state(ai)
        if st in (None, STATE_UNAVAILABLE) or vitals.llm_available is False:
            checks["llm"] = "unavailable"
            problems.append("the language model isn't answering")
        else:
            checks["llm"] = "ok"
    checks["llm_latency_s"] = vitals.llm_latency
    speak_target = house.options.get(CONF_ANNOUNCE_SCRIPT) or house.options.get(CONF_TTS_ENTITY)
    checks["speaking"] = "configured" if speak_target else "not configured"
    if speak_target and house.state(speak_target) in (None, STATE_UNAVAILABLE):
        checks["speaking"] = "unavailable"
        problems.append("announcements are unavailable")
    speakers = house.options.get(CONF_SPEAKERS) or []
    offline = [s for s in speakers if house.state(s) in (None, STATE_UNAVAILABLE)]
    checks["speakers_offline"] = offline
    if speakers and len(offline) == len(speakers):
        problems.append("every announcement speaker is offline")
    checks["queue_depth"] = vitals.queue_depth
    if vitals.queue_depth > MAX_QUEUE:
        problems.append("judgements are queuing up")
    if vitals.workers_stopped:
        problems.append("the judging worker has stopped")
    checks["baseline"] = vitals.bootstrap_state
    checks["baseline_entities"] = vitals.baseline_entities
    age = None if vitals.last_event_ts is None else int(time.time() - vitals.last_event_ts)
    checks["seconds_since_last_event"] = age
    if age is not None and age > QUIET_HOUSE_SECONDS:
        problems.append("no events from the house for over half an hour")
    checks["problems"] = problems
    state = "ok" if not problems else ("degraded" if len(problems) == 1 else "failed")
    return state, checks
