"""One small test per node: plain inputs in, expected output out.

These don't start Home Assistant. Anything a node asks the House for is
answered by FakeHouse below. All names, plates and entities are invented.
"""

from __future__ import annotations

import time
from collections import deque
from datetime import datetime, timedelta

from homeassistant.core import Context, State

from custom_components.house_watch.batch.priority import LOOK, ROUTINE, URGENT, priority
from custom_components.house_watch.batch.split import BATCH_SIZE, split
from custom_components.house_watch.const import PROFILE_AWAY, PROFILE_HOME, PROFILE_NIGHT, SEVERITY_ADVISE
from custom_components.house_watch.deliver.cooldown import Cooldown
from custom_components.house_watch.deliver.route import Route
from custom_components.house_watch.deliver.too_late import quiet_if_late
from custom_components.house_watch.detect import away_activity, rare_for_time, unexplained_opening
from custom_components.house_watch.detect.moment import Moment
from custom_components.house_watch.findings.lookup import find, open_advisories
from custom_components.house_watch.findings.resolve import resolve_if_rested, resolve_key
from custom_components.house_watch.house.guard import guard_line, is_armed, lived_in
from custom_components.house_watch.house.known_plates import parse_known_plates
from custom_components.house_watch.house.settings import Settings
from custom_components.house_watch.household.guidance import add_guidance, remove_guidance, set_guidance
from custom_components.house_watch.household.snooze import is_snoozed, snooze
from custom_components.house_watch.household.undo import undo_last_change
from custom_components.house_watch.ingest import (
    attribute_only,
    event_details,
    ignored_entity,
    plate_guesses,
    plate_owner,
    replay,
    requested_by,
    text_sensor,
    unavailable,
    vehicle_colour,
    watched_domain,
)
from custom_components.house_watch.ingest.change import Change
from custom_components.house_watch.judge.fallback import fallback_findings
from custom_components.house_watch.judge.finding_from_verdict import finding_from_verdict
from custom_components.house_watch.learn.baseline import Baseline
from custom_components.house_watch.learn.state_since import note_since, since_ts
from custom_components.house_watch.learn.timeline import remember
from custom_components.house_watch.models import Candidate, EntityInfo, Evidence, Finding, Observation
from custom_components.house_watch.personality.phrase_bank import PhraseBank
from custom_components.house_watch.review import longer_than_usual, relatives_disagree, wet_or_windy_opening
from custom_components.house_watch.review.always_on import is_its_normal
from custom_components.house_watch.review.held import Held
from custom_components.house_watch.rules.headline import headline
from custom_components.house_watch.rules.rule import AlwaysRule


class FakeHouse:
    """Answers the few questions ingest nodes ask."""

    def __init__(self, *, device_class=None, excluded=False, plates="", people=None, picked=None):
        self._info = EntityInfo(excluded, "Thing", device_class, "area_1", "Area One", "dev_1")
        self._plates = parse_known_plates(plates)
        self._people = people or {}
        self._picked = picked or {}
        self.settings = Settings()
        self.anyone_home = True

    def power_role(self, entity_id):
        return self._picked.get(entity_id)

    def is_plug(self, entity_id):
        return self._picked.get(entity_id) == "plug"

    def info(self, entity_id, state):
        return self._info

    def known_plates(self):
        return self._plates

    def person_for_user(self, user_id):
        return self._people.get(user_id)


def _change(entity_id, new, old=None, attrs=None, user_id=None, ts=None):
    now = datetime.now().astimezone()
    new_state = State(entity_id, new, attrs or {}, context=Context(user_id=user_id))
    old_state = State(entity_id, old) if old is not None else None
    return Change(entity_id, entity_id.split(".")[0], old_state, new_state, now, ts or now.timestamp())


def _obs(entity_id="binary_sensor.door", new="on", old="off", device_class="door", **attrs):
    return Observation(
        ts=time.time(),
        entity_id=entity_id,
        domain=entity_id.split(".")[0],
        name="Thing",
        old=old,
        new=new,
        device_class=device_class,
        attrs=attrs,
    )


def _finding(key="k", entity_ids=None, **kw):
    base = dict(id=key, ts=time.time(), source="triage", severity="alert", headline="h", reason="r", profile="home")
    base.update(kw)
    return Finding(dedupe_key=key, entity_ids=entity_ids or [], **base)


# ---- how guarded the house is ---------------------------------------------------


