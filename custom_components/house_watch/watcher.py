"""The wiring: builds every node and connects the stages in order.

Read this file top to bottom to see how House Watch works. There is no
decision-making here; each step calls a node that does one job, and every
node lives in the folder named after its stage:

    state change
      -> ingest/   gates drop what isn't worth watching; enrichers add facts
      -> learn/    remember it, and keep the picture of normal up to date
      -> detect/   reasons it might matter (rare, new, unexplained, away, plate),
                   and the dots joined in words (what changed just before, what
                   it usually follows, how often it has happened)
      -> batch/    wait 20 s, split, prioritise, queue
      -> judge/    ask the local LLM (or fall back); a timed second opinion
                   from a thinking model for anything worth telling someone
      -> deliver/  snooze / cooldown / route / speak / push / escalate

Beside that, nothing picked out: every change is also noted for patrol/,
with the facts code worked out about it. Every few minutes the model reads
the lot as one picture and keeps its own notebook (recorded only, never
sent).

Meters picked in Configure branch off after ingest into power/: their
readings become facts in words ("Hot water: stopped -> started"), which
join the timeline like any other change. Raw watts never reach the model.

Loops that run on timers: rules/ (always tell me), review/ (left on too
long), patrol/ (the model's look over everything), health/ (self-check), personality/ (nightly phrase bank), and
learn/bootstrap.py and learn/bootstrap_power.py (history, once). household/
handles what people tell House Watch (acknowledge, feedback, snooze,
guidance, undo); findings/ closes and looks up findings; lookup/ answers
questions about recorded history for chat and the second opinion.

The rest of the integration (entities, services, chat tools) talks to the
public methods at the bottom of this class.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from collections.abc import Callable, Coroutine
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_time_change, async_track_time_interval

from . import ingest
from .batch.batcher import Batcher
from .const import ACTION_PREFIX, CONF_LAYOUT, SIGNAL_UPDATE, SUBENTRY_ALWAYS_RULE
from .deliver.delivery import Delivery
from .deliver.escalation import Escalations
from .deliver.send import Sender
from .deliver.talk_back import TalkBack
from .detect import build_detectors, reasons_for
from .detect.evidence import gather
from .detect.glass import glass_facts
from .detect.inside_door import inside_door
from .detect.inside_first import inside_first
from .detect.join_dots import joined_dots, seen_before_line
from .detect.just_before import READING_WINDOW, changed_just_before
from .detect.moment import Moment
from .detect.new_entity import is_new_to_house
from .detect.numeric_spike import NumericSpike
from .detect.route import route_facts
from .detect.unknown_plate import UnknownPlate
from .findings import lookup
from .findings.resolve import resolve_about, resolve_if_rested, resolve_key
from .health.checks import Vitals, check_health
from .health.self_alert import SelfAlert
from .house import House, Settings
from .house.renamed_options import renamed_in
from .household import guidance as guidance_node
from .household.acknowledge import acknowledge
from .household.change_log import log_change
from .household.feedback import give_feedback
from .household.snooze import is_snoozed, snooze, unsnooze
from .household.undo import undo_last_change
from .ingest import replay
from .ingest.change import Change
from .ingest.observation import build as build_observation
from .judge.ask import AskAI
from .judge.jobs import Job, JobQueue
from .judge.judge_events import JudgeEvents
from .judge.judge_review import JudgeReview
from .judge.late import is_late
from .judge.second_opinion import SecondOpinion
from .learn.bootstrap import Bootstrap
from .learn.bootstrap_power import learn_power_history
from .learn.last_motion import note_motion
from .learn.learn_change import learn_change
from .learn.learn_value import SPIKE, learn_spike, learn_value
from .learn.pairs import learn_pair
from .learn.renamed import carry_over
from .learn.seed_since import seed_since
from .learn.state_since import note_since, since_ts
from .learn.timeline import remember
from .lookup import around as around_lookup
from .lookup import history as history_lookup
from .lookup import what_happened as what_happened_lookup
from .lookup.how_often import how_often
from .lookup.route import find_way
from .lookup.which_entity import which_entity
from .memory import Memory
from .models import Candidate, Evidence, Finding
from .patrol.feed import Seen, note_seen
from .patrol.notebook import Note
from .patrol.patrol import Patrol
from .personality.phrase_bank import PhraseBank
from .personality.write_lines import write_lines
from .power.meter_reading import MeterReadings, PowerFact
from .review.situation_review import SituationReview
from .rules.always_tell_me import AlwaysTellMe
from .rules.rule import AlwaysRule
from .vision.look import Look
from .vision.snapshot import Snapshots

_LOGGER = logging.getLogger(__name__)

RULE_TICK = timedelta(seconds=30)
NIGHTLY_BANK = {"hour": 3, "minute": 17, "second": 0}
NEW_RULE_BANK_DELAY = 120  # seconds after start before writing lines for new rules
BANK_PRIORITY = 9
RENAME_SETTLE = 5  # seconds to wait for the rest of a device rename before following it in the settings


class Watcher:
    """One House Watch instance: the nodes, wired together."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Build every node. Nothing runs until async_start."""
        self.hass = hass
        self.entry = entry
        self.settings = Settings()
        self.house = House(hass, entry, self.settings)
        self.memory = Memory(hass, entry.entry_id)
        notify = self.notify_entities

        # Judge and vision
        self.ask = AskAI(self.house)
        self.second_opinion = SecondOpinion(self.house, self.ask)
        self.jobs = JobQueue()
        self.snapshots = Snapshots(hass)
        self.look = Look(self.house, self.ask, self.snapshots)
        # Deliver
        self.escalations = Escalations(hass)
        self.send = Sender(self.house, self.memory, self.escalations, notify)
        self.delivery = Delivery(self.house, self.memory, self.send, notify)
        self.talk_back = TalkBack(self.house, notify)
        emit = self.delivery.emit
        # Power, detect and batch
        self.meters = MeterReadings(self.house, self.memory)
        self.detectors = build_detectors(UnknownPlate(self.house, self.memory))
        self.numeric_spike = NumericSpike(self.memory)
        self.batcher = Batcher(self.house, self.ask, self.snapshots, self.jobs, notify)
        # Judge
        self.judge_events = JudgeEvents(
            self.house, self.memory, self.ask, self.look, self.talk_back, emit, self.second_opinion, self.stand_down
        )
        self.judge_review = JudgeReview(self.house, self.memory, self.ask, emit)
        # Loops
        self.rules = AlwaysTellMe(self.house, self.memory, self.configured_rules(), emit, self.resolve)
        self.review = SituationReview(self.house, self.memory, self.jobs)
        self.patrol = Patrol(self.house, self.memory, self.ask, self.jobs, self.delivery, notify)
        self.self_alert = SelfAlert(emit, self.resolve)
        self.bootstrap = Bootstrap(self.house, self.memory, notify)
        self._unsubs: list[Callable[[], None]] = []
        self._renamed: dict[str, str] = {}  # old entity id -> new, waiting to be followed in the settings

    # ------------------------------------------------------------------
    # Start and stop
    # ------------------------------------------------------------------

    def configured_rules(self) -> list[AlwaysRule]:
        """Always-tell-me rules from the entry's subentries."""
        return [
            AlwaysRule.from_subentry(sub.subentry_id, sub.title, dict(sub.data))
            for sub in self.entry.subentries.values()
            if sub.subentry_type == SUBENTRY_ALWAYS_RULE
        ]

    async def async_start(self) -> None:
        """Load memory, subscribe to the house, and start the loops and workers."""
        since_current = await self.memory.async_load()
        bus = self.hass.bus
        self._unsubs += [
            bus.async_listen(EVENT_STATE_CHANGED, self._on_state_changed),
            bus.async_listen("mobile_app_notification_action", self._on_mobile_action),
            bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._on_registry_update),
            async_track_time_interval(self.hass, self.rules.tick, RULE_TICK),
            async_track_time_interval(self.hass, self.review.tick, timedelta(minutes=1)),
            async_track_time_interval(self.hass, self.patrol.tick, timedelta(minutes=1)),
            async_track_time_interval(self.hass, self._tick_health, timedelta(minutes=1)),
            async_track_time_change(self.hass, self.queue_bank, **NIGHTLY_BANK),
        ]
        self.jobs.start_workers(self.hass, self.entry, self._run_job, self.notify_entities)
        if self.rules.rules and any(r.rule_id not in self.memory.bank.lines for r in self.rules.rules):
            # New rules get lines soon rather than waiting for the night.
            self._unsubs.append(async_call_later(self.hass, NEW_RULE_BANK_DELAY, self.queue_bank))
        if self.memory.baseline.built_at is None:
            self._background(self.bootstrap.run(), "house_watch_bootstrap")
        else:
            self.bootstrap.state = "done"
            if not since_current:
                # Durations not learned yet (or learned by an older, faulty pass): learn them once.
                self._background(seed_since(self.house, self.memory), "house_watch_since")
        # Meters picked since last time: learn how their loads have run from history.
        self._background(learn_power_history(self.house, self.memory), "house_watch_power_history")

    async def async_stop(self) -> None:
        """Unsubscribe, stop timers and workers, and save."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self.batcher.stop()
        self.escalations.cancel_all()
        self.jobs.stop()
        await self.memory.async_save()

    def _background(self, coro: Coroutine[Any, Any, None], name: str) -> None:
        self.jobs.tasks.append(self.entry.async_create_background_task(self.hass, coro, name))

    @callback
    def notify_entities(self) -> None:
        """Tell House Watch's entities to refresh."""
        async_dispatcher_send(self.hass, f"{SIGNAL_UPDATE}_{self.entry.entry_id}")

    @callback
    def _on_registry_update(self, event: Event) -> None:
        entity_id, old_id = event.data.get("entity_id", ""), event.data.get("old_entity_id")
        self.house.forget(entity_id)
        if not old_id or old_id == entity_id:
            return
        # A new entity id: keep what was learned now, and follow it in the settings in a moment.
        # Changing the settings reloads House Watch, and a device rename gives several entities
        # new ids at once, so wait for them all before doing it.
        self.house.forget(old_id)
        carry_over(self.memory, old_id, entity_id)
        if not self._renamed:
            self._unsubs.append(async_call_later(self.hass, RENAME_SETTLE, self._follow_renames))
        self._renamed[old_id] = entity_id

    @callback
    def _follow_renames(self, _now: datetime | None = None) -> None:
        """Point the options and the always-tell-me rules at the new entity ids."""
        renamed, self._renamed = self._renamed, {}
        options: dict[str, Any] = dict(self.entry.options)
        rules = {sub.subentry_id: dict(sub.data) for sub in self.entry.subentries.values()}
        for old_id, entity_id in renamed.items():
            options = renamed_in(options, old_id, entity_id, in_brackets=(CONF_LAYOUT,)) or options
            rules = {key: renamed_in(data, old_id, entity_id) or data for key, data in rules.items()}
        entries = self.hass.config_entries
        for sub in list(self.entry.subentries.values()):
            if rules[sub.subentry_id] != dict(sub.data):
                entries.async_update_subentry(self.entry, sub, data=rules[sub.subentry_id])
        if options != dict(self.entry.options):
            entries.async_update_entry(self.entry, options=options)

    # ------------------------------------------------------------------
    # The main flow: one state change, start to finish
    # ------------------------------------------------------------------

    @callback
    def _on_state_changed(self, event: Event[EventStateChangedData]) -> None:
        memory, settings = self.memory, self.settings

        # 1. Ingest: the gates
        change = Change.from_event(event)
        if change is None or ingest.first_drop_reason(change, self.house):
            return
        if not change.is_event:
            note_since(memory.since, change.entity_id, change.new.state, change.ts)
        why_replay = replay.check(change)
        if why_replay:
            if why_replay == replay.RESTORED and change.domain != "sensor":
                self.rules.check_entity(change.entity_id, change.new)  # a door open before a restart is still open
            return

        # 1. Ingest: build the observation and enrich it
        memory.last_event_ts = change.ts
        obs = build_observation(change, self.house)
        ingest.enrich(change, obs, self.house)
        _LOGGER.debug("House Watch saw %s: %s", obs.entity_id, obs.short())

        # 2. Learn: remember it
        note_motion(memory.last_motion, obs)
        remember(memory.timeline, obs)
        if change.evidence_only:
            note_seen(memory.feed, Seen(obs))
            return  # buttons and scripts are evidence for other changes, not judged themselves

        # Meters picked in Configure take the power path: a reading becomes a fact in words, or nothing.
        role = self.house.power_role(change.entity_id)
        unit = change.new.attributes.get("unit_of_measurement")
        if self.house.is_plug(change.entity_id):
            # A plug's meter is checked against the plug's rating first, whatever else it measures.
            fact = self.meters.plug(obs, unit, change.now)
            if fact is not None:
                self._on_power_fact(fact)
            if not role and self.house.info(change.entity_id, change.new).excluded:
                return  # an ignored entity picked as a plug is watched for its rating only
        if role:
            fact = self.meters(obs, unit, role, change.now)
            if fact is not None:
                self._on_power_fact(fact)
            return

        # Other numeric sensors take their own short path: judged by value, then learned.
        home = self.house.anyone_home
        if change.domain == "sensor":
            # Power swings by the second: a reading has to stay unusual for a while before it counts.
            hold = self.settings.tunables["unusual_power_minutes"] * 60 if obs.device_class == "power" else 0
            reason = self.numeric_spike(obs, change.now, hold)
            if not self.numeric_spike.on_hold(obs.entity_id):
                learn_value(memory.baseline, obs, change.now)  # a reading still being timed isn't normal yet
            if reason:
                before = changed_just_before(obs, memory.timeline, READING_WINDOW)
                flagged = memory.baseline.times_seen(obs.entity_id, SPIKE)
                seen = seen_before_line(flagged, what="an unusual reading on this sensor")
                learn_spike(memory.baseline, obs, change.now, home)
                self.batcher.add(
                    Candidate(obs, [reason], Evidence(facts=joined_dots(obs, before, memory.pairs, seen=seen)))
                )
            return

        # 3. Detect, part one: measure before learning, so a change never counts towards its own normal
        rarity = memory.baseline.rarity(obs.entity_id, obs.new, change.now, home)
        seen = seen_before_line(
            memory.baseline.times_seen(obs.entity_id, obs.new), memory.baseline.typical_duration(obs.entity_id, obs.new)
        )
        novel = is_new_to_house(self.hass, memory.baseline, obs.entity_id, self.bootstrap.state == "done")

        # 2. Learn: update the picture of normal; check rules; close findings that have rested
        if change.is_event:
            learn_change(memory.baseline, obs, None, None, change.now, home)
        else:
            learn_change(memory.baseline, obs, change.old.state, since_ts(memory.since, change.old), change.now, home)
        self.rules.check_entity(change.entity_id, change.new)
        if resolve_if_rested(memory.records, obs.entity_id, obs.new, self.house.state, self.escalations.cancel):
            self.notify_entities()

        # 3. Detect, part two: gather evidence, join the dots, and run the detectors
        window = settings.tunables["evidence_window"]
        evidence = gather(obs, memory.timeline, window)
        before = changed_just_before(obs, memory.timeline, window)
        evidence.facts = joined_dots(
            obs, before, memory.pairs, already_listed=evidence.requests + evidence.presence, seen=seen
        )
        look_back = settings.tunables["route_window"]
        on_the_map = route_facts(obs, memory.timeline, self.house.plan, look_back, self.house.is_open)
        on_the_map += inside_first(obs, memory.timeline, self.house.plan, look_back, self.house.has_motion_sensor)
        on_the_map += inside_door(obs, self.house.plan, self.house.guard, self.house.lived_in)
        glass = glass_facts(obs, memory.timeline, self.house.plan, look_back, self.house.is_open)
        evidence.facts += on_the_map + glass
        learn_pair(memory.pairs, obs, before)  # after the dots are joined, so this time doesn't count
        moment = Moment(
            obs=obs,
            profile=self.house.profile,
            evidence=evidence,
            rarity=rarity,
            rarity_threshold=settings.tunables["rarity_threshold"],
            novel=novel,
            heard_glass=bool(glass),
        )
        reasons, evidence = reasons_for(moment, self.detectors)
        note_seen(memory.feed, Seen(obs, on_the_map + glass, rarity, judged=bool(reasons)))  # for the patrol

        # 4. Batch
        if reasons:
            self.batcher.add(Candidate(obs, reasons, evidence))

    def _on_power_fact(self, fact: PowerFact) -> None:
        """A meter said something in words: remember it like any other change; judge it if it has a reason."""
        memory, obs = self.memory, fact.obs
        _LOGGER.debug("House Watch power fact: %s", obs.short())
        remember(memory.timeline, obs)
        before = changed_just_before(obs, memory.timeline, fact.look_back or self.settings.tunables["evidence_window"])
        dots = joined_dots(obs, before, memory.pairs)
        learn_pair(memory.pairs, obs, before)
        if fact.closes and resolve_about(memory.records, obs.entity_id, self.escalations.cancel):
            self.notify_entities()
        note_seen(memory.feed, Seen(obs, list(fact.facts), judged=bool(fact.reason)))
        if fact.reason:
            self.batcher.add(Candidate(obs, [fact.reason], Evidence(facts=fact.facts + dots)))

    # ------------------------------------------------------------------
    # 5. Judge: the workers run one job at a time
    # ------------------------------------------------------------------

    async def _run_job(self, job: Job) -> None:
        if not self.ask.ready():
            if job.kind == "triage":
                self.judge_events.fall_back(job, "LLM off")
            return
        if job.kind == "triage":
            await self.judge_events(job, late=is_late(job.created, self.settings.tunables["stale_after"]))
        elif job.kind == "bank":
            await write_lines(self.house, self.memory, self.ask, self.rules.rules)
        elif job.kind == "patrol":
            await self.patrol(job)
        else:
            await self.judge_review(job)

    @callback
    def queue_bank(self, _now: datetime | None = None) -> None:
        """Ask for fresh phrase-bank lines (runs after everything urgent)."""
        if self.ask.ready() and self.settings.style != "off" and self.rules.rules:
            self.jobs.put(Job(priority=BANK_PRIORITY, created=time.time(), kind="bank"))

    # ------------------------------------------------------------------
    # Health loop
    # ------------------------------------------------------------------

    @callback
    def _tick_health(self, _now: datetime | None) -> None:
        state, checks = self.health()
        self.self_alert.update(state, checks, self.house.profile)

    def health(self) -> tuple[str, dict[str, Any]]:
        """Overall health and per-check detail."""
        return check_health(
            self.house,
            Vitals(
                llm_available=self.ask.available,
                llm_latency=self.ask.last_latency,
                queue_depth=self.queue_depth,
                workers_stopped=self.jobs.workers_stopped(),
                bootstrap_state=self.bootstrap.state,
                baseline_entities=len(self.memory.baseline.counts),
                last_event_ts=self.memory.last_event_ts,
            ),
        )

    # ------------------------------------------------------------------
    # Household: phone buttons, services and chat
    # ------------------------------------------------------------------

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

    def _changed(self) -> None:
        self.memory.save_later()
        self.notify_entities()

    def acknowledge(self, finding_id: str | None = None) -> bool:
        """Someone has seen it: stop escalating this situation."""
        done = acknowledge(self.memory.records, finding_id, self.escalations.cancel)
        if done:
            self._changed()
        return done

    def feedback(self, finding_id: str | None, verdict: str) -> bool:
        """Apply household feedback to a finding (latest if id is None)."""
        done = give_feedback(self.memory.records, self.memory.suppressed, finding_id, verdict, self.escalations.cancel)
        if done:
            self._changed()
        return done

    def snooze(self, dedupe_key: str, hours: float, *, by: str | None = None) -> None:
        """Silence a situation for some hours (0 = until un-snoozed)."""
        prev = snooze(self.memory.suppressed, dedupe_key, hours)
        if by is not None:
            what = "for good" if hours <= 0 else f"for {hours:g} hours"
            summary = f"silence '{dedupe_key}' {what}"
            log_change(self.memory.changes, "snooze", summary, {"key": dedupe_key, "prev": prev}, by)
        for rec in self.memory.records:
            if rec.dedupe_key == dedupe_key:
                self.escalations.cancel(rec.id)
        self.memory.save_later()

    def unsnooze(self, dedupe_key: str) -> None:
        """Remove a snooze or a 'never'."""
        unsnooze(self.memory.suppressed, dedupe_key)
        self.memory.save_later()

    def is_suppressed(self, key: str) -> bool:
        """True when a situation is snoozed or set to never."""
        return is_snoozed(self.memory.suppressed, key)

    def add_guidance(self, text: str, *, by: str | None = None) -> dict[str, Any]:
        """Remember a standing instruction; it is read before every judgement."""
        item = guidance_node.add_guidance(self.memory.guidance, self.memory.changes, text, by)
        self._changed()
        return item

    def remove_guidance(self, guidance_id: str, *, by: str | None = None) -> bool:
        """Forget a standing instruction."""
        done = guidance_node.remove_guidance(self.memory.guidance, self.memory.changes, guidance_id, by)
        if done:
            self._changed()
        return done

    def set_guidance(self, texts: list[str]) -> None:
        """Replace the guidance list (from Configure)."""
        guidance_node.set_guidance(self.memory.guidance, texts)
        self._changed()

    def last_change(self) -> dict[str, Any] | None:
        """The latest change made by chat."""
        return self.memory.changes[-1] if self.memory.changes else None

    def undo_last_change(self) -> str | None:
        """Reverse the latest change made by chat."""
        summary = undo_last_change(self.memory.changes, self.memory.guidance, self.memory.suppressed)
        if summary is not None:
            self._changed()
        return summary

    def strike_note(self, note_id: str) -> Note | None:
        """The household removes a note from the notebook; the model is told not to write it again."""
        note = self.memory.notebook.strike(note_id)
        if note is not None:
            self._changed()
        return note

    def keep_only_notes(self, note_ids: set[str]) -> list[Note]:
        """Strike every note not in this set (from Configure)."""
        struck = self.memory.notebook.keep_only(note_ids)
        if struck:
            self._changed()
        return struck

    def resolve(self, key: str) -> None:
        """A situation cleared: close its findings, and raise it straight away if it comes back."""
        resolve_key(self.memory.records, key, self.escalations.cancel)
        self.delivery.cooldown.clear(key)
        self.notify_entities()

    def stand_down(self, finding: Finding) -> None:
        """The second opinion disagreed with an alert already raised: close it and stop it escalating."""
        resolve_key(self.memory.records, finding.dedupe_key, self.escalations.cancel)
        self._changed()

    # ------------------------------------------------------------------
    # Views for entities, services and chat
    # ------------------------------------------------------------------

    @property
    def records(self) -> deque[Finding]:
        """Every finding, newest last."""
        return self.memory.records

    @property
    def suppressed(self) -> dict[str, float]:
        """Snoozes: dedupe key -> until (0 = forever)."""
        return self.memory.suppressed

    @property
    def guidance(self) -> list[dict[str, Any]]:
        """Standing guidance."""
        return self.memory.guidance

    @property
    def notebook(self) -> list[Note]:
        """The notes, most proven first."""
        return sorted(self.memory.notebook.notes, key=Note.strength, reverse=True)

    @property
    def patrols(self) -> deque[dict[str, Any]]:
        """The patrol log: what the model read and said on each look, newest last."""
        return self.memory.patrols

    @property
    def bank(self) -> PhraseBank:
        """The phrase bank."""
        return self.memory.bank

    @property
    def switches(self) -> dict[str, bool]:
        """On/off settings."""
        return self.settings.switches

    @property
    def tunables(self) -> dict[str, float]:
        """Number settings."""
        return self.settings.tunables

    @property
    def profile_override(self) -> str:
        """Automatic, or a forced profile."""
        return self.settings.profile_override

    @profile_override.setter
    def profile_override(self, value: str) -> None:
        self.settings.profile_override = value

    @property
    def style(self) -> str:
        """Personality style."""
        return self.settings.style

    @style.setter
    def style(self, value: str) -> None:
        self.settings.style = value

    @property
    def profile(self) -> str:
        """Home, Night or Away right now."""
        return self.house.profile

    @property
    def llm_available(self) -> bool | None:
        """Whether the last LLM call worked (None before the first)."""
        return self.ask.available

    @property
    def last_seen(self) -> dict[str, Any] | None:
        """The latest camera description."""
        return self.look.last_seen

    @property
    def queue_depth(self) -> int:
        """Jobs waiting for the LLM, counting candidates still being gathered as one."""
        return self.jobs.depth() + (1 if self.batcher.pending else 0)

    @property
    def last_finding(self) -> Finding | None:
        """Most recent finding above log level."""
        return lookup.last_finding(self.memory.records)

    def open_advisories(self) -> list[Finding]:
        """Delivered, unresolved findings worth showing."""
        return lookup.open_advisories(self.memory.records)

    def find(self, finding_id: str | None) -> Finding | None:
        """A finding by id, or the latest one worth talking about."""
        return lookup.find(self.memory.records, finding_id)

    def recent_activity(self, minutes: float, *, readings: bool = False) -> list[dict[str, Any]]:
        """What changed recently, newest first. Numeric readings only if asked."""
        cutoff = time.time() - minutes * 60
        out = []
        for obs in reversed(self.memory.timeline):
            if obs.ts < cutoff:
                break
            if obs.domain == "sensor" and not readings:
                continue
            out.append({"ts": obs.ts, "entity_id": obs.entity_id, "what": obs.short()})
        return out

    # ------------------------------------------------------------------
    # Lookups for chat and the second opinion (read-only)
    # ------------------------------------------------------------------

    async def lookup_history(self, entity: str, hours: float) -> dict[str, Any]:
        """What one sensor or device did over the last hours, from recorded history."""
        found = which_entity(self.house, entity)
        if isinstance(found, dict):
            return found
        return await history_lookup.fetch(self.house, found, hours)

    async def lookup_around(self, when: float, minutes: float) -> dict[str, Any]:
        """What else changed in the house around a moment."""
        return await around_lookup.fetch(self.house, self.memory, when, minutes)

    async def lookup_what_happened(self, hours: float) -> dict[str, Any]:
        """The digest of the last hours: what was raised, opened, moved, ran and dropped offline."""
        return await what_happened_lookup.fetch(self.house, self.memory, hours)

    def lookup_route(self, start: str, end: str | None) -> dict[str, Any]:
        """The ways to walk between two places or doors, worked out from the layout."""
        return find_way(self.house.plan, start, end)

    def lookup_how_often(self, entity: str) -> dict[str, Any]:
        """How often a thing happens and how long it lasts, from what House Watch has learned."""
        found = which_entity(self.house, entity)
        if isinstance(found, dict):
            return found
        return how_often(self.memory.baseline, self.memory.records, found)
