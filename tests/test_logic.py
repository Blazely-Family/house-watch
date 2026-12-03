"""Pure logic tests: no Home Assistant instance needed."""

from datetime import datetime, timedelta

from custom_components.house_watch.deliver.route import route
from custom_components.house_watch.detect.evidence import gather
from custom_components.house_watch.house.profile import effective_profile
from custom_components.house_watch.judge.validate import validate
from custom_components.house_watch.kinds import is_opening, is_request
from custom_components.house_watch.learn.baseline import Baseline
from custom_components.house_watch.models import Observation
from custom_components.house_watch.rules.rule import AlwaysRule


def obs(entity_id, new, ts=1000.0, **kw):
    domain = entity_id.split(".")[0]
    return Observation(
        ts=ts, entity_id=entity_id, domain=domain, name=entity_id, old=kw.pop("old", "off"), new=new, **kw
    )


def test_opening_and_request_shapes():
    assert is_opening(obs("binary_sensor.side_door", "on", device_class="door"))
    assert not is_opening(obs("binary_sensor.hall_motion", "on", device_class="motion"))
    granted = obs("event.side_door_access", "access", attrs={"result": "ACCESS", "authentication": "NFC"})
    closing = obs("event.side_door_access", "access", attrs={"result": "ACCESS", "authentication": "REMOTE_CLOSE"})
    assert is_request(granted)
    assert not is_request(closing)
    assert is_request(obs("lock.side_door", "unlocked", old="locked"))


def test_evidence_explains_by_device_or_area():
    door = obs("binary_sensor.side_door", "on", ts=1000, device_class="door", area_id="yard", device_id="d1")
    unlock = obs("lock.side_door", "unlocked", ts=990, old="locked", device_id="d1")
    elsewhere = obs("lock.other", "unlocked", ts=995, old="locked", area_id="attic")
    ev = gather(door, [unlock, elsewhere, door], window_s=60)
    assert ev.explained
    assert [o.entity_id for o in ev.requests] == ["lock.side_door"]
    too_old = obs("lock.side_door", "unlocked", ts=100, old="locked", device_id="d1")
    assert not gather(door, [too_old], window_s=60).explained


def test_a_device_and_the_one_it_hangs_off_count_as_one_thing():
    # A gate's travel timer is its own device under the gate: a badge at the gate explains the timer opening.
    timer = obs("cover.gate_timer", "opening", ts=1000, old="closed", device_id="timer", parent_device_id="gate")
    badge = obs("event.gate_access", "access", ts=995, device_id="gate", attrs={"result": "ACCESS"})
    stranger = obs("event.shed_access", "access", ts=995, device_id="shed", attrs={"result": "ACCESS"})
    ev = gather(timer, [badge, stranger, timer], window_s=60)
    assert [o.entity_id for o in ev.requests] == ["event.gate_access"]
    # And the other way round: the gate's own sensor is explained by a press on the timer's device.
    gate = obs("binary_sensor.gate", "on", ts=1000, device_class="gate", device_id="gate")
    press = obs("cover.gate_timer", "opening", ts=998, old="closed", device_id="timer", parent_device_id="gate")
    assert gather(gate, [press, gate], window_s=60).explained
    assert not gather(obs("binary_sensor.loose", "on", device_class="door"), [badge], window_s=60).related


def test_baseline_rarity_needs_history_then_judges():
    b = Baseline()
    start = datetime(2026, 1, 5, 2, 0)  # a Monday, 2 AM
    assert b.rarity("binary_sensor.x", "on", start, True) is None
    for d in range(10):
        b.note_slot(start + timedelta(days=d * 7), True)
    p_never = b.rarity("binary_sensor.x", "on", start, True)
    assert p_never is not None and p_never < 0.1
    for d in range(10):
        b.add_transition("binary_sensor.y", "on", start + timedelta(days=d * 7), True)
    assert b.rarity("binary_sensor.y", "on", start, True) > 0.8


def test_baseline_roundtrip_and_durations():
    b = Baseline()
    for s in (60, 70, 80, 90, 600):
        b.add_duration("cover.a", "open", s)
    assert b.typical_duration("cover.a", "open") == 600
    again = Baseline.from_dict(b.to_dict())
    assert again.typical_duration("cover.a", "open") == 600


def test_profile_precedence():
    assert effective_profile("auto", "armed_away", ["home"], False) == "away"
    assert effective_profile("auto", None, ["not_home", "not_home"], False) == "away"
    assert effective_profile("auto", None, ["unknown"], True) == "night"
    assert effective_profile("home", "armed_away", [], True) == "home"


def test_route_rules():
    shadow = route("alert", "home", speak_enabled=True, from_llm=True, budget_left=3, shadow=True)
    assert not (shadow.panels or shadow.phones or shadow.advisory)
    away = route("alert", "away", speak_enabled=True, from_llm=False, budget_left=3, shadow=False)
    assert away.phones and not away.panels
    broke = route("alert", "home", speak_enabled=True, from_llm=True, budget_left=0, shadow=False)
    assert broke.advisory and not broke.panels


def test_validate_rejects_invented_entities():
    v = validate(
        {
            "verdict": "advise",
            "headline": "Side door open",
            "reason": "x",
            "entity_ids": ["binary_sensor.side_door", "lock.made_up"],
            "dedupe_key": "k",
        },
        {"binary_sensor.side_door"},
    )
    assert v["entity_ids"] == ["binary_sensor.side_door"]
    assert validate({"verdict": "panic"}, set()) is None


def test_always_rule():
    r = AlwaysRule.from_subentry(
        "r1",
        "Left open",
        {"entities": ["cover.a"], "states": "open", "for_minutes": 10, "only_when_dark": True, "repeat_minutes": 30},
    )
    assert not r.matches(state="open", state_since=0, now=300, dark=True, profile="home")
    assert r.matches(state="open", state_since=0, now=601, dark=True, profile="home")
    assert not r.matches(state="open", state_since=0, now=601, dark=False, profile="home")
    assert r.due(None, 0) and not r.due(0, 600) and r.due(0, 1800)
    assert r.headline("Garage", "open", 12) == "Garage is open for 12 minutes."


def test_dedupe_keys_drop_times_and_numbers():
    from custom_components.house_watch.judge.validate import normalise_key

    assert normalise_key("2026-12-02T14:17:kitchen_power_spike") == "kitchen_power_spike"
    assert normalise_key("Front gate open 14:05 for 12 min") == "front_gate_open_for_min"
    assert normalise_key("opening:binary_sensor.door_2") == "opening_binary_sensor.door_2"


def test_dedupe_keys_drop_glued_times():
    from custom_components.house_watch.judge.validate import normalise_key

    assert normalise_key("1431_vehicle_intrusion") == "vehicle_intrusion"