def test_the_house_is_lived_in_when_someone_is_home_and_no_alarm_is_armed() -> None:
    assert guard_line(True, None) == "someone is home, no alarm is armed"  # no alarm panel picked
    assert guard_line(True, "disarmed") == "someone is home, no alarm is armed"
    assert guard_line(False, "disarmed") == "nobody is home, no alarm is armed"
    assert guard_line(True, "armed_night") == "someone is home, the alarm is armed (armed night)"
    assert guard_line(False, "armed_away") == "nobody is home, the alarm is armed (armed away)"
    assert [is_armed(s) for s in (None, "disarmed", "unavailable", "arming", "armed_home", "armed_vacation")] == [
        False,
        False,
        False,
        False,
        True,
        True,
    ]
    assert lived_in(True, None) and lived_in(True, "disarmed")
    assert not lived_in(False, None) and not lived_in(True, "armed_home")


# ---- ingest gates -----------------------------------------------------------


def test_gates_say_why_they_drop() -> None:
    house = FakeHouse()
    assert watched_domain.check(_change("automation.x", "on", "off"), house)
    assert watched_domain.check(_change("button.x", "2026-01-01", "x"), house) is None  # evidence only
    assert unavailable.check(_change("lock.x", "unavailable", "locked"), house)
    assert unavailable.check(_change("event.x", "unavailable", "x"), house) is None
    assert attribute_only.check(_change("light.x", "on", "on"), house)
    assert text_sensor.check(_change("sensor.x", "hello", "hi"), FakeHouse(device_class=None))
    # A meter picked in Configure is always watched, even when it is a helper or carries the ignore label.
    picked = FakeHouse(device_class=None, excluded=True, picked={"sensor.x": "supply"})
    assert text_sensor.check(_change("sensor.x", "12", "10"), picked) is None
    assert ignored_entity.check(_change("sensor.x", "12", "10"), picked) is None
    assert ignored_entity.check(_change("sensor.y", "12", "10"), picked)
    plug = FakeHouse(device_class=None, excluded=True, picked={"sensor.x": "plug"})
    assert text_sensor.check(_change("sensor.x", "12", "10"), plug) is None
    assert ignored_entity.check(_change("sensor.x", "12", "10"), plug) is None
    assert text_sensor.check(_change("sensor.x", "21", "20"), FakeHouse(device_class="temperature")) is None


def test_replay_gate_tells_restored_from_old_events() -> None:
    assert replay.check(_change("lock.x", "locked", None)) == replay.RESTORED
    assert replay.check(_change("lock.x", "locked", "unavailable")) == replay.RESTORED
    assert replay.check(_change("lock.x", "locked", "unlocked")) is None
    old = (datetime.now().astimezone() - timedelta(minutes=10)).isoformat()
    assert replay.check(_change("event.x", old, "2020-01-01T00:00:00+00:00")) == replay.OLD_EVENT
    fresh = datetime.now().astimezone().isoformat()
    assert replay.check(_change("event.x", fresh, "2020-01-01T00:00:00+00:00")) is None


# ---- ingest enrichers ---------------------------------------------------------


def test_a_misread_is_named_when_the_cameras_own_runners_up_include_a_known_plate() -> None:
    house = FakeHouse(plates="ABC123 = Sam's ute\nXYZ789")
    guesses = [{"name": "A8C123", "confidence": 0.9}, {"name": "abc 123", "confidence": 0.8}, {"name": "XYZ789"}]
    attrs = {"event_type": "detected", "license_plate": "A8C123", "attributes": {"topKCandidate": guesses}}
    change = _change("event.drive", "now", "before", attrs)
    obs = _obs("event.drive", new="detected", old=None, device_class=None)
    for node in (event_details, plate_guesses, plate_owner):
        node.enrich(change, obs, house)
    assert obs.attrs == {
        "event_type": "detected",
        "license_plate": "A8C123",
        "likely_plate": "ABC123",  # the first known plate among the runners-up
        "vehicle_of": "Sam's ute",
    }
    assert plate_guesses.runners_up(attrs) == ["A8C123", "ABC123", "XYZ789"]

    def likely(plate: str, nested: object) -> str | None:
        change = _change("event.drive", "now", "before", {"license_plate": plate, "attributes": nested})
        obs = _obs("event.drive", new="detected", old=None, device_class=None, license_plate=plate)
        plate_guesses.enrich(change, obs, house)
        return obs.attrs.get("likely_plate")

    assert likely("ABC123", {"topKCandidate": guesses}) is None  # read right: nothing to add
    assert likely("QRS555", {"topKCandidate": [{"name": "QRS555"}, {"name": "QR5555"}]}) is None  # a stranger
    assert likely("A8C123", {}) is None  # a camera that sends no runners-up
    assert likely("A8C123", {"topKCandidate": "ABC123"}) is None  # not the shape expected
    assert likely("A8C123", None) is None


