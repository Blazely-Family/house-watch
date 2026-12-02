"""The House Watch runtime: listens, learns, judges and delivers."""

from __future__ import annotations

import asyncio
import bisect
import contextlib
import logging
import os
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
from homeassistant.helpers.event import async_call_later, async_track_time_change, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from .baseline import RESTING_STATES, Baseline
from .const import (
    ACTION_PREFIX,
    BASELINE_DAYS,
    CONF_AI_TASK_ENTITY,
    CONF_ALARM_PANEL,
    CONF_ANNOUNCE_SCRIPT,
    CONF_CAMERAS,
    CONF_DARK_ENTITY,
    CONF_GUST_SENSOR,
    CONF_HOUSE_NOTES,
    CONF_IGNORE_LABEL,
    CONF_KNOWN_PLATES,
    CONF_NOTIFY_SERVICES,
    CONF_PERSONA,
    CONF_PERSONS,
    CONF_QUIET_AREAS,
    CONF_RAIN_SENSOR,
    CONF_SPEAKERS,
    CONF_TALKBACK_MESSAGE,
    CONF_TTS_ENTITY,
    CONF_WEATHER,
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
from .evidence import gather, is_opening, is_presence, is_request
from .models import Evidence, Finding, Observation
from .personality import (
    DEFAULT_STYLE,
    PhraseBank,
    bank_instructions,
    bank_structure,
    fill,
    tier_for,
)
from .policy import Route, effective_profile, route
from .routing import Panel, Phone, choose_panels, choose_phones, needs_escalation
from .rules import AlwaysRule
from .triage import build_instructions, structure, validate
from .vision import talkback_line, validate_vision, vision_instructions, vision_structure, wants_vision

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
VISION_TIMEOUT = 12
TALKBACK_GAP = 15 * 60
WEEK = 7 * 24 * 3600
HEALTH_GRACE = 3  # minutes a problem must last before it is announced
MAX_GUIDANCE = 50
MAX_CHANGES = 30
WORKERS = 2  # matches OLLAMA_NUM_PARALLEL=2: vision and triage don't wait on each other
ALWAYS_ON_SECONDS = 7 * 24 * 3600  # held this long and never seen otherwise: its normal state
SINCE_VERSION = 2
PLATE_VISIT_SECONDS = 15 * 60  # sightings this close together are one visit
PLATE_MEMORY = 60
FAMILIAR_PLATE_DAYS = 3  # a plate seen on this many days is a regular
NUMERIC_MIN_CHANGE = 0.2  # and the value must be at least 20% away from the hour's normal
BATCH_SIZE = 12
# Helpers computed from other entities: watching them double-counts their sources.
DERIVED_PLATFORMS = {
    "group",
    "min_max",
    "integration",
    "utility_meter",
    "statistics",
    "derivative",
    "tod",
    "threshold",
    "trend",
}
SNAP_FOLDER = "house_watch"
SNAP_KEEP = 40
WET_CONDITIONS = {"rainy", "pouring", "lightning-rainy", "hail", "snowy", "snowy-rainy"}
KMH_PER = {"km/h": 1.0, "mph": 1.609, "m/s": 3.6, "kn": 1.852, "ft/s": 1.097}
STALE_EVENT_SECONDS = 120  # an event entity reporting an older event is replaying it
NOVEL_SECONDS = 7 * 24 * 3600  # an entity created more recently than this is new to the house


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
    kind: str = field(compare=False)  # "triage" | "review" | "bank"
    items: list[tuple[Observation, list[str], Evidence]] = field(compare=False, default_factory=list)
    looks: list[tuple[str, str]] = field(compare=False, default_factory=list)  # (camera, kind)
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
        self.plate_seen: dict[str, list[float]] = {}  # plate -> recent sighting times
        self._snaps: dict[str, tuple[float, str]] = {}  # camera -> (when, media id) of an early snapshot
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
        # Routing and acknowledgement
        self.last_motion: dict[str, float] = {}  # area_id -> ts
        self._escalations: dict[str, Callable[[], None]] = {}
        # Personality
        self.bank = PhraseBank()
        self.style = DEFAULT_STYLE
        self._fired: dict[str, list[float]] = {}  # dedupe_key -> recent fire times
        # Vision
        self._talkback_last: dict[str, float] = {}
        self.last_seen: dict[str, Any] | None = None
        # Guidance from the household, and an undo log of chat changes
        self.guidance: list[dict[str, Any]] = []
        self.changes: list[dict[str, Any]] = []
        # When each entity really entered its current state; HA's own
        # last_changed resets on every restart.
        self.since: dict[str, list[Any]] = {}  # entity_id -> [state, ts]
        self._since_seeded = False
        # Self-monitoring
        self._health_bad_since: float | None = None
        self._health_announced: str = "ok"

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
        self.plate_seen = {k: list(v) for k, v in data.get("plate_seen", {}).items()}
        self.bank = PhraseBank.from_dict(data.get("bank"))
        self._fired = {k: list(v) for k, v in data.get("fired", {}).items()}
        self.guidance = list(data.get("guidance", []))
        self.changes = list(data.get("changes", []))
        self.since = {k: list(v) for k, v in data.get("since", {}).items()}
        self._since_seeded = data.get("since_version") == SINCE_VERSION
        self._rules = self.rules
        self._rule_entities = {e for r in self._rules for e in r.entities}

        self._unsubs.append(self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._on_state_changed))
        self._unsubs.append(self.hass.bus.async_listen("mobile_app_notification_action", self._on_mobile_action))
        self._unsubs.append(self.hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._on_registry_update))
        self._unsubs.append(async_track_time_interval(self.hass, self._tick_rules, RULE_TICK))
        self._unsubs.append(async_track_time_interval(self.hass, self._tick_review, timedelta(minutes=1)))
        self._unsubs.append(async_track_time_interval(self.hass, self._tick_health, timedelta(minutes=1)))
        self._unsubs.append(async_track_time_change(self.hass, self._nightly, hour=3, minute=17, second=0))
        for n in range(WORKERS):
            self._tasks.append(
                self.entry.async_create_background_task(self.hass, self._worker(), f"house_watch_worker_{n}")
            )
        if self._rules and any(r.rule_id not in self.bank.lines for r in self._rules):
            # New rules get lines soon rather than waiting for the night.
            self._unsubs.append(async_call_later(self.hass, 120, self.queue_bank))
        if self.baseline.built_at is None:
            self._tasks.append(
                self.entry.async_create_background_task(self.hass, self._bootstrap(), "house_watch_bootstrap")
            )
        else:
            self.bootstrap_state = "done"
            if data.get("since_version") != SINCE_VERSION:
                # Durations not learned yet (or learned by an older, faulty pass): learn them once.
                self._tasks.append(
                    self.entry.async_create_background_task(self.hass, self._seed_since(), "house_watch_since")
                )

    async def async_stop(self) -> None:
        """Unsubscribe, stop tasks and save."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._flush_unsub:
            self._flush_unsub()
        for cancel in self._escalations.values():
            cancel()
        self._escalations.clear()
        for task in self._tasks:
            task.cancel()
        await self.store.async_save(self._data())

    def _data(self) -> dict[str, Any]:
        return {
            "baseline": self.baseline.to_dict(),
            "records": [r.as_dict() for r in self.records],
            "suppressed": self.suppressed,
            "plates": self.plates,
            "plate_seen": self.plate_seen,
            "bank": self.bank.to_dict(),
            "fired": self._fired,
            "guidance": self.guidance,
            "changes": self.changes[-MAX_CHANGES:],
            "since": self.since,
            "since_version": SINCE_VERSION if self._since_seeded else 0,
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
        weather = self._weather()
        if weather:
            ctx["weather"] = weather
        return ctx

    def _number(self, entity_id: str | None) -> tuple[float, str] | None:
        st = self.hass.states.get(entity_id or "")
        if st is None:
            return None
        try:
            return float(st.state), str(st.attributes.get("unit_of_measurement") or "")
        except ValueError:
            return None

    def _rain_now(self) -> str | None:
        """'raining 2.1 mm/h' when it is raining now, else None."""
        if self.options.get(CONF_RAIN_SENSOR):
            rate = self._number(self.options.get(CONF_RAIN_SENSOR))
            return f"raining {rate[0]:g} {rate[1]}".strip() if rate and rate[0] > 0 else None
        st = self.hass.states.get(self.options.get(CONF_WEATHER) or "")
        return st.state.replace("-", " ") if st is not None and st.state in WET_CONDITIONS else None

    def _gust_kmh(self) -> float | None:
        gust = self._number(self.options.get(CONF_GUST_SENSOR))
        if gust is None:
            st = self.hass.states.get(self.options.get(CONF_WEATHER) or "")
            value = st.attributes.get("wind_gust_speed") if st is not None else None
            if not isinstance(value, (int, float)):
                return None
            gust = (float(value), str(st.attributes.get("wind_speed_unit") or ""))
        return gust[0] * KMH_PER.get(gust[1], 1.0)

    def _wet_or_windy(self) -> str | None:
        """The weather, when it's the kind that makes an open door matter."""
        parts = []
        rain = self._rain_now()
        if rain:
            parts.append(rain)
        gust = self._gust_kmh()
        if gust is not None and gust >= self.tunables["windy_gust"]:
            parts.append(f"gusts {gust:.0f} km/h")
        return ", ".join(parts) or None

    def _weather(self) -> str | None:
        """Current weather in a few words, for prompts."""
        parts = []
        st = self.hass.states.get(self.options.get(CONF_WEATHER) or "")
        if st is not None and st.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            parts.append(f"forecast {st.state.replace('-', ' ')}")
            if st.attributes.get("temperature") is not None:
                parts.append(f"{st.attributes['temperature']}{st.attributes.get('temperature_unit', '')}")
        if self.options.get(CONF_RAIN_SENSOR):
            parts.append(self._rain_now() or "not raining now")
        gust = self._gust_kmh()
        if gust is not None:
            parts.append(f"gusts {gust:.0f} km/h")
        return ", ".join(parts) or None

    def _person_for_user(self, user_id: str) -> str | None:
        for st in self.hass.states.async_all("person"):
            if st.attributes.get("user_id") == user_id:
                return st.name
        return None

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
            excluded = (
                entry.platform == DOMAIN
                or entry.platform in DERIVED_PLATFORMS
                or entry.entity_category is not None
                or label in entry.labels
            )
            device_id = entry.device_id
            area_id = entry.area_id
            device = dr.async_get(self.hass).async_get(device_id) if device_id else None
            if device is not None:
                excluded = excluded or label in device.labels  # label a device to skip all of it
                if area_id is None:
                    area_id = device.area_id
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
        # Entities restored at startup or coming back after an outage replay
        # their last state; that isn't something happening now.
        if domain == "event":
            if old is None or old.state == STATE_UNAVAILABLE or _stale_event(new.state, ts):
                return
        else:
            self._note_since(entity_id, new.state, ts)
            if old is None or old.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                if domain != "sensor":
                    self._check_rules_for(entity_id, new)
                return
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
            if attrs.get("license_plate"):
                owner = self._known_plates().get(_norm_plate(attrs["license_plate"]))
                if owner:
                    attrs["vehicle_of"] = owner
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
        if new.context.user_id and is_request(obs):
            who = self._person_for_user(new.context.user_id)
            if who:
                obs.attrs["by"] = who
        if is_presence(obs) and obs.area_id:
            self.last_motion[obs.area_id] = ts
        _LOGGER.debug("House Watch saw %s: %s", entity_id, obs.short())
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
        novel = self._is_novel(entity_id)
        self.baseline.add_transition(entity_id, value, now_dt, home)
        if old is not None and domain != "event" and old.state not in RESTING_STATES:
            self.baseline.add_duration(entity_id, old.state, ts - self._since_ts(old))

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
        mean = self.baseline.value_mean(obs.entity_id, now_dt)
        self.baseline.add_value(obs.entity_id, value, now_dt)
        if z is None or abs(z) < 4 or mean is None:
            return
        if abs(value - mean) < max(abs(mean) * NUMERIC_MIN_CHANGE, 1.0):
            return  # a steady sensor ticking by one unit isn't news
        last = self._zscore_flagged.get(obs.entity_id, 0)
        if obs.ts - last < 3600:
            return
        self._zscore_flagged[obs.entity_id] = obs.ts
        self._queue_candidate(
            obs, [f"value {value:g} is {z:+.1f} standard deviations from normal for this hour"], Evidence()
        )

    def _known_plates(self) -> dict[str, str]:
        """Known plates, each mapped to whose vehicle it is ('' when unnamed)."""
        return parse_known_plates(str(self.options.get(CONF_KNOWN_PLATES, "")))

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
            norm = _norm_plate(plate)
            known = self._known_plates()
            seen = self.plates.get(norm, 0)
            self.plates[norm] = seen + 1
            times = self.plate_seen.get(norm, [])
            this_visit = bool(times) and obs.ts - times[-1] < PLATE_VISIT_SECONDS
            days = {dt_util.as_local(dt_util.utc_from_timestamp(t)).date() for t in times}
            self.plate_seen[norm] = [*times, obs.ts][-PLATE_MEMORY:]
            if norm not in known and not this_visit and len(days) < FAMILIAR_PLATE_DAYS:
                reasons.append(f"vehicle plate not on the known list (seen on {len(days)} earlier days)")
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
        since = self._since_ts(state)
        if not rule.matches(state=state.state, state_since=since, now=now, dark=self.dark, profile=self.profile):
            if state.state not in rule.states and key in self._rule_fired:
                self._rule_fired.pop(key, None)
                self._resolve_key(f"rule:{rule.rule_id}:{entity_id}")
            return
        previous = self._rule_fired.get(key)
        if not rule.due(previous, now):
            return
        self._rule_fired[key] = now
        minutes = (now - since) / 60
        dedupe = f"rule:{rule.rule_id}:{entity_id}"
        count = self._count_fired(dedupe, now)
        plain = rule.headline(state.name, state.state, minutes)
        headline = plain
        # Danger stays plain: the first alert about something is the bare facts.
        # Repeats and advisories get a fresh line so people keep listening.
        if self.style != "off" and (previous is not None or rule.severity != SEVERITY_ALERT):
            line = self.bank.pick(rule.rule_id, tier_for(count))
            if line:
                headline = fill(line, name=state.name, minutes=minutes, state=state.state, count=count)
        self._emit(
            Finding(
                id=uuid.uuid4().hex[:12],
                ts=now,
                source=f"rule:{rule.title}",
                severity=rule.severity,
                headline=headline,
                reason=f"Always-tell-me rule '{rule.title}' matched: {plain}",
                dedupe_key=dedupe,
                profile=self.profile,
                entity_ids=[entity_id],
                evidence={"times_this_week": count, "reminder": previous is not None},
            ),
            from_llm=False,
            reminder=True,
        )

    def _count_fired(self, key: str, now: float) -> int:
        """Record a firing and return how many times this week, this one included."""
        times = [t for t in self._fired.get(key, []) if now - t < WEEK]
        times.append(now)
        self._fired[key] = times[-100:]
        return len(times)

    # ------------------------------------------------------------------
    # Candidate batching and the LLM worker
    # ------------------------------------------------------------------

    def _queue_candidate(self, obs: Observation, reasons: list[str], evidence: Evidence) -> None:
        self._pending.append((obs, reasons, evidence))
        for cam, _kind in self._looks_for([(obs, reasons, evidence)]):
            last = self._snaps.get(cam)
            if last is None or obs.ts - last[0] > 15:
                self.hass.async_create_task(self._snap(cam), eager_start=True)
        if self._flush_unsub is None:
            self._flush_unsub = async_call_later(self.hass, COALESCE_SECONDS, self._flush)

    @callback
    def _flush(self, _now: datetime) -> None:
        self._flush_unsub = None
        pending, self._pending = self._pending, []
        # A busy burst becomes several judgements, never a truncated one.
        for start in range(0, len(pending), BATCH_SIZE):
            items = pending[start : start + BATCH_SIZE]
            urgent = any(is_presence(o) or "license_plate" in o.attrs or "away" in " ".join(r) for o, r, _ in items)
            looks = self._looks_for(items)
            priority = 0 if looks else (1 if urgent else 3)
            self._queue.put_nowait(
                _Job(priority=priority, created=time.time(), kind="triage", items=items, looks=looks)
            )
        self.notify_entities()

    def _cameras(self) -> dict[str, tuple[str | None, str | None]]:
        """Allowed cameras -> (device_id, area_id)."""
        out: dict[str, tuple[str | None, str | None]] = {}
        for cam in self.options.get(CONF_CAMERAS) or []:
            st = self.hass.states.get(cam)
            if st is None:
                continue
            info = self._info(cam, st)
            out[cam] = (info.device_id, info.area_id)
        return out

    def _looks_for(self, items: list[tuple[Observation, list[str], Evidence]]) -> list[tuple[str, str]]:
        """Which allowed cameras to look through for these candidates.

        People are looked at at night or when away; vehicles any time. One
        look per camera per batch, same device first, then same area.
        """
        if not self.switches["vision"] or not self._llm_ready():
            return []
        cams = self._cameras()
        if not cams:
            return []
        profile = self.profile
        looks: dict[str, str] = {}
        for obs, _reasons, _ev in items:
            kind = wants_vision(obs)
            if kind is None or (kind == "person" and profile not in (PROFILE_NIGHT, PROFILE_AWAY)):
                continue
            match = [c for c, (dev, _a) in cams.items() if dev and dev == obs.device_id]
            if not match:
                match = [c for c, (_d, area) in cams.items() if area and area == obs.area_id]
            for cam in match[:1]:
                if cam not in looks or kind == "person":
                    looks[cam] = kind
        return list(looks.items())[:3]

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
        sig = "|".join(sorted(ids)) + f"|{self._wet_or_windy()}"
        if sig == self._last_review_sig:
            return
        self._last_review_sig = sig
        self._queue.put_nowait(_Job(priority=4, created=time.time(), kind="review", lines=lines, entity_ids=ids))

    def _note_since(self, entity_id: str, state: str, ts: float) -> None:
        """Remember when an entity entered a state, ignoring outages and restarts."""
        if state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return
        cur = self.since.get(entity_id)
        if cur is None or (cur[0] != state and ts >= cur[1]):
            self.since[entity_id] = [state, ts]

    def _since_ts(self, state: State) -> float:
        """When this entity really entered its current state."""
        changed = state.last_changed.timestamp()
        cur = self.since.get(state.entity_id)
        if cur is not None and cur[0] == state.state:
            return min(cur[1], changed)
        return changed

    def _is_novel(self, entity_id: str) -> bool:
        """New to the house: created recently and never seen changing."""
        if self.bootstrap_state != "done" or not self.baseline.is_novel_entity(entity_id):
            return False
        entry = er.async_get(self.hass).async_get(entity_id)
        created = getattr(entry, "created_at", None)
        if not isinstance(created, datetime):
            return False
        return (dt_util.utcnow() - created).total_seconds() < NOVEL_SECONDS

    def recent_activity(self, minutes: float, *, readings: bool = False) -> list[dict[str, Any]]:
        """What changed recently, newest first. Numeric readings only if asked."""
        cutoff = time.time() - minutes * 60
        out = []
        for obs in reversed(self.timeline):
            if obs.ts < cutoff:
                break
            if obs.domain == "sensor" and not readings:
                continue
            out.append({"ts": obs.ts, "entity_id": obs.entity_id, "what": obs.short()})
        return out

    def _long_running(self) -> tuple[list[str], list[str]]:
        """Things in an active state for longer than usual."""
        now = time.time()
        floor = self.tunables["long_running_minutes"] * 60
        lines: list[str] = []
        ids: list[str] = []
        wet = self._wet_or_windy()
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
            elapsed = now - self._since_ts(st)
            if wet and info.device_class in OPENING_DEVICE_CLASSES and st.domain in ("binary_sensor", "cover"):
                # Weather turned: every open door, window and gate is worth a look.
                lines.append(f"{st.entity_id} — {info.name}: {st.state} for {int(elapsed / 60)} min, in {wet}")
                ids.append(st.entity_id)
                continue
            if elapsed >= ALWAYS_ON_SECONDS and not self.baseline.durations.get(st.entity_id, {}).get(st.state):
                continue  # never seen it leave this state: that's just how it is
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
        if not self._llm_ready():
            if job.kind == "triage":
                self._fallback(job, "LLM off")
            return
        if job.kind == "triage":
            # Late judgements still happen and are recorded, but aren't spoken:
            # "someone's at the door" five minutes on helps nobody.
            await self._triage(job, late=time.time() - job.created > self.tunables["stale_after"] + COALESCE_SECONDS)
        elif job.kind == "bank":
            await self._build_bank()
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

    async def _ask(
        self,
        task_name: str,
        instructions: str,
        *,
        struct: dict[str, Any] | None = None,
        attachments: list[dict[str, str]] | None = None,
        timeout: float = LLM_TIMEOUT,
    ) -> Any:
        started = time.monotonic()
        payload: dict[str, Any] = {
            "task_name": task_name,
            "entity_id": self.options[CONF_AI_TASK_ENTITY],
            "instructions": instructions,
            "structure": struct or structure(),
        }
        if attachments:
            payload["attachments"] = attachments
        try:
            async with asyncio.timeout(timeout):
                resp = await self.hass.services.async_call(
                    "ai_task", "generate_data", payload, blocking=True, return_response=True
                )
        except Exception as err:  # noqa: BLE001 - any failure means fall back
            _LOGGER.warning("House Watch LLM call failed: %s", err)
            self.llm_available = False
            return None
        self.llm_available = True
        self.last_llm_latency = round(time.monotonic() - started, 2)
        return (resp or {}).get("data")

    async def _snap(self, camera: str) -> None:
        """Keep a frame from the moment of detection; by the time the model looks, it may be gone."""
        base = self.hass.config.media_dirs.get("local")
        if not base or not self.hass.services.has_service("camera", "snapshot"):
            return
        now = time.time()
        name = f"{camera.split('.', 1)[1]}-{int(now)}.jpg"
        folder = os.path.join(base, SNAP_FOLDER)
        try:
            await self.hass.async_add_executor_job(_prepare_snap_folder, folder)
            await self.hass.services.async_call(
                "camera", "snapshot", {"entity_id": camera, "filename": os.path.join(folder, name)}, blocking=True
            )
        except Exception:  # noqa: BLE001
            _LOGGER.debug("House Watch couldn't keep a snapshot from %s", camera, exc_info=True)
            return
        self._snaps[camera] = (now, f"media-source://media_source/local/{SNAP_FOLDER}/{name}")

    async def _look(self, camera: str, kind: str) -> dict[str, Any] | None:
        """One snapshot through one allowed camera, described by the VLM."""
        st = self.hass.states.get(camera)
        name = st.name if st else camera
        started = time.monotonic()
        snap = self._snaps.get(camera)
        media = snap[1] if snap and time.time() - snap[0] < 120 else f"media-source://camera/{camera}"
        answer = await self._ask(
            "House Watch look",
            vision_instructions(kind, name, {"time": dt_util.now().strftime("%H:%M"), "dark": self.dark}),
            struct=vision_structure(),
            attachments=[{"media_content_id": media, "media_content_type": "image/jpeg"}],
            timeout=VISION_TIMEOUT,
        )
        seen = validate_vision(answer)
        if seen is None:
            return None
        seen |= {"camera": camera, "camera_name": name, "latency_s": round(time.monotonic() - started, 2)}
        self.last_seen = seen | {"ts": time.time()}
        return seen

    async def _triage(self, job: _Job, *, late: bool = False) -> None:
        seen: list[dict[str, Any]] = []
        if job.looks:
            results = await asyncio.gather(*(self._look(cam, kind) for cam, kind in job.looks))
            seen = [r for r in results if r]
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
            guidance=self._guidance_lines(),
            seen=[f"{s['camera_name']}: {s['description']}" for s in seen],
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
        finding = self._emit_llm(
            verdict,
            "triage",
            rarity=None,
            evidence={
                "items": items_text,
                "evidence": first[2].summary(),
                "seen": seen,
            },
            default_ids=[o.entity_id for o, _, _ in job.items],
            late=late,
        )
        if finding is not None and seen and not late:
            await self._talk_back(finding, seen)

    async def _review(self, job: _Job) -> None:
        instructions = build_instructions(
            task="Things on, open or running longer than usual (pick the single most important, or ignore)",
            persona=self.options.get(CONF_PERSONA) or DEFAULT_PERSONA,
            house_notes=self.options.get(CONF_HOUSE_NOTES, ""),
            context=self._context(),
            items=job.lines,
            recent=self._recent_lines(15),
            feedback=self._feedback_lines(set(job.entity_ids)),
            guidance=self._guidance_lines(),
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
        late: bool = False,
    ) -> Finding | None:
        # Ignores are still recorded in shadow mode so the household can see what it skipped.
        if verdict["verdict"] == SEVERITY_IGNORE and not self.switches["shadow_mode"]:
            return None
        finding = Finding(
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
        )
        self._emit(finding, from_llm=True, late=late)
        return finding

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

    def _emit(self, finding: Finding, *, from_llm: bool, reminder: bool = False, late: bool = False) -> None:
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
            if late and r.panels:
                r = Route(panels=False, phones=True, advisory=True, reason=f"{r.reason}; late, so not spoken")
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

    # ---- routing ---------------------------------------------------------

    def _panels(self) -> list[Panel]:
        quiet = set(self.options.get(CONF_QUIET_AREAS) or [])
        out = []
        for ent in self.options.get(CONF_SPEAKERS) or []:
            st = self.hass.states.get(ent)
            area = self._info(ent, st).area_id if st is not None else None
            out.append(Panel(entity_id=ent, area_id=area, sleeping=area in quiet))
        return out

    def _phone_owners(self) -> dict[str, str]:
        """mobile_app notify service -> person entity, from each person's trackers."""
        ent_reg = er.async_get(self.hass)
        dev_reg = dr.async_get(self.hass)
        owners: dict[str, str] = {}
        for st in self.hass.states.async_all("person"):
            for tracker in st.attributes.get("device_trackers") or []:
                entry = ent_reg.async_get(tracker)
                if entry is None or entry.device_id is None or entry.platform != "mobile_app":
                    continue
                device = dev_reg.async_get(entry.device_id)
                if device is None:
                    continue
                for name in (device.name, device.name_by_user):
                    if name:
                        owners[f"mobile_app_{slugify(name)}"] = st.entity_id
        return owners

    def _phones(self) -> list[Phone]:
        owners = self._phone_owners()
        return [
            Phone(service=svc.removeprefix("notify."), person=owners.get(svc.removeprefix("notify.")))
            for svc in self.options.get(CONF_NOTIFY_SERVICES) or []
        ]

    def _actors(self, finding: Finding) -> set[str]:
        """People who asked for whatever this finding is about, if known."""
        ids = set(finding.entity_ids)
        if not ids:
            return set()
        subjects = [o for o in self.timeline if o.entity_id in ids]
        devices = {o.device_id for o in subjects if o.device_id}
        areas = {o.area_id for o in subjects if o.area_id}
        names: set[str] = set()
        for o in self.timeline:
            if o.ts < finding.ts - 600 or not is_request(o):
                continue
            if o.entity_id in ids or o.device_id in devices or o.area_id in areas:
                for key in ("by", "actor"):
                    if o.attrs.get(key):
                        names.add(str(o.attrs[key]).strip().lower())
        people: set[str] = set()
        for st in self.hass.states.async_all("person"):
            full = st.name.strip().lower()
            first = full.split(" ")[0] if full else ""
            if any(n == full or (first and n.split(" ")[0] == first) for n in names):
                people.add(st.entity_id)
        return people

    async def _deliver(self, finding: Finding, r: Route, *, escalated: bool = False) -> None:
        panels = self._panels()
        phones = self._phones()
        sent_panels = list(finding.delivery.get("panel_targets", []))
        sent_phones = list(finding.delivery.get("phone_targets", []))
        why: list[str] = []
        p_targets: list[str] = []
        ph_targets: list[str] = []
        if r.panels:
            p_targets, p_why = choose_panels(
                panels, last_motion=self.last_motion, now=time.time(), profile=finding.profile, escalated=escalated
            )
            why.append(f"panels: {p_why}")
        if r.phones:
            ph_targets, ph_why = choose_phones(
                phones,
                profile=finding.profile,
                severity=finding.severity,
                actor_people=self._actors(finding),
                escalated=escalated,
            )
            why.append(f"phones: {ph_why}")
        p_new = [p for p in p_targets if p not in sent_panels]
        ph_new = [p for p in ph_targets if p not in sent_phones]
        finding.delivery["panel_targets"] = sent_panels + p_new
        finding.delivery["phone_targets"] = sent_phones + ph_new
        finding.delivery["routing"] = finding.delivery.get("routing", []) + [
            ("escalated " if escalated else "") + "; ".join(why)
        ]
        if r.panels and (p_new or (not panels and not escalated)):
            # No speakers listed: the announcement script decides where.
            await self._speak(finding.headline, p_new)
        if ph_new:
            await self._push(finding, ph_new)
        if not escalated and not finding.shadow:
            all_panels = (
                choose_panels(
                    panels, last_motion=self.last_motion, now=time.time(), profile=finding.profile, escalated=True
                )[0]
                if r.panels
                else []
            )
            all_phones = [p.service for p in phones] if r.phones else []
            if needs_escalation(
                finding.severity,
                finding.profile,
                first_panels=p_targets,
                all_panels=all_panels,
                first_phones=ph_targets,
                all_phones=all_phones,
            ):
                self._schedule_escalation(finding, r)
        self._save_later()
        self.notify_entities()

    def _schedule_escalation(self, finding: Finding, r: Route) -> None:
        @callback
        def _fire(_now: datetime) -> None:
            self._escalations.pop(finding.id, None)
            if finding.acked or finding.resolved or finding.feedback:
                return
            finding.delivery["escalated"] = True
            self.hass.async_create_task(self._deliver(finding, r, escalated=True))

        self._cancel_escalation(finding.id)
        self._escalations[finding.id] = async_call_later(self.hass, self.tunables["escalate_after"] * 60, _fire)

    def _cancel_escalation(self, finding_id: str) -> None:
        cancel = self._escalations.pop(finding_id, None)
        if cancel:
            cancel()

    async def _speak(self, message: str, speakers: list[str] | None = None) -> None:
        script = self.options.get(CONF_ANNOUNCE_SCRIPT)
        try:
            if script:
                data: dict[str, Any] = {"message": message}
                if speakers:
                    data["speakers"] = speakers
                await self.hass.services.async_call("script", script.split(".", 1)[1], data, blocking=False)
                return
            tts = self.options.get(CONF_TTS_ENTITY)
            targets = speakers or self.options.get(CONF_SPEAKERS) or []
            if tts and targets:
                await self.hass.services.async_call(
                    "tts",
                    "speak",
                    {"media_player_entity_id": targets, "message": message},
                    target={"entity_id": tts},
                    blocking=False,
                )
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("House Watch could not speak: %s", err)

    async def _push(self, finding: Finding, services: list[str]) -> None:
        actions = [
            {"action": f"{ACTION_PREFIX}|ack|{finding.id}", "title": "Got it"},
            {"action": f"{ACTION_PREFIX}|not_useful|{finding.id}", "title": "Not useful"},
            {"action": f"{ACTION_PREFIX}|never|{finding.id}", "title": "Never for this"},
        ]
        data: dict[str, Any] = {"actions": actions, "tag": finding.dedupe_key[:64]}
        if finding.severity == SEVERITY_ALERT:
            data["push"] = {"interruption-level": "time-sensitive"}
        for svc in services:
            try:
                await self.hass.services.async_call(
                    "notify",
                    svc,
                    {"title": "House Watch", "message": finding.headline, "data": data},
                    blocking=False,
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("House Watch could not notify %s: %s", svc, err)

    # ---- talk-back through an outdoor camera speaker ----------------------

    def _speaker_for_camera(self, camera: str) -> str | None:
        ent_reg = er.async_get(self.hass)
        entry = ent_reg.async_get(camera)
        if entry is None or entry.device_id is None:
            return None
        for other in er.async_entries_for_device(ent_reg, entry.device_id):
            if other.domain == "media_player" and not other.disabled_by:
                return other.entity_id
        return None

    async def _talk_back(self, finding: Finding, seen: list[dict[str, Any]]) -> None:
        """Night or away, a real alert, someone in view: one clean line, once per visit."""
        if not self.switches["talk_back"] or finding.shadow or finding.severity != SEVERITY_ALERT:
            return
        if finding.profile not in (PROFILE_NIGHT, PROFILE_AWAY):
            return
        tts = self.options.get(CONF_TTS_ENTITY)
        if not tts:
            return
        now = time.time()
        for look in seen:
            cam = look["camera"]
            if not look.get("people") or now - self._talkback_last.get(cam, 0) < TALKBACK_GAP:
                continue
            speaker = self._speaker_for_camera(cam)
            if speaker is None:
                continue
            self._talkback_last[cam] = now
            line = talkback_line(self.options.get(CONF_TALKBACK_MESSAGE, ""), look)
            try:
                await self.hass.services.async_call(
                    "tts",
                    "speak",
                    {"media_player_entity_id": speaker, "message": line},
                    target={"entity_id": tts},
                    blocking=False,
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("House Watch could not talk back on %s: %s", speaker, err)
                continue
            finding.delivery.setdefault("talk_back", []).append({"speaker": speaker, "said": line})
        self.notify_entities()

    # ---- acknowledgement and feedback --------------------------------------

    def acknowledge(self, finding_id: str | None = None) -> bool:
        """Someone has seen it: stop escalating this situation."""
        target = None
        for rec in reversed(self.records):
            if (finding_id is None and rec.acked is None and rec.delivery.get("phone_targets")) or rec.id == finding_id:
                target = rec
                break
        if target is None:
            return False
        now = time.time()
        for rec in self.records:
            if rec.dedupe_key == target.dedupe_key and rec.acked is None:
                rec.acked = now
                self._cancel_escalation(rec.id)
        self._save_later()
        self.notify_entities()
        return True

    @callback
    def _on_mobile_action(self, event: Event) -> None:
        action = str(event.data.get("action", ""))
        if not action.startswith(f"{ACTION_PREFIX}|"):
            return
        _prefix, verdict, finding_id = (action.split("|") + ["", ""])[:3]
        if verdict == "ack":
            self.acknowledge(finding_id)
        else:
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
        if target.acked is None:
            target.acked = time.time()
        self._cancel_escalation(target.id)
        if verdict == "never":
            self.suppressed[target.dedupe_key] = 0
        self._save_later()
        self.notify_entities()
        return True

    def snooze(self, dedupe_key: str, hours: float, *, by: str | None = None) -> None:
        """Silence a situation for some hours (0 = until un-snoozed)."""
        prev = self.suppressed.get(dedupe_key)
        self.suppressed[dedupe_key] = 0 if hours <= 0 else time.time() + hours * 3600
        if by is not None:
            what = "for good" if hours <= 0 else f"for {hours:g} hours"
            self._log_change("snooze", f"silence '{dedupe_key}' {what}", {"key": dedupe_key, "prev": prev}, by)
        for rec in self.records:
            if rec.dedupe_key == dedupe_key:
                self._cancel_escalation(rec.id)
        self._save_later()

    def unsnooze(self, dedupe_key: str) -> None:
        """Remove a snooze or a 'never'."""
        self.suppressed.pop(dedupe_key, None)
        self._save_later()

    def _resolve_key(self, key: str) -> None:
        for rec in self.records:
            if rec.dedupe_key == key and not rec.resolved:
                rec.resolved = True
                self._cancel_escalation(rec.id)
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
                self._cancel_escalation(rec.id)
                changed = True
        if changed:
            self.notify_entities()

    # ------------------------------------------------------------------
    # Guidance from the household, and undo
    # ------------------------------------------------------------------

    def _guidance_lines(self) -> list[str]:
        return [g["text"] for g in self.guidance]

    def _log_change(self, kind: str, summary: str, data: dict[str, Any], by: str | None) -> None:
        self.changes.append({"kind": kind, "summary": summary, "data": data, "by": by, "ts": time.time()})
        del self.changes[:-MAX_CHANGES]

    def add_guidance(self, text: str, *, by: str | None = None) -> dict[str, Any]:
        """Remember a standing instruction; it is read before every judgement."""
        item = {"id": uuid.uuid4().hex[:8], "text": text, "ts": time.time(), "by": by}
        self.guidance.append(item)
        del self.guidance[:-MAX_GUIDANCE]
        self._log_change("guidance_add", f"remember: {text}", {"id": item["id"]}, by)
        self._save_later()
        self.notify_entities()
        return item

    def remove_guidance(self, guidance_id: str, *, by: str | None = None) -> bool:
        """Forget a standing instruction."""
        item = next((g for g in self.guidance if g["id"] == guidance_id), None)
        if item is None:
            return False
        self.guidance.remove(item)
        self._log_change("guidance_remove", f"forget: {item['text']}", {"item": item}, by)
        self._save_later()
        self.notify_entities()
        return True

    def set_guidance(self, texts: list[str]) -> None:
        """Replace the guidance list (from Configure), keeping ids of unchanged lines."""
        by_text = {g["text"]: g for g in self.guidance}
        new = []
        for text in texts:
            text = " ".join(text.split())[:300]
            if text:
                new.append(
                    by_text.get(text) or {"id": uuid.uuid4().hex[:8], "text": text, "ts": time.time(), "by": None}
                )
        self.guidance = new[-MAX_GUIDANCE:]
        self._save_later()
        self.notify_entities()

    def last_change(self) -> dict[str, Any] | None:
        """The latest change made by chat."""
        return self.changes[-1] if self.changes else None

    def undo_last_change(self) -> str | None:
        """Reverse the latest change made by chat."""
        if not self.changes:
            return None
        change = self.changes.pop()
        data = change["data"]
        if change["kind"] == "guidance_add":
            self.guidance = [g for g in self.guidance if g["id"] != data["id"]]
        elif change["kind"] == "guidance_remove":
            self.guidance.append(data["item"])
        elif change["kind"] == "snooze":
            if data.get("prev") is None:
                self.suppressed.pop(data["key"], None)
            else:
                self.suppressed[data["key"]] = data["prev"]
        self._save_later()
        self.notify_entities()
        return change["summary"]

    def find(self, finding_id: str | None) -> Finding | None:
        """A finding by id, or the latest one worth talking about."""
        for rec in reversed(self.records):
            if finding_id:
                if rec.id == finding_id:
                    return rec
            elif rec.severity != SEVERITY_IGNORE:
                return rec
        return None

    def is_suppressed(self, key: str) -> bool:
        """True when a situation is snoozed or set to never."""
        until = self.suppressed.get(key)
        return until is not None and (until == 0 or until > time.time())

    # ------------------------------------------------------------------
    # Personality: the nightly phrase bank
    # ------------------------------------------------------------------

    @callback
    def queue_bank(self, _now: datetime | None = None) -> None:
        """Ask for fresh lines (runs after everything urgent)."""
        if self._llm_ready() and self.style != "off" and self._rules:
            self._queue.put_nowait(_Job(priority=9, created=time.time(), kind="bank"))

    @callback
    def _nightly(self, _now: datetime) -> None:
        self.queue_bank()

    async def _build_bank(self) -> None:
        persona = self.options.get(CONF_PERSONA) or DEFAULT_PERSONA
        for rule in self._rules:
            parts = [f"'{rule.title}': something is {' or '.join(rule.states)}"]
            if rule.only_when_dark:
                parts.append("after dark")
            if rule.for_minutes:
                parts.append(f"for at least {int(rule.for_minutes)} minutes")
            plain = rule.headline("{name}", rule.states[0], max(rule.for_minutes, 1))
            answer = await self._ask(
                "House Watch phrase bank",
                bank_instructions(situation=" ".join(parts), plain=plain, style=self.style, persona=persona),
                struct=bank_structure(),
                timeout=120,
            )
            if not isinstance(answer, dict):
                continue
            for tier in ("first", "repeat"):
                raw = answer.get(tier) or []
                self.bank.set_lines(rule.rule_id, tier, raw if isinstance(raw, list) else [raw], {"name"})
        self.bank.prune({r.rule_id for r in self._rules})
        self.bank.style = self.style
        self.bank.built_at = time.time()
        self._save_later()

    # ------------------------------------------------------------------
    # Self-monitoring
    # ------------------------------------------------------------------

    @callback
    def _tick_health(self, _now: datetime) -> None:
        """Announce when House Watch itself has been unwell for a few minutes."""
        state, checks = self.health()
        now = time.time()
        if state == "ok":
            self._health_bad_since = None
            if self._health_announced != "ok":
                self._health_announced = "ok"
                self._resolve_key("self:health")
            return
        if self._health_bad_since is None:
            self._health_bad_since = now
            return
        if now - self._health_bad_since < HEALTH_GRACE * 60 or self._health_announced == state:
            return
        self._health_announced = state
        problems = checks.get("problems") or ["something is wrong"]
        self._emit(
            Finding(
                id=uuid.uuid4().hex[:12],
                ts=now,
                source="self-check",
                severity=SEVERITY_ALERT,
                headline=f"House Watch needs a look: {'; '.join(problems)}.",
                reason=f"Health is {state}: {checks}",
                dedupe_key="self:health",
                profile=self.profile,
            ),
            from_llm=False,
            reminder=True,
        )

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
        """Overall health and per-check detail. `problems` lists what's wrong in plain words."""
        checks: dict[str, Any] = {}
        problems: list[str] = []
        ai = self.options.get(CONF_AI_TASK_ENTITY)
        if not ai:
            checks["llm"] = "not configured"
        elif not self.switches["llm_triage"]:
            checks["llm"] = "switched off"
        else:
            st = self._state(ai)
            if st in (None, STATE_UNAVAILABLE) or self.llm_available is False:
                checks["llm"] = "unavailable"
                problems.append("the language model isn't answering")
            else:
                checks["llm"] = "ok"
        checks["llm_latency_s"] = self.last_llm_latency
        speak_target = self.options.get(CONF_ANNOUNCE_SCRIPT) or self.options.get(CONF_TTS_ENTITY)
        checks["speaking"] = "configured" if speak_target else "not configured"
        if speak_target and self._state(speak_target) in (None, STATE_UNAVAILABLE):
            checks["speaking"] = "unavailable"
            problems.append("announcements are unavailable")
        speakers = self.options.get(CONF_SPEAKERS) or []
        offline = [s for s in speakers if self._state(s) in (None, STATE_UNAVAILABLE)]
        checks["speakers_offline"] = offline
        if speakers and len(offline) == len(speakers):
            problems.append("every announcement speaker is offline")
        checks["queue_depth"] = self.queue_depth
        if self.queue_depth > 10:
            problems.append("judgements are queuing up")
        if self._tasks and all(t.done() for t in self._tasks if t.get_name().startswith("house_watch_worker")):
            problems.append("the judging worker has stopped")
        checks["baseline"] = self.bootstrap_state
        checks["baseline_entities"] = len(self.baseline.counts)
        age = None if self.last_event_ts is None else int(time.time() - self.last_event_ts)
        checks["seconds_since_last_event"] = age
        if age is not None and age > 1800:
            problems.append("no events from the house for over half an hour")
        checks["problems"] = problems
        state = "ok" if not problems else ("degraded" if len(problems) == 1 else "failed")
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
        persons, wanted = self._history_entities()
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
            await self._seed_since()
        self.baseline.built_at = time.time()
        self._save_later()
        self.notify_entities()

    def _history_entities(self) -> tuple[list[str], list[str]]:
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
        return persons, wanted

    async def _seed_since(self) -> None:
        """Learn when each entity entered its current state, from the recorder."""
        try:
            from homeassistant.components.recorder import get_instance, history
        except ImportError:
            return
        _persons, wanted = self._history_entities()
        wanted = [e for e in wanted if not e.startswith("sensor.")]
        end = dt_util.utcnow()
        last: dict[str, list[Any]] = {}  # entity_id -> [state, when it last changed]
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
                for entity_id, items in states.items():
                    for raw in items:
                        ts, state = _history_point(raw)
                        if state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                            continue  # outages and restarts don't end a state
                        cur = last.get(entity_id)
                        if cur is None or cur[0] != state:
                            last[entity_id] = [state, ts]
                await asyncio.sleep(0)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("House Watch couldn't learn state durations from history")
            return
        # History is the authority, unless the entity has moved on since.
        for entity_id, (state, ts) in last.items():
            st = self.hass.states.get(entity_id)
            if st is not None and st.state == state:
                self.since[entity_id] = [state, ts]
        self._since_seeded = True
        self._save_later()

    def _learn_history(self, states: dict[str, list[Any]], persons: list[str]) -> None:
        val = _history_point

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


def _history_point(s: Any) -> tuple[float, str]:
    """(timestamp, state) from a recorder row or State."""
    if isinstance(s, State):
        return s.last_changed.timestamp(), s.state
    ts = s.get("last_changed")
    ts = ts.timestamp() if isinstance(ts, datetime) else dt_util.parse_datetime(str(ts)).timestamp()
    return ts, str(s.get("state"))


def _norm_plate(plate: Any) -> str:
    """Upper-case a plate and drop spaces and punctuation."""
    return "".join(ch for ch in str(plate).upper() if ch.isalnum())


def parse_known_plates(text: str) -> dict[str, str]:
    """Read the Known plates option.

    One vehicle per line: ``ABC123, ABC1Z3 = Name``. Every plate before the
    ``=`` (commas between them) belongs to that name, so a camera's usual
    misreads can sit next to the real plate. A line without ``=`` is a list
    of plates with no name.
    """
    known: dict[str, str] = {}
    for line in text.splitlines():
        plates, _, name = line.partition("=")
        for plate in plates.split(","):
            norm = _norm_plate(plate)
            if norm:
                known[norm] = name.strip()
    return known


def _stale_event(state: str, now: float) -> bool:
    """An event entity's state is when the event happened; old ones are replays."""
    when = dt_util.parse_datetime(state)
    return when is None or now - when.timestamp() > STALE_EVENT_SECONDS


def _prepare_snap_folder(folder: str) -> None:
    """Make the snapshot folder and keep only the newest few frames."""
    os.makedirs(folder, exist_ok=True)
    files = sorted(
        (f for f in os.listdir(folder) if f.endswith(".jpg")), key=lambda f: os.path.getmtime(os.path.join(folder, f))
    )
    for f in files[:-SNAP_KEEP]:
        with contextlib.suppress(OSError):
            os.remove(os.path.join(folder, f))
