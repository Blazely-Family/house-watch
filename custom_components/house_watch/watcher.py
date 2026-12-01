"""The House Watch runtime: listens, learns, judges and delivers."""

from __future__ import annotations

import asyncio
import bisect
import contextlib
import logging
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_STATE_CHANGED, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .baseline import RESTING_STATES, Baseline
from .const import (
    ACTION_PREFIX,
    BASELINE_DAYS,
    CONF_AI_TASK_ENTITY,
    CONF_ALARM_PANEL,
    CONF_ANNOUNCE_SCRIPT,
    CONF_DARK_ENTITY,
    CONF_HOUSE_NOTES,
    CONF_IGNORE_LABEL,
    CONF_KNOWN_PLATES,
    CONF_NOTIFY_SERVICES,
    CONF_PERSONA,
    CONF_PERSONS,
    CONF_SPEAKERS,
    CONF_TTS_ENTITY,
    DEFAULT_IGNORE_LABEL,
    DEFAULT_PERSONA,
    DOMAIN,
    IGNORED_DOMAINS,
    MAX_RECORDS,
    NUMERIC_DEVICE_CLASSES,
    OPENING_DEVICE_CLASSES,
    PROFILE_AUTO,
    PROFILE_AWAY,
    PROFILE_NIGHT,
    SEVERITIES,
    SEVERITY_ADVISE,
    SEVERITY_ALERT,
    SEVERITY_IGNORE,
    SEVERITY_LOG,
    SIGNAL_UPDATE,
    STORAGE_VERSION,
    SUBENTRY_ALWAYS_RULE,
    SWITCHES,
    TIMELINE_SECONDS,
    TUNABLES,
    WATCHED_DOMAINS,
)
from .evidence import gather, is_opening, is_presence
from .models import Evidence, Finding, Observation
from .policy import Route, effective_profile, route
from .rules import AlwaysRule
from .triage import build_instructions, structure, validate

_LOGGER = logging.getLogger(__name__)

EVIDENCE_ONLY_DOMAINS = {"button", "input_button", "script"}
KEPT_EVENT_ATTRS = (
    "event_type",
    "result",
    "authentication",
    "license_plate",
    "confidence",
    "actor",
)
COALESCE_SECONDS = 20
RULE_TICK = timedelta(seconds=30)
LLM_TIMEOUT = 45
LLM_FINDING_TTL = 2 * 60 * 60


@dataclass(slots=True)
class _EntityInfo:
    excluded: bool
    name: str
    device_class: str | None
    area_id: str | None
    area_name: str | None
    device_id: str | None


@dataclass(order=True)
class _Job:
    priority: int
    created: float
    kind: str = field(compare=False)  # "triage" | "review"
    items: list[tuple[Observation, list[str], Evidence]] = field(compare=False, default_factory=list)
    lines: list[str] = field(compare=False, default_factory=list)
    entity_ids: list[str] = field(compare=False, default_factory=list)