def test_enrichers_add_event_details_colour_owner_and_person() -> None:
    house = FakeHouse(plates="ABC123, ABC1Z3 = Sam's ute", people={"u1": "Alex"})
    attrs = {"event_type": "vehicle", "license_plate": "abc 1z3", "attributes": {"color": {"val": "red"}}, "x": 1}
    change = _change("event.drive", "now", "before", attrs)
    obs = _obs("event.drive", new="vehicle", old=None, device_class=None)
    for node in (event_details, vehicle_colour, plate_owner):
        node.enrich(change, obs, house)
    assert obs.attrs == {
        "event_type": "vehicle",
        "license_plate": "abc 1z3",
        "colour": "red",
        "vehicle_of": "Sam's ute",
    }

    # A known plate with no name is still marked as known.
    obs = _obs("event.drive", new="vehicle", old=None, device_class=None, license_plate="XYZ789")
    plate_owner.enrich(change, obs, FakeHouse(plates="XYZ789"))
    assert obs.attrs == {"license_plate": "XYZ789", "known_vehicle": "yes"}

    press = _change("button.gate", "2026-01-01", "x", user_id="u1")
    obs = _obs("button.gate", new="2026-01-01", device_class=None)
    requested_by.enrich(press, obs, house)
    assert obs.attrs["by"] == "Alex"


# ---- learn ----------------------------------------------------------------------


def test_timeline_keeps_two_hours() -> None:
    timeline: deque[Observation] = deque()
    old = _obs()
    old.ts -= 3 * 3600
    remember(timeline, old)
    remember(timeline, _obs())
    assert len(timeline) == 1


def test_state_since_ignores_outages() -> None:
    since: dict = {}
    note_since(since, "lock.x", "unlocked", 100)
    note_since(since, "lock.x", "unavailable", 200)
    note_since(since, "lock.x", "unlocked", 300)
    assert since["lock.x"] == ["unlocked", 100]
    st = State("lock.x", "unlocked")
    assert since_ts(since, st) == 100


# ---- detect -------------------------------------------------------------------


def test_detectors_each_give_one_reason() -> None:
    assert rare_for_time.detect(Moment(_obs(), PROFILE_HOME, rarity=0.01, rarity_threshold=0.05))
    assert rare_for_time.detect(Moment(_obs(), PROFILE_HOME, rarity=None, rarity_threshold=0.05)) is None

    door = _obs()
    assert (
        unexplained_opening.detect(Moment(door, PROFILE_NIGHT)) == "opened with no request and no one detected nearby"
    )
    assert unexplained_opening.detect(Moment(door, PROFILE_HOME)) is None
    asked = Evidence(requests=[_obs("lock.x", new="unlocked", old="locked", device_class=None)])
    assert unexplained_opening.detect(Moment(door, PROFILE_AWAY, evidence=asked)) is None

    motion = _obs("binary_sensor.hall_motion", device_class="motion")
    assert away_activity.detect(Moment(motion, PROFILE_AWAY))
    assert away_activity.detect(Moment(motion, PROFILE_HOME)) is None


# ---- batch --------------------------------------------------------------------


def test_split_and_priority() -> None:
    cands = [Candidate(_obs(), ["rare"]) for _ in range(BATCH_SIZE + 1)]
    chunks = split(cands)
    assert [len(c) for c in chunks] == [BATCH_SIZE, 1]
    assert priority(chunks[1], [("camera.drive", "vehicle")]) == LOOK
    assert priority([Candidate(_obs(license_plate="X1"), ["rare"])], []) == URGENT
    assert priority([Candidate(_obs(), ["opened while everyone is away"])], []) == URGENT
    assert priority(chunks[1], []) == ROUTINE


# ---- judge --------------------------------------------------------------------


def test_fallback_only_raises_serious_things() -> None:
    cands = [Candidate(_obs(), ["rare for this time"]), Candidate(_obs(), ["opened while everyone is away"])]
    out = fallback_findings(cands, "LLM off", PROFILE_AWAY)
    assert len(out) == 1 and out[0].severity == SEVERITY_ADVISE


def test_ignores_are_kept_only_in_shadow_mode() -> None:
    verdict = {"verdict": "ignore", "headline": "", "reason": "", "entity_ids": [], "dedupe_key": "k"}
    kw = dict(evidence={}, default_ids=["lock.x"], profile=PROFILE_HOME, latency=1.0)
    assert finding_from_verdict(verdict, "triage", shadow=False, **kw) is None
    kept = finding_from_verdict(verdict, "triage", shadow=True, **kw)
    assert kept and kept.entity_ids == ["lock.x"]


# ---- review -------------------------------------------------------------------


def _held(entity_id, state, elapsed, device_class=None):
    info = EntityInfo(False, "Thing", device_class, None, None, None)
    return Held(State(entity_id, state), info, elapsed)