class Watcher:
    """One House Watch instance."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Set up state; nothing runs until async_start."""
        self.hass = hass
        self.entry = entry
        self.store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self.baseline = Baseline()
        self.records: deque[Finding] = deque(maxlen=MAX_RECORDS)
        self.suppressed: dict[str, float] = {}  # dedupe_key -> until (0 = forever)
        self.plates: dict[str, int] = {}
        self.timeline: deque[Observation] = deque()
        self.switches: dict[str, bool] = dict(SWITCHES)
        self.tunables: dict[str, float] = {k: v[0] for k, v in TUNABLES.items()}
        self.profile_override = PROFILE_AUTO
        self.llm_available: bool | None = None
        self.last_llm_latency: float | None = None
        self.last_event_ts: float | None = None
        self.bootstrap_state = "pending"
        self._cooldowns: dict[str, float] = {}
        self._rule_fired: dict[tuple[str, str], float] = {}
        self._spoken: tuple[str, int] = ("", 0)
        self._pending: list[tuple[Observation, list[str], Evidence]] = []
        self._flush_unsub: Callable[[], None] | None = None
        self._queue: asyncio.PriorityQueue[_Job] = asyncio.PriorityQueue()
        self._unsubs: list[Callable[[], None]] = []
        self._tasks: list[asyncio.Task[Any]] = []
        self._info_cache: dict[str, _EntityInfo] = {}
        self._last_review_sig: str | None = None
        self._zscore_flagged: dict[str, float] = {}
        self._rules: list[AlwaysRule] = []
        self._rule_entities: set[str] = set()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    @property
    def options(self) -> dict[str, Any]:
        """Current options."""
        return dict(self.entry.options)

    @property
    def rules(self) -> list[AlwaysRule]:
        """Always-tell-me rules from the entry's subentries."""
        return [
            AlwaysRule.from_subentry(sub.subentry_id, sub.title, dict(sub.data))
            for sub in self.entry.subentries.values()
            if sub.subentry_type == SUBENTRY_ALWAYS_RULE
        ]

    async def async_start(self) -> None:
        """Load state, subscribe and start background work."""
        data = await self.store.async_load() or {}
        self.baseline = Baseline.from_dict(data.get("baseline"))
        for rec in data.get("records", []):
            self.records.append(Finding.from_dict(rec))
        self.suppressed = dict(data.get("suppressed", {}))
        self.plates = dict(data.get("plates", {}))
        self._rules = self.rules
        self._rule_entities = {e for r in self._rules for e in r.entities}

        self._unsubs.append(self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._on_state_changed))
        self._unsubs.append(self.hass.bus.async_listen("mobile_app_notification_action", self._on_mobile_action))
        self._unsubs.append(self.hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._on_registry_update))
        self._unsubs.append(async_track_time_interval(self.hass, self._tick_rules, RULE_TICK))
        self._unsubs.append(async_track_time_interval(self.hass, self._tick_review, timedelta(minutes=1)))
        self._tasks.append(self.entry.async_create_background_task(self.hass, self._worker(), "house_watch_worker"))
        if self.baseline.built_at is None:
            self._tasks.append(
                self.entry.async_create_background_task(self.hass, self._bootstrap(), "house_watch_bootstrap")
            )
        else:
            self.bootstrap_state = "done"

    async def async_stop(self) -> None:
        """Unsubscribe, stop tasks and save."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._flush_unsub:
            self._flush_unsub()
        for task in self._tasks:
            task.cancel()
        await self.store.async_save(self._data())

    def _data(self) -> dict[str, Any]:
        return {
            "baseline": self.baseline.to_dict(),
            "records": [r.as_dict() for r in self.records],
            "suppressed": self.suppressed,
            "plates": self.plates,
        }

    def _save_later(self) -> None:
        self.store.async_delay_save(self._data, 120)

    @callback
    def notify_entities(self) -> None:
        async_dispatcher_send(self.hass, f"{SIGNAL_UPDATE}_{self.entry.entry_id}")

    # ------------------------------------------------------------------
    # Context helpers
    # ------------------------------------------------------------------

    def _state(self, entity_id: str | None) -> str | None:
        if not entity_id:
            return None
        st = self.hass.states.get(entity_id)
        return st.state if st else None

    @property
    def dark(self) -> bool:
        """True when the configured darkness entity is on (else uses the sun)."""
        ent = self.options.get(CONF_DARK_ENTITY)
        if ent:
            return self._state(ent) == "on"
        return self._state("sun.sun") == "below_horizon"

    def _person_states(self) -> list[str]:
        persons = self.options.get(CONF_PERSONS) or [s.entity_id for s in self.hass.states.async_all("person")]
        return [self._state(p) or STATE_UNKNOWN for p in persons]

    @property
    def anyone_home(self) -> bool:
        """True unless every known person is away."""
        known = [s for s in self._person_states() if s not in (STATE_UNKNOWN, STATE_UNAVAILABLE)]
        return not known or any(s == "home" for s in known)

    @property
    def profile(self) -> str:
        """Effective Home / Night / Away profile."""
        return effective_profile(
            self.profile_override,
            self._state(self.options.get(CONF_ALARM_PANEL)),
            self._person_states(),
            self.dark,
        )

    def _context(self) -> dict[str, Any]:
        states = self._person_states()
        now = dt_util.now()
        ctx = {
            "local time": now.strftime("%A %H:%M"),
            "profile": self.profile,
            "dark outside": "yes" if self.dark else "no",
            "people home": f"{sum(1 for s in states if s == 'home')} of {len(states)}",
        }
        alarm = self._state(self.options.get(CONF_ALARM_PANEL))
        if alarm:
            ctx["alarm"] = alarm
        return ctx

    def _info(self, entity_id: str, state: State) -> _EntityInfo:
        cached = self._info_cache.get(entity_id)
        if cached is not None:
            return cached
        ent_reg = er.async_get(self.hass)
        entry = ent_reg.async_get(entity_id)
        label = self.options.get(CONF_IGNORE_LABEL, DEFAULT_IGNORE_LABEL)
        excluded = False
        area_id = device_id = None
        if entry is not None:
            excluded = entry.platform == DOMAIN or entry.entity_category is not None or (label in entry.labels)
            device_id = entry.device_id
            area_id = entry.area_id
            if area_id is None and device_id:
                device = dr.async_get(self.hass).async_get(device_id)
                area_id = device.area_id if device else None
        area_name = None
        if area_id:
            area = ar.async_get(self.hass).async_get_area(area_id)
            area_name = area.name if area else None
        info = _EntityInfo(
            excluded=excluded,
            name=state.name,
            device_class=state.attributes.get("device_class"),
            area_id=area_id,
            area_name=area_name,
            device_id=device_id,
        )
        self._info_cache[entity_id] = info
        return info

    @callback
    def _on_registry_update(self, event: Event) -> None:
        self._info_cache.pop(event.data.get("entity_id", ""), None)

    # ------------------------------------------------------------------
    # Ingest
    # ------------------------------------------------------------------

    @callback
    def _on_state_changed(self, event: Event[EventStateChangedData]) -> None:
        new: State | None = event.data["new_state"]
        old: State | None = event.data["old_state"]
        if new is None:
            return
        entity_id = new.entity_id
        domain = new.domain
        if domain in IGNORED_DOMAINS - EVIDENCE_ONLY_DOMAINS:
            return
        if domain not in WATCHED_DOMAINS and domain not in EVIDENCE_ONLY_DOMAINS:
            return
        if new.state in (STATE_UNAVAILABLE, STATE_UNKNOWN) and domain != "event":
            return
        if domain != "event" and old is not None and old.state == new.state:
            return  # attribute-only change
        info = self._info(entity_id, new)
        if info.excluded:
            return
        if domain == "sensor" and info.device_class not in NUMERIC_DEVICE_CLASSES:
            return

        now_dt = dt_util.now()
        ts = now_dt.timestamp()
        self.last_event_ts = ts
        attrs: dict[str, Any] = {}
        value = new.state
        if domain == "event":
            for key in KEPT_EVENT_ATTRS:
                if key in new.attributes and new.attributes[key] not in (None, ""):
                    attrs[key] = new.attributes[key]
            colour = (new.attributes.get("attributes") or {}).get("color", {})
            if isinstance(colour, dict) and colour.get("val"):
                attrs["colour"] = colour["val"]
            value = str(new.attributes.get("event_type") or "event")

        obs = Observation(
            ts=ts,
            entity_id=entity_id,
            domain=domain,
            name=info.name,
            old=old.state if old and domain != "event" else None,
            new=value,
            device_class=info.device_class,
            area_id=info.area_id,
            area_name=info.area_name,
            device_id=info.device_id,
            attrs=attrs,
        )
        self.timeline.append(obs)
        while self.timeline and self.timeline[0].ts < ts - TIMELINE_SECONDS:
            self.timeline.popleft()
        if domain in EVIDENCE_ONLY_DOMAINS:
            return

        home = self.anyone_home
        if domain == "sensor":
            self._on_numeric(obs, now_dt, home)
            return

        rarity = self.baseline.rarity(entity_id, value, now_dt, home)
        novel = self.baseline.is_novel_entity(entity_id) and self.bootstrap_state == "done"
        self.baseline.add_transition(entity_id, value, now_dt, home)
        if old is not None and domain != "event" and old.state not in RESTING_STATES:
            self.baseline.add_duration(entity_id, old.state, ts - old.last_changed.timestamp())

        self._check_rules_for(entity_id, new)
        self._resolve_if_rested(entity_id, value)

        reasons, evidence = self._assess(obs, rarity, novel)
        if reasons:
            self._queue_candidate(obs, reasons, evidence)

    def _on_numeric(self, obs: Observation, now_dt: datetime, home: bool) -> None:
        try:
            value = float(obs.new)
        except ValueError:
            return
        z = self.baseline.value_zscore(obs.entity_id, value, now_dt)
        self.baseline.add_value(obs.entity_id, value, now_dt)
        if z is None or abs(z) < 4:
            return
        last = self._zscore_flagged.get(obs.entity_id, 0)
        if obs.ts - last < 3600:
            return
        self._zscore_flagged[obs.entity_id] = obs.ts
        self._queue_candidate(
            obs, [f"value {value:g} is {z:+.1f} standard deviations from normal for this hour"], Evidence()
        )

    def _assess(self, obs: Observation, rarity: float | None, novel: bool) -> tuple[list[str], Evidence]:
        """Why this observation might matter. Empty list = routine."""
        reasons: list[str] = []
        profile = self.profile
        evidence = gather(obs, self.timeline, self.tunables["evidence_window"])
        threshold = self.tunables["rarity_threshold"]
        if rarity is not None and rarity < threshold:
            reasons.append(f"rare for this time: happens on about {rarity:.0%} of comparable days")
        if novel:
            reasons.append("first time this entity has been seen")
        if is_opening(obs) and not evidence.explained:
            if not evidence.presence and profile in (PROFILE_NIGHT, PROFILE_AWAY):
                reasons.append("opened with no request and no one detected nearby")
            elif profile == PROFILE_AWAY:
                reasons.append("opened while everyone is away")
        if is_presence(obs) and profile == PROFILE_AWAY:
            reasons.append("activity detected while everyone is away")
        plate = obs.attrs.get("license_plate")
        if plate:
            norm = "".join(ch for ch in str(plate).upper() if ch.isalnum())
            known = {
                "".join(ch for ch in p.upper() if ch.isalnum())
                for p in str(self.options.get(CONF_KNOWN_PLATES, "")).replace(",", "\n").splitlines()
                if p.strip()
            }
            seen = self.plates.get(norm, 0)
            self.plates[norm] = seen + 1
            if norm not in known:
                reasons.append(f"vehicle plate not on the known list (seen {seen} times before)")
        return reasons, evidence

    # ------------------------------------------------------------------
    # Always-tell-me rules
    # ------------------------------------------------------------------

    def _check_rules_for(self, entity_id: str, state: State) -> None:
        if entity_id not in self._rule_entities:
            return
        for rule in self._rules:
            if entity_id in rule.entities:
                self._evaluate_rule(rule, entity_id, state)

    @callback
    def _tick_rules(self, _now: datetime) -> None:
        for rule in self._rules:
            for entity_id in rule.entities:
                st = self.hass.states.get(entity_id)
                if st is not None:
                    self._evaluate_rule(rule, entity_id, st)

    def _evaluate_rule(self, rule: AlwaysRule, entity_id: str, state: State) -> None:
        key = (rule.rule_id, entity_id)
        now = time.time()
        since = state.last_changed.timestamp()
        if not rule.matches(state=state.state, state_since=since, now=now, dark=self.dark, profile=self.profile):
            if state.state not in rule.states and key in self._rule_fired:
                self._rule_fired.pop(key, None)
                self._resolve_key(f"rule:{rule.rule_id}:{entity_id}")
            return
        if not rule.due(self._rule_fired.get(key), now):
            return
        self._rule_fired[key] = now
        minutes = (now - since) / 60
        self._emit(
            Finding(
                id=uuid.uuid4().hex[:12],
                ts=now,
                source=f"rule:{rule.title}",
                severity=rule.severity,
                headline=rule.headline(state.name, state.state, minutes),
                reason=f"Always-tell-me rule '{rule.title}' matched.",
                dedupe_key=f"rule:{rule.rule_id}:{entity_id}",
                profile=self.profile,
                entity_ids=[entity_id],
            ),
            from_llm=False,
            reminder=True,
        )

    # ------------------------------------------------------------------
    # Candidate batching and the LLM worker
    # ------------------------------------------------------------------

    def _queue_candidate(self, obs: Observation, reasons: list[str], evidence: Evidence) -> None:
        self._pending.append((obs, reasons, evidence))
        if self._flush_unsub is None:
            self._flush_unsub = async_call_later(self.hass, COALESCE_SECONDS, self._flush)

    @callback
    def _flush(self, _now: datetime) -> None:
        self._flush_unsub = None
        items, self._pending = self._pending, []
        if not items:
            return
        urgent = any(is_presence(o) or "license_plate" in o.attrs or "away" in " ".join(r) for o, r, _ in items)
        self._queue.put_nowait(_Job(priority=1 if urgent else 3, created=time.time(), kind="triage", items=items[:12]))
        self.notify_entities()

    @callback
    def _tick_review(self, now: datetime) -> None:
        if not self.switches["situation_review"]:
            return
        interval = max(1, int(self.tunables["review_interval"]))
        if now.minute % interval:
            return
        lines, ids = self._long_running()
        if not lines:
            self._last_review_sig = None
            return
        sig = "|".join(sorted(ids))
        if sig == self._last_review_sig:
            return
        self._last_review_sig = sig
        self._queue.put_nowait(_Job(priority=4, created=time.time(), kind="review", lines=lines, entity_ids=ids))

    def _long_running(self) -> tuple[list[str], list[str]]:
        """Things in an active state for longer than usual."""
        now = time.time()
        floor = self.tunables["long_running_minutes"] * 60
        lines: list[str] = []
        ids: list[str] = []
        for st in self.hass.states.async_all():
            if st.domain not in WATCHED_DOMAINS or st.domain in {"sensor", "event", "person"}:
                continue
            if st.state in RESTING_STATES or st.state in ("on",) and st.domain == "media_player":
                continue
            info = self._info(st.entity_id, st)
            if info.excluded:
                continue
            if st.domain == "binary_sensor" and info.device_class in ("motion", "occupancy", "presence", None):
                continue
            elapsed = now - st.last_changed.timestamp()
            typical = self.baseline.typical_duration(st.entity_id, st.state)
            limit = max(floor, typical * 1.5) if typical else floor
            if elapsed < limit:
                continue
            usual = f", usually under {int(typical / 60)} min" if typical else ""
            where = f" in {info.area_name}" if info.area_name else ""
            extra = ""
            if st.domain == "climate":
                extra = f" (action: {st.attributes.get('hvac_action', 'unknown')})"
            lines.append(f"{st.entity_id} — {info.name}{where}: {st.state}{extra} for {int(elapsed / 60)} min{usual}")
            ids.append(st.entity_id)
            if len(lines) >= 30:
                break
        return lines, ids

    async def _worker(self) -> None:
        while True:
            job = await self._queue.get()
            try:
                await self._run_job(job)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - never let one job kill the watcher
                _LOGGER.exception("House Watch job failed")
            finally:
                self.notify_entities()

    @property
    def queue_depth(self) -> int:
        """Jobs waiting for the LLM."""
        return self._queue.qsize() + (1 if self._pending else 0)

    def _llm_ready(self) -> bool:
        return bool(self.switches["llm_triage"] and self.options.get(CONF_AI_TASK_ENTITY))

    async def _run_job(self, job: _Job) -> None:
        stale = time.time() - job.created > self.tunables["stale_after"] + COALESCE_SECONDS
        if not self._llm_ready() or (stale and job.priority > 1):
            if job.kind == "triage":
                self._fallback(job, "LLM off or request went stale")
            return
        if job.kind == "triage":
            await self._triage(job)
        else:
            await self._review(job)

    def _fallback(self, job: _Job, why: str) -> None:
        """No LLM: only the clearest cases become advisories, plainly worded."""
        for obs, reasons, _ev in job.items:
            serious = any("no request" in r or "away" in r for r in reasons)
            if not serious:
                _LOGGER.debug("House Watch skipped %s (%s): %s", obs.entity_id, why, reasons)
                continue
            self._emit(
                Finding(
                    id=uuid.uuid4().hex[:12],
                    ts=time.time(),
                    source="fallback",
                    severity=SEVERITY_ADVISE,
                    headline=f"{obs.name}{' in ' + obs.area_name if obs.area_name else ''}: {obs.new}. {reasons[0].capitalize()}.",
                    reason=f"{'; '.join(reasons)} ({why}).",
                    dedupe_key=f"fallback:{obs.entity_id}:{obs.new}",
                    profile=self.profile,
                    entity_ids=[obs.entity_id],
                ),
                from_llm=False,
            )

    def _recent_lines(self, minutes: int = 30) -> list[str]:
        start = time.time() - minutes * 60
        lines = []
        for o in self.timeline:
            if o.ts < start or o.domain == "sensor":
                continue
            t = dt_util.as_local(dt_util.utc_from_timestamp(o.ts)).strftime("%H:%M:%S")
            lines.append(f"{t} {o.short()}")
        return lines[-40:]

    def _feedback_lines(self, entity_ids: set[str]) -> list[str]:
        out = []
        for rec in reversed(self.records):
            if rec.feedback and (not entity_ids or entity_ids & set(rec.entity_ids)):
                out.append(f'"{rec.headline}" -> household said: {rec.feedback.replace("_", " ")}')
            if len(out) >= 5:
                break
        return out

    async def _ask(self, task_name: str, instructions: str) -> Any:
        started = time.monotonic()
        try:
            async with asyncio.timeout(LLM_TIMEOUT):
                resp = await self.hass.services.async_call(
                    "ai_task",
                    "generate_data",
                    {
                        "task_name": task_name,
                        "entity_id": self.options[CONF_AI_TASK_ENTITY],
                        "instructions": instructions,
                        "structure": structure(),
                    },
                    blocking=True,
                    return_response=True,
                )
        except Exception as err:  # noqa: BLE001 - any failure means fall back
            _LOGGER.warning("House Watch LLM call failed: %s", err)
            self.llm_available = False
            return None
        self.llm_available = True
        self.last_llm_latency = round(time.monotonic() - started, 2)
        return (resp or {}).get("data")

    async def _triage(self, job: _Job) -> None:
        items_text = []
        allowed: set[str] = set()
        for obs, reasons, ev in job.items:
            allowed.add(obs.entity_id)
            ev_text = []
            if ev.requests:
                ev_text.append("requests just before: " + "; ".join(o.short() for o in ev.requests))
            if ev.presence:
                ev_text.append("presence nearby: " + "; ".join(o.short() for o in ev.presence))
            items_text.append(
                f"{obs.entity_id} — {obs.short()}. Flagged because: {'; '.join(reasons)}."
                + (f" Evidence: {' | '.join(ev_text)}." if ev_text else " No related requests or presence found.")
            )
        instructions = build_instructions(
            task="Events to judge",
            persona=self.options.get(CONF_PERSONA) or DEFAULT_PERSONA,
            house_notes=self.options.get(CONF_HOUSE_NOTES, ""),
            context=self._context(),
            items=items_text,
            recent=self._recent_lines(),
            feedback=self._feedback_lines(allowed),
        )
        answer = await self._ask("House Watch triage", instructions)
        if answer is None:
            self._fallback(job, "LLM unavailable")
            return
        verdict = validate(answer, allowed)
        if verdict is None:
            _LOGGER.debug("House Watch: unusable LLM answer: %s", answer)
            self._fallback(job, "LLM answer unusable")
            return
        first = job.items[0]
        self._emit_llm(
            verdict,
            "triage",
            rarity=None,
            evidence={
                "items": items_text,
                "evidence": first[2].summary(),
            },
            default_ids=[o.entity_id for o, _, _ in job.items],
        )

    async def _review(self, job: _Job) -> None:
        instructions = build_instructions(
            task="Things on, open or running longer than usual (pick the single most important, or ignore)",
            persona=self.options.get(CONF_PERSONA) or DEFAULT_PERSONA,
            house_notes=self.options.get(CONF_HOUSE_NOTES, ""),
            context=self._context(),
            items=job.lines,
            recent=self._recent_lines(15),
            feedback=self._feedback_lines(set(job.entity_ids)),
        )
        answer = await self._ask("House Watch situation review", instructions)
        if answer is None:
            return
        verdict = validate(answer, set(job.entity_ids))
        if verdict is None:
            return
        self._emit_llm(verdict, "review", rarity=None, evidence={"items": job.lines}, default_ids=[])

    def _emit_llm(
        self,
        verdict: dict[str, Any],
        source: str,
        *,
        rarity: float | None,
        evidence: dict[str, Any],
        default_ids: list[str],
    ) -> None:
        # Ignores are still recorded in shadow mode so the household can see what it skipped.
        if verdict["verdict"] == SEVERITY_IGNORE and not self.switches["shadow_mode"]:
            return
        self._emit(
            Finding(
                id=uuid.uuid4().hex[:12],
                ts=time.time(),
                source=source,
                severity=verdict["verdict"],
                headline=verdict["headline"],
                reason=verdict["reason"],
                dedupe_key=verdict["dedupe_key"],
                profile=self.profile,
                entity_ids=verdict["entity_ids"] or default_ids,
                evidence=evidence,
                rarity=rarity,
                llm={"latency_s": self.last_llm_latency},
                shadow=self.switches["shadow_mode"],
            ),
            from_llm=True,
        )

    # ------------------------------------------------------------------
    # Findings, delivery, feedback
    # ------------------------------------------------------------------

    def _budget_left(self) -> int:
        today = dt_util.now().date().isoformat()
        day, used = self._spoken
        if day != today:
            self._spoken = (today, 0)
            used = 0
        return int(self.tunables["speak_budget"]) - used

    def _emit(self, finding: Finding, *, from_llm: bool, reminder: bool = False) -> None:
        now = finding.ts
        until = self.suppressed.get(finding.dedupe_key)
        if until is not None and (until == 0 or until > now):
            finding.delivery = {"reason": "snoozed by household"}
            finding.shadow = True
        elif not reminder and now - self._cooldowns.get(finding.dedupe_key, 0) < self.tunables["cooldown"] * 60:
            return  # same situation already raised recently
        else:
            r: Route = route(
                finding.severity,
                finding.profile,
                speak_enabled=self.switches["speak"],
                from_llm=from_llm,
                budget_left=self._budget_left(),
                shadow=self.switches["shadow_mode"],
            )
            finding.delivery = {"panels": r.panels, "phones": r.phones, "advisory": r.advisory, "reason": r.reason}
            if r.panels or r.phones or r.advisory:
                self._cooldowns[finding.dedupe_key] = now
            if r.panels and from_llm:
                day, used = self._spoken
                self._spoken = (day, used + 1)
            self.hass.async_create_task(self._deliver(finding, r))
        self.records.append(finding)
        _LOGGER.info(
            "House Watch %s [%s%s]: %s (%s)",
            finding.severity,
            finding.source,
            ", shadow" if finding.shadow else "",
            finding.headline,
            finding.delivery.get("reason"),
        )
        self.hass.bus.async_fire(f"{DOMAIN}_finding", finding.as_dict())
        self._save_later()
        self.notify_entities()

    async def _deliver(self, finding: Finding, r: Route) -> None:
        if r.panels:
            await self._speak(finding.headline)
        if r.phones:
            await self._push(finding)

    async def _speak(self, message: str) -> None:
        script = self.options.get(CONF_ANNOUNCE_SCRIPT)
        try:
            if script:
                await self.hass.services.async_call(
                    "script", script.split(".", 1)[1], {"message": message}, blocking=False
                )
                return
            tts = self.options.get(CONF_TTS_ENTITY)
            speakers = self.options.get(CONF_SPEAKERS) or []
            if tts and speakers:
                await self.hass.services.async_call(
                    "tts",
                    "speak",
                    {"media_player_entity_id": speakers, "message": message},
                    target={"entity_id": tts},
                    blocking=False,
                )
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("House Watch could not speak: %s", err)

    async def _push(self, finding: Finding) -> None:
        actions = [
            {"action": f"{ACTION_PREFIX}|useful|{finding.id}", "title": "Useful"},
            {"action": f"{ACTION_PREFIX}|not_useful|{finding.id}", "title": "Not useful"},
            {"action": f"{ACTION_PREFIX}|never|{finding.id}", "title": "Never for this"},
        ]
        data: dict[str, Any] = {"actions": actions, "tag": finding.dedupe_key[:64]}
        if finding.severity == SEVERITY_ALERT:
            data["push"] = {"interruption-level": "time-sensitive"}
        for svc in self.options.get(CONF_NOTIFY_SERVICES) or []:
            try:
                await self.hass.services.async_call(
                    "notify",
                    svc.removeprefix("notify."),
                    {"title": "House Watch", "message": finding.headline, "data": data},
                    blocking=False,
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("House Watch could not notify %s: %s", svc, err)

    @callback
    def _on_mobile_action(self, event: Event) -> None:
        action = str(event.data.get("action", ""))
        if not action.startswith(f"{ACTION_PREFIX}|"):
            return
        _prefix, verdict, finding_id = (action.split("|") + ["", ""])[:3]
        self.feedback(finding_id, verdict)

    def feedback(self, finding_id: str | None, verdict: str) -> bool:
        """Apply household feedback to a finding (latest if id is None)."""
        if verdict not in ("useful", "not_useful", "never"):
            return False
        target = None
        for rec in reversed(self.records):
            if finding_id is None or rec.id == finding_id:
                target = rec
                break
        if target is None:
            return False
        target.feedback = verdict
        if verdict == "never":
            self.suppressed[target.dedupe_key] = 0
        self._save_later()
        self.notify_entities()
        return True

    def snooze(self, dedupe_key: str, hours: float) -> None:
        """Silence a situation for some hours (0 = until un-snoozed)."""
        self.suppressed[dedupe_key] = 0 if hours <= 0 else time.time() + hours * 3600
        self._save_later()

    def unsnooze(self, dedupe_key: str) -> None:
        """Remove a snooze or a 'never'."""
        self.suppressed.pop(dedupe_key, None)
        self._save_later()

    def _resolve_key(self, key: str) -> None:
        for rec in self.records:
            if rec.dedupe_key == key and not rec.resolved:
                rec.resolved = True
        self._cooldowns.pop(key, None)
        self.notify_entities()

    def _resolve_if_rested(self, entity_id: str, state: str) -> None:
        if state not in RESTING_STATES:
            return
        changed = False
        for rec in self.records:
            if (
                not rec.resolved
                and rec.entity_ids
                and entity_id in rec.entity_ids
                and all(self._state(e) in RESTING_STATES for e in rec.entity_ids)
            ):
                rec.resolved = True
                changed = True
        if changed:
            self.notify_entities()

    # ------------------------------------------------------------------
    # Views for entities and services
    # ------------------------------------------------------------------

    def open_advisories(self) -> list[Finding]:
        """Delivered, unresolved findings worth showing."""
        now = time.time()
        out = []
        for rec in self.records:
            if rec.resolved or rec.shadow or not rec.delivery.get("advisory"):
                continue
            if rec.source in ("triage", "review", "fallback") and now - rec.ts > LLM_FINDING_TTL:
                continue
            out.append(rec)
        return out[-20:]

    @property
    def last_finding(self) -> Finding | None:
        """Most recent finding above log level."""
        for rec in reversed(self.records):
            if SEVERITIES.index(rec.severity) >= SEVERITIES.index(SEVERITY_LOG):
                return rec
        return None

    def health(self) -> tuple[str, dict[str, Any]]:
        """Overall health and per-check detail."""
        checks: dict[str, Any] = {}
        problems = 0
        ai = self.options.get(CONF_AI_TASK_ENTITY)
        if not ai:
            checks["llm"] = "not configured"
        elif not self.switches["llm_triage"]:
            checks["llm"] = "switched off"
        else:
            st = self._state(ai)
            if st in (None, STATE_UNAVAILABLE) or self.llm_available is False:
                checks["llm"] = "unavailable"
                problems += 1
            else:
                checks["llm"] = "ok"
        checks["llm_latency_s"] = self.last_llm_latency
        speak_target = self.options.get(CONF_ANNOUNCE_SCRIPT) or self.options.get(CONF_TTS_ENTITY)
        checks["speaking"] = "configured" if speak_target else "not configured"
        if speak_target and self._state(speak_target) in (None, STATE_UNAVAILABLE):
            checks["speaking"] = "unavailable"
            problems += 1
        checks["queue_depth"] = self.queue_depth
        if self.queue_depth > 10:
            problems += 1
        checks["baseline"] = self.bootstrap_state
        checks["baseline_entities"] = len(self.baseline.counts)
        age = None if self.last_event_ts is None else int(time.time() - self.last_event_ts)
        checks["seconds_since_last_event"] = age
        if age is not None and age > 1800:
            problems += 1
        state = "ok" if problems == 0 else ("degraded" if problems == 1 else "failed")
        return state, checks

    # ------------------------------------------------------------------
    # Baseline bootstrap from the recorder
    # ------------------------------------------------------------------

    async def _bootstrap(self) -> None:
        """Learn the last few weeks from history, a day at a time."""
        try:
            from homeassistant.components.recorder import get_instance, history
        except ImportError:
            self.bootstrap_state = "no recorder"
            return
        self.bootstrap_state = "running"
        self.notify_entities()
        end = dt_util.utcnow()
        persons = self.options.get(CONF_PERSONS) or [s.entity_id for s in self.hass.states.async_all("person")]
        wanted = list(persons)
        for st in self.hass.states.async_all():
            if st.domain not in WATCHED_DOMAINS or st.domain == "event":
                continue
            info = self._info(st.entity_id, st)
            if info.excluded:
                continue
            if st.domain == "sensor" and info.device_class not in NUMERIC_DEVICE_CLASSES:
                continue
            wanted.append(st.entity_id)
        try:
            for day in range(BASELINE_DAYS, 0, -1):
                start = end - timedelta(days=day)
                stop = start + timedelta(days=1)
                states = await get_instance(self.hass).async_add_executor_job(
                    lambda s=start, e=stop: history.get_significant_states(
                        self.hass,
                        s,
                        e,
                        entity_ids=wanted,
                        include_start_time_state=True,
                        significant_changes_only=False,
                        minimal_response=True,
                        no_attributes=True,
                    )
                )
                self._learn_history(states, persons)
                await asyncio.sleep(0)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("House Watch baseline bootstrap failed; learning live instead")
            self.bootstrap_state = "failed (learning live)"
        else:
            self.bootstrap_state = "done"
        self.baseline.built_at = time.time()
        self._save_later()
        self.notify_entities()

    def _learn_history(self, states: dict[str, list[Any]], persons: list[str]) -> None:
        def val(s: Any) -> tuple[float, str]:
            if isinstance(s, State):
                return s.last_changed.timestamp(), s.state
            ts = s.get("last_changed")
            ts = ts.timestamp() if isinstance(ts, datetime) else dt_util.parse_datetime(str(ts)).timestamp()
            return ts, str(s.get("state"))

        presence: dict[str, tuple[list[float], list[str]]] = {}
        for p in persons:
            pts = [val(s) for s in states.get(p, [])]
            presence[p] = ([t for t, _ in pts], [v for _, v in pts])

        def home_at(ts: float) -> bool:
            known = []
            for times, vals in presence.values():
                i = bisect.bisect_right(times, ts) - 1
                if i >= 0 and vals[i] not in (STATE_UNKNOWN, STATE_UNAVAILABLE):
                    known.append(vals[i])
            return not known or "home" in known

        for entity_id, items in states.items():
            domain = entity_id.split(".", 1)[0]
            if domain not in WATCHED_DOMAINS or domain in ("event",):
                continue
            st = self.hass.states.get(entity_id)
            if st is None:
                continue
            info = self._info(entity_id, st)
            if info.excluded:
                continue
            prev: tuple[float, str] | None = None
            for raw in items:
                ts, state = val(raw)
                if state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                    prev = None
                    continue
                dt = dt_util.as_local(dt_util.utc_from_timestamp(ts))
                if domain == "sensor":
                    if info.device_class in NUMERIC_DEVICE_CLASSES:
                        with contextlib.suppress(ValueError):
                            self.baseline.add_value(entity_id, float(state), dt)
                    continue
                if prev is not None and prev[1] != state:
                    self.baseline.add_transition(entity_id, state, dt, home_at(ts))
                    self.baseline.add_duration(entity_id, prev[1], ts - prev[0])
                if prev is None or prev[1] != state:
                    prev = (ts, state)
        # Count every hour slot of the day as observed, so quiet hours count.
        day_start = None
        for items in states.values():
            if items:
                day_start = val(items[0])[0]
                break
        if day_start is not None:
            base = dt_util.as_local(dt_util.utc_from_timestamp(day_start))
            for h in range(24):
                dt = base + timedelta(hours=h)
                self.baseline.note_slot(dt, home_at(dt.timestamp()))

    # Exposed for opening classification in entity attributes
    @staticmethod
    def is_opening_class(device_class: str | None) -> bool:
        """True for door/window/gate device classes."""
        return device_class in OPENING_DEVICE_CLASSES