def test_review_checks() -> None:
    door = _held("binary_sensor.door", "on", 60, "door")
    assert wet_or_windy_opening.check(door, "raining 2 mm/h")
    assert wet_or_windy_opening.check(door, None) is None

    baseline = Baseline()
    fridge = _held("switch.fridge", "on", 30 * 86400)
    assert is_its_normal(fridge, baseline)

    heater = _held("switch.heater", "on", 3 * 3600)
    assert longer_than_usual.check(heater, baseline, floor_minutes=120)
    assert longer_than_usual.check(heater, baseline, floor_minutes=240) is None


def test_a_cover_and_the_cover_it_hangs_off_are_checked_against_each_other() -> None:
    def cover(entity_id, state, elapsed, device, parent=None, excluded=False):
        info = EntityInfo(excluded, entity_id.split(".")[1], "garage", None, None, device, parent)
        return Held(State(entity_id, state), info, elapsed)

    real, timer = cover("cover.shed", "open", 3 * 3600, "shed"), cover("cover.shed_timer", "closed", 900, "t", "shed")
    ((line, ids),) = relatives_disagree.check([real, timer], minutes=5)
    assert ids == ["cover.shed_timer", "cover.shed"]
    assert "shed_timer says closed, but shed (cover.shed), the device it is linked to, says open" in line
    assert "disagreed for 15 min" in line
    assert relatives_disagree.check([real, timer], minutes=20) == []  # not for long enough yet
    agree = cover("cover.shed_timer", "open", 900, "t", "shed")
    moving = cover("cover.shed_timer", "closing", 900, "t", "shed")
    ignored = cover("cover.shed_timer", "closed", 900, "t", "shed", excluded=True)
    other_door = cover("cover.shed_side", "closed", 900, "shed")  # the same device: a different door
    for other in (agree, moving, ignored, other_door):
        assert relatives_disagree.check([real, other], minutes=5) == []


# ---- deliver ------------------------------------------------------------------


def test_cooldown_and_late_routes() -> None:
    cd = Cooldown()
    cd.note("k", 1000)
    assert cd.recently_raised("k", 1060, minutes=5)
    cd.clear("k")
    assert not cd.recently_raised("k", 1060, minutes=5)

    loud = Route(panels=True, phones=True, advisory=True, reason="alert")
    assert quiet_if_late(loud, late=True).panels is False
    assert quiet_if_late(loud, late=False) is loud


# ---- rules --------------------------------------------------------------------


def test_rule_headline_is_plain_first_and_varied_after() -> None:
    rule = AlwaysRule(rule_id="r", title="Gate", entities=["cover.gate"], states=["open"], severity="alert")
    bank = PhraseBank()
    bank.set_lines("r", "first", ["{name} is still open, just so you know."], {"name"})
    first = headline(rule, name="Gate", state="open", minutes=5, reminder=False, count=1, style="mild", bank=bank)
    again = headline(rule, name="Gate", state="open", minutes=5, reminder=True, count=2, style="mild", bank=bank)
    assert first[0] == first[1] == "Gate is open for 5 minutes."
    assert again[0] == "Gate is still open, just so you know."


# ---- household and findings -------------------------------------------------


def test_snooze_guidance_and_undo() -> None:
    suppressed: dict[str, float] = {}
    snooze(suppressed, "k", 0)
    assert is_snoozed(suppressed, "k")

    guidance: list = []
    changes: list = []
    item = add_guidance(guidance, changes, "The 8 AM gate is the school run", None)
    assert remove_guidance(guidance, changes, item["id"], None) and not guidance
    assert undo_last_change(changes, guidance, suppressed) == "forget: The 8 AM gate is the school run"
    assert guidance[0]["id"] == item["id"]
    set_guidance(guidance, ["The 8 AM gate is the school run", "  New   line "])
    assert [g["text"] for g in guidance] == ["The 8 AM gate is the school run", "New line"]
    assert guidance[0]["id"] == item["id"]


def test_findings_resolve_and_lookup() -> None:
    cancelled: list[str] = []
    recs = [_finding("a", ["cover.gate"], delivery={"advisory": True}), _finding("b", ["lock.x"])]
    states = {"cover.gate": "closed", "lock.x": "unlocked"}
    assert resolve_if_rested(recs, "cover.gate", "closed", states.get, cancelled.append)
    assert recs[0].resolved and cancelled == ["a"]
    assert not open_advisories(recs)
    resolve_key(recs, "b", cancelled.append)
    assert recs[1].resolved
    assert find(recs, None).id == "b"


def test_time_limit_waits_for_a_cold_model() -> None:
    from custom_components.house_watch.judge.time_limit import time_limit

    assert time_limit(45, warm=True, warm_up=180) == 45
    assert time_limit(12, warm=False, warm_up=180) == 180
    assert time_limit(300, warm=False, warm_up=180) == 300  # never shorter than the call's own limit
