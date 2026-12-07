"""One small test per node added for joining the dots: power, just-before, pairs, second opinion, lookup.

Plain inputs in, expected output out; nothing here starts Home Assistant.
All names and entities are invented.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime
from types import SimpleNamespace

from custom_components.house_watch.detect.join_dots import joined_dots, seen_before_line
from custom_components.house_watch.detect.just_before import changed_just_before, lines
from custom_components.house_watch.detect.numeric_spike import NumericSpike
from custom_components.house_watch.findings.resolve import resolve_about
from custom_components.house_watch.house.settings import Settings
from custom_components.house_watch.judge.context import earlier_lines
from custom_components.house_watch.judge.fallback import is_serious
from custom_components.house_watch.judge.judge_events import describe
from custom_components.house_watch.judge.prompt import build_instructions
from custom_components.house_watch.judge.second_opinion import Opinion, parse_verdict_line
from custom_components.house_watch.learn.baseline import Baseline
from custom_components.house_watch.learn.bootstrap_power import replay_readings
from custom_components.house_watch.learn.pairs import Pairs, learn_pair, usual_partners
from custom_components.house_watch.lookup.how_often import how_often
from custom_components.house_watch.lookup.summarise import (
    around_rows,
    as_readings,
    summarise_readings,
    summarise_states,
)
from custom_components.house_watch.models import Candidate, Evidence, Finding, Observation
from custom_components.house_watch.power import seen_before
from custom_components.house_watch.power.load_state import RUNNING_LONG, STARTED, STOPPED, note_load, running_now
from custom_components.house_watch.power.meter_reading import MeterReadings
from custom_components.house_watch.power.observe import load_observation, plug_observation, supply_observation
from custom_components.house_watch.power.plug_state import NEAR_RATING, note_plug
from custom_components.house_watch.power.roles import is_plug, role_of
from custom_components.house_watch.power.supply_state import ENDED, UNEXPLAINED, note_supply
from custom_components.house_watch.power.units import reading
from custom_components.house_watch.power.voltage_state import NORMAL, OUT_OF_RANGE, note_voltage

T0 = 1_800_000_000.0
NOON = datetime(2026, 1, 5, 12, 0).astimezone()


def _obs(entity_id, new, old=None, ts=T0, name=None, **attrs):
    domain = entity_id.split(".")[0]
    return Observation(ts=ts, entity_id=entity_id, domain=domain, name=name or entity_id, old=old, new=new, attrs=attrs)


def _local(ts: float) -> str:
    return f"t+{ts - T0:.0f}"


# ---- power -------------------------------------------------------------------


def test_roles_and_units() -> None:
    options = {"load_sensors": ["sensor.kettle"], "supply_sensors": ["sensor.mains"], "voltage_sensors": None}
    assert role_of(options, "sensor.kettle") == "load"
    assert role_of(options, "sensor.mains") == "supply"
    assert role_of(options, "sensor.other") is None
    # A plug's meter isn't a role: the same meter can be an appliance too.
    both = options | {"plug_sensors": ["sensor.kettle", "sensor.lamp"]}
    assert is_plug(both, "sensor.kettle") and role_of(both, "sensor.kettle") == "load"
    assert is_plug(both, "sensor.lamp") and role_of(both, "sensor.lamp") is None
    assert not is_plug(options, "sensor.kettle")
    assert reading("2.4", "kW") == 2400
    assert reading("230100", "mV") == 230.1
    assert reading("12", None) == 12
    assert reading("unknown", "W") is None


def test_a_load_starts_stops_and_runs_long() -> None:
    loads: dict = {}
    assert note_load(loads, "sensor.kettle", "Kettle", 3, T0, 100) is None
    started = note_load(loads, "sensor.kettle", "Kettle", 2200, T0 + 10, 100)
    assert started.kind == STARTED and started.watts == 2200
    assert running_now(loads) == ["Kettle (2,200 W)"]
    assert note_load(loads, "sensor.kettle", "Kettle", 80, T0 + 20, 100) is None  # above half the threshold: still on
    long = note_load(loads, "sensor.kettle", "Kettle", 2100, T0 + 1300, 100, usual_seconds=200)
    assert long.kind == RUNNING_LONG and long.seconds == 1290
    assert note_load(loads, "sensor.kettle", "Kettle", 2100, T0 + 1400, 100, usual_seconds=200) is None  # said once
    stopped = note_load(loads, "sensor.kettle", "Kettle", 2, T0 + 1500, 100)
    assert stopped.kind == STOPPED and stopped.watts == 2200 and stopped.seconds == 1490
    obs = load_observation(_obs("sensor.kettle", "2", name="Kettle"), stopped)
    assert obs.domain == "load" and obs.short().startswith("Kettle: started -> stopped")


def test_a_plug_near_its_rating_is_raised_at_once_and_ends_well_below() -> None:
    plugs: dict = {}
    assert note_plug(plugs, "sensor.heater", 1500, T0, 2400, 10) is None
    assert note_plug(plugs, "sensor.heater", 2159, T0 + 10, 2400, 10) is None  # the line is 2,160 W
    near = note_plug(plugs, "sensor.heater", 2160, T0 + 20, 2400, 10)
    assert near.kind == NEAR_RATING and near.reason == (
        "drawing 2,160 W, within 10% of the 2,400 W a plug like this is rated for"
    )
    assert note_plug(plugs, "sensor.heater", 2300, T0 + 30, 2400, 10) is None  # one event per episode
    assert note_plug(plugs, "sensor.heater", 2000, T0 + 40, 2400, 10) is None  # hovering under the line: still on
    back = note_plug(plugs, "sensor.heater", 1900, T0 + 100, 2400, 10)
    assert back.kind == NORMAL and back.watts == 2300 and back.seconds == 80
    over = note_plug(plugs, "sensor.heater", 2520, T0 + 200, 2400, 10)
    assert "over the 2,400 W" in over.reason
    obs = plug_observation(_obs("sensor.heater", "2520", name="Heater plug"), over, 2400)
    assert obs.domain == "meter"
    assert obs.short() == "Heater plug: normal -> near its rating (watts=2520, rated_watts=2400)"
    # A 15 A outlet is a different rating, so a different line.
    assert note_plug({}, "sensor.welder", 3200, T0, 3600, 10) is None
    assert note_plug({}, "sensor.welder", 3240, T0, 3600, 10).kind == NEAR_RATING


def test_power_has_to_stay_unusual_before_it_counts() -> None:
    memory = SimpleNamespace(baseline=Baseline())
    for i in range(40):  # an hourly normal of about 36 W
        memory.baseline.add_value("sensor.plug", 35 + i % 3, NOON)
    spike = NumericSpike(memory)

    def read(watts: float, after: float, hold: float = 180) -> str | None:
        return spike(_obs("sensor.plug", str(watts), ts=T0 + after), NOON, hold)

    assert read(70, 0) is None  # one stray sample
    assert spike.on_hold("sensor.plug")  # and not one to learn from
    assert read(36, 10) is None  # back to normal: the clock starts again
    assert not spike.on_hold("sensor.plug")
    assert read(72, 600) is None
    assert read(75, 700) is None  # 100 s so far
    reason = read(74, 790)
    assert reason.startswith("value 74 is +") and reason.endswith(
        "standard deviations from normal for this hour (usually about 36), and has stayed that far out for 3 min"
    )
    assert not spike.on_hold("sensor.plug")  # it has lasted: from here on it is learned like any reading
    assert read(76, 800) is None  # said once an hour
    # A swing to the other side of normal is a new excursion, timed from its own start.
    assert read(2, 4500) is None
    assert "has stayed that far out for 4 min" in read(1, 4720)
    # The usual value is given to three figures, in plain digits.
    for i in range(40):
        memory.baseline.add_value("sensor.mains", 1680 + i % 16, NOON)
    mains = NumericSpike(memory)
    assert mains(_obs("sensor.mains", "9000", ts=T0), NOON, 60) is None
    assert "(usually about 1690)" in mains(_obs("sensor.mains", "9100", ts=T0 + 60), NOON, 60)
    # With no hold time (every other kind of sensor) the first reading counts.
    assert NumericSpike(memory)(_obs("sensor.plug", "70"), NOON) == (
        "value 70 is " + f"{(70 - 36) / memory.baseline.numeric['sensor.plug']['12'].std:+.1f}"
        " standard deviations from normal for this hour"
    )


def test_voltage_must_stay_out_for_a_minute() -> None:
    volts: dict = {}
    assert note_voltage(volts, "sensor.v", 258, T0, 216, 253) is None
    assert note_voltage(volts, "sensor.v", 240, T0 + 20, 216, 253) is None  # a stray reading, never reported
    assert note_voltage(volts, "sensor.v", 256, T0 + 30, 216, 253) is None
    out = note_voltage(volts, "sensor.v", 259, T0 + 95, 216, 253)
    assert out.kind == OUT_OF_RANGE and out.volts == 259 and "above 253 V" in out.reason
    assert note_voltage(volts, "sensor.v", 260, T0 + 120, 216, 253) is None  # one event per excursion
    back = note_voltage(volts, "sensor.v", 240, T0 + 200, 216, 253)
    assert back.kind == NORMAL and back.seconds == 170


def test_a_known_load_explains_a_jump_at_the_supply() -> None:
    loads: dict = {}
    supplies: dict = {}
    kw = dict(threshold=1500, hold_seconds=300)
    for i in range(5):
        assert note_supply(supplies, "sensor.mains", 80, T0 + i * 60, loads, **kw) is None
    # The supply steps up first; the appliance's own meter says so a few seconds later.
    assert note_supply(supplies, "sensor.mains", 3480, T0 + 300, loads, **kw) is None
    note_load(loads, "sensor.hot_water", "Hot water", 3400, T0 + 312, 100)
    for i in range(1, 9):
        assert note_supply(supplies, "sensor.mains", 3480, T0 + 300 + i * 60, loads, **kw) is None
    assert "sensor.hot_water" in supplies["sensor.mains"].on_here


def test_extra_load_nothing_explains_is_reported_once_then_learned() -> None:
    loads: dict = {}
    supplies: dict = {}
    baseline = Baseline()
    kw = dict(threshold=1500, hold_seconds=300)
    for i in range(5):
        note_supply(supplies, "sensor.mains", 100, T0 + i * 60, loads, **kw)
    events = [note_supply(supplies, "sensor.mains", 2600, T0 + 300 + i * 60, loads, **kw) for i in range(8)]
    flagged = [e for e in events if e]
    assert len(flagged) == 1 and flagged[0].kind == UNEXPLAINED and "no known load explains it" in flagged[0].reason
    assert supply_observation(_obs("sensor.mains", "2600"), flagged[0]).new == "unexplained load"
    ended = note_supply(supplies, "sensor.mains", 110, T0 + 800, loads, **kw)
    assert ended.kind == ENDED and ended.reported and round(ended.watts) == 2500
    assert supply_observation(_obs("sensor.mains", "110"), ended).new == "normal"
    # Learned by size, so next time "seen before" and "how long it usually lasts" are known.
    for _ in range(5):
        baseline.add_transition("sensor.mains", seen_before.bucket(ended.watts), NOON, True)
        baseline.add_duration("sensor.mains", seen_before.bucket(ended.watts), ended.seconds)
    assert seen_before.bucket(2440) == "extra 2500 W"
    assert seen_before.times_seen(baseline, "sensor.mains", 2900) == 5  # a bucket either side counts
    assert seen_before.usual_seconds(baseline, "sensor.mains", 2500) == 500
    assert seen_before.usual_seconds(baseline, "sensor.mains", 6000) is None


def _meters(picked):
    house = SimpleNamespace(settings=Settings(), anyone_home=True)
    memory = SimpleNamespace(baseline=Baseline(), loads={}, supplies={}, volts={})
    return MeterReadings(house, memory), memory


def test_meter_readings_become_facts_and_only_some_are_judged() -> None:
    meters, memory = _meters({})
    kettle = _obs("sensor.kettle", "0.004", name="Kettle")
    assert meters(kettle, "kW", "load", NOON) is None
    fact = meters(_obs("sensor.kettle", "2.2", ts=T0 + 5, name="Kettle"), "kW", "load", NOON)
    assert fact.obs.short() == "Kettle: stopped -> started (watts=2200)"
    assert fact.reason is None  # a load starting is a fact for the timeline, never judged on its own
    assert memory.baseline.times_seen("sensor.kettle", "started") == 1
    assert meters(_obs("sensor.kettle", "junk", name="Kettle"), "kW", "load", NOON) is None
    # Voltage out of range carries a reason, so it is judged; coming back closes it.
    assert meters(_obs("sensor.v", "200", name="Mains voltage"), "V", "voltage", NOON) is None
    low = meters(_obs("sensor.v", "199", ts=T0 + 70, name="Mains voltage"), "V", "voltage", NOON)
    assert "below 216 V" in low.reason and low.facts == ["Mains voltage has been out of range 0 times before"]
    back = meters(_obs("sensor.v", "236", ts=T0 + 90, name="Mains voltage"), "V", "voltage", NOON)
    assert back.closes and back.reason is None and back.obs.new == "normal"


def test_history_is_replayed_through_the_same_nodes() -> None:
    baseline = Baseline()
    readings = []
    for run in range(6):  # six seven-minute runs, six hours apart
        start = T0 + run * 6 * 3600
        readings += [(start, "sensor.hot_water", 3400.0), (start + 420, "sensor.hot_water", 0.0)]
        # The supply reports once a minute, and sees the step a few seconds before the load's own meter.
        readings += [(start - 5 + n * 60, "sensor.mains", 3500.0) for n in range(7)]
        readings += [(start + 425, "sensor.mains", 90.0)]
    readings.append((T0 - 600, "sensor.mains", 90.0))
    replay_readings(
        sorted(readings),
        {"sensor.hot_water"},
        {"sensor.hot_water", "sensor.mains"},
        baseline,
        {},
        {},
        running_watts=100,
        unexplained_watts=1500,
        hold_seconds=300,
    )
    assert baseline.times_seen("sensor.hot_water", "started") == 6
    assert baseline.typical_duration("sensor.hot_water", "started") == 420
    assert not any(s.startswith("extra") for s in baseline.counts.get("sensor.mains", {}))  # all explained


# ---- joining the dots ---------------------------------------------------------


def test_what_changed_just_before_looks_at_the_whole_house() -> None:
    gate = _obs("cover.gate", "open", "closed", ts=T0)
    timeline = deque(
        [
            _obs("light.shed", "on", "off", ts=T0 - 500),  # too long ago
            _obs("sensor.temp", "21", "20", ts=T0 - 5),  # raw readings are left out
            _obs("binary_sensor.hall_motion", "on", "off", ts=T0 - 20, name="Hall motion"),
            _obs("event.doorbell", "press", ts=T0 - 30, name="Doorbell", event_type="press"),
            Observation(T0 - 40, "sensor.hw", "load", "Hot water", "stopped", "started"),
            gate,
        ]
    )
    before = changed_just_before(gate, timeline, 60)
    assert [o.name for o in before] == ["Hot water", "Doorbell", "Hall motion"]  # loads, then requests, then the rest
    assert lines(gate, before)[0] == "Hot water: stopped -> started, 40 s earlier"


def test_pairs_are_learned_and_missing_partners_are_noticed() -> None:
    pairs = Pairs()
    bell = _obs("event.doorbell", "press", name="Doorbell")
    gate = _obs("cover.gate", "open", "closed", name="Gate")
    assert usual_partners(pairs, gate, [bell]) == []  # nothing learned yet
    for _ in range(9):
        learn_pair(pairs, gate, [bell])
    learn_pair(pairs, _obs("cover.gate", "closed", "open"), [bell])  # resting states aren't paired
    assert pairs.seen == {"cover.gate|open": 9}
    assert usual_partners(pairs, gate, [bell]) == ["usually follows Doorbell press (9 of 9 times), as it did now"]
    assert usual_partners(pairs, gate, []) == ["normally follows Doorbell press (9 of 9 times), but not this time"]
    assert Pairs.from_dict(pairs.to_dict()).follows == pairs.follows


def test_dots_are_joined_in_words_and_reach_the_brief() -> None:
    assert seen_before_line(0) == "this has not been seen before"
    assert seen_before_line(140, 430) == "this has happened 140 times before, and usually lasts up to 7 min"
    meter = _obs("sensor.mains", "3500", "80", name="Mains power")
    hot_water = Observation(T0 - 27, "sensor.hw", "load", "Hot water", "stopped", "started")
    nearby = _obs("binary_sensor.hall_motion", "on", "off", ts=T0 - 5)
    dots = joined_dots(meter, [hot_water, nearby], Pairs(), already_listed=[nearby], seen="seen it")
    assert dots == ["changed elsewhere just before: Hot water: stopped -> started, 27 s earlier", "seen it"]
    brief = describe(Candidate(meter, ["value is far from normal"], Evidence(facts=dots)))
    assert "no related requests or presence found | changed elsewhere just before: Hot water" in brief
    load_line = describe(Candidate(hot_water, ["has been running for 40 min"], Evidence()))
    assert load_line.endswith("Flagged because: has been running for 40 min.")
    assert is_serious(Candidate(meter, ["supply voltage 199 V has been below 216 V for 1 min"]))
    assert not is_serious(Candidate(meter, ["has been running for 40 min"]))


def _finding(fid, severity, entity_ids, ts, headline="Mains jumped", feedback=None):
    return Finding(fid, ts, "triage", severity, headline, "r", "k", "home", entity_ids=entity_ids, feedback=feedback)


def test_earlier_findings_are_fed_back_to_the_judge() -> None:
    import time

    now = time.time()
    records = deque(
        [
            _finding("old", "alert", ["sensor.mains"], now - 40 * 86400),  # too old
            _finding("a", "ignore", ["sensor.mains"], now - 3 * 86400),
            _finding("b", "ignore", ["sensor.mains"], now - 2 * 86400, feedback="not_useful"),
            _finding("c", "log", ["sensor.mains", "sensor.other"], now - 86400),
            _finding("d", "alert", ["sensor.unrelated"], now - 3600),
        ]
    )
    memory = SimpleNamespace(records=records)
    out = earlier_lines(memory, {"sensor.mains"})
    assert out[0] == "3 in the last 14 days: 2 ignore, 1 log"
    assert out[1].endswith('log: "Mains jumped"') and "household said: not useful" in out[2]
    assert earlier_lines(memory, {"sensor.never"}) == []
    text = build_instructions(
        task="Events", persona="p", house_notes="", context={}, items=["x"], recent=[], feedback=[], earlier=out
    )
    assert "## Your earlier findings about the same things\n- 3 in the last 14 days" in text


def test_second_opinion_verdict_line_is_parsed() -> None:
    first = {"verdict": "advise", "headline": "h", "reason": "r", "entity_ids": ["sensor.mains"], "dedupe_key": "k"}
    said = "I checked the history.\n**VERDICT: ignore | Hot water reheating, as usual | It runs every six hours.**"
    answer = parse_verdict_line(said, first)
    assert answer == {
        "verdict": "ignore",
        "headline": "Hot water reheating, as usual",
        "reason": "It runs every six hours.",
        "entity_ids": ["sensor.mains"],
        "dedupe_key": "k",
    }
    assert parse_verdict_line("No idea, sorry.", first) is None
    assert Opinion(None, "ran out of time", 30.0).summary(first) == {
        "outcome": "ran out of time",
        "seconds": 30.0,
        "first_verdict": "advise",
    }


def test_resolve_about_closes_only_that_meters_own_findings() -> None:
    records = [_finding("a", "advise", ["sensor.v"], T0), _finding("b", "advise", ["sensor.v", "cover.gate"], T0)]
    cancelled: list[str] = []
    assert resolve_about(records, "sensor.v", cancelled.append)
    assert [r.resolved for r in records] == [True, False] and cancelled == ["a"]
    assert not resolve_about(records, "sensor.v", cancelled.append)


# ---- lookup -------------------------------------------------------------------


def test_a_bursty_reading_is_summarised_as_runs() -> None:
    points = [(T0, "0")]
    for run in range(4):
        start = T0 + 600 + run * 3600
        points += [(start, "3400"), (start + 420, "3390"), (start + 430, "2")]
    readings = as_readings(points)
    out = summarise_readings(readings, T0, T0 + 4 * 3600, _local)
    assert out["lowest"] == 0 and out["highest"] == 3400 and out["latest"] == 2
    assert out["times_above"]["count"] == 4 and out["times_above"]["typical_minutes"] == 7.2
    assert out["times_above"]["latest"][0] == {"from": "t+600", "minutes": 7.2, "peak": 3400.0}
    assert len(out["by_period"]) == 4
    steady = summarise_readings([(T0, 20.0), (T0 + 60, 20.4)], T0, T0 + 3600, _local)
    assert steady["steady"] and "times_above" not in steady
    assert as_readings([(T0, "on"), (T0 + 1, "off")]) is None


def test_states_are_summarised_as_changes() -> None:
    points = [(T0, "off"), (T0 + 60, "on"), (T0 + 180, "off"), (T0 + 600, "on")]
    out = summarise_states(points, T0 + 900, _local)
    assert out["changes"] == 3
    assert {"state": "on", "times_entered": 2, "minutes_in_total": 7.0} in out["by_state"]
    assert out["latest"][0] == {"when": "t+60", "state": "on"}


def test_around_lists_changes_and_real_steps_only() -> None:
    series = {
        "binary_sensor.door": [(T0, "off"), (T0 + 30, "on")],
        "binary_sensor.window": [(T0, "off")],  # didn't change
        "sensor.hot_water": [(T0, "0"), (T0 + 20, "3400"), (T0 + 25, "3390")],
        "sensor.temp": [(T0, "20.0"), (T0 + 40, "20.2")],  # drift, not a step
        "event.doorbell": [(T0, "x"), (T0 + 10, "y")],
    }
    names = {"binary_sensor.door": "Door", "sensor.hot_water": "Hot water", "event.doorbell": "Doorbell"}
    rows = around_rows(series, names, {"sensor.hot_water": "W"}, T0, {"event.doorbell"})
    assert rows == [
        (T0 + 10, "Doorbell: event"),
        (T0 + 20, "Hot water: 0 -> 3400 W"),
        (T0 + 30, "Door: off -> on"),
    ]


def test_how_often_reads_what_was_learned() -> None:
    baseline = Baseline()
    for i in range(6):
        baseline.add_transition("sensor.hot_water", "started", NOON.replace(hour=5 if i < 4 else 23), True)
        baseline.add_duration("sensor.hot_water", "started", 420)
    records = [_finding("a", "ignore", ["sensor.hot_water"], T0), _finding("b", "ignore", ["sensor.hot_water"], T0)]
    out = how_often(baseline, records, "sensor.hot_water")
    assert out["learned"] == [
        {"state": "started", "times_seen": 6, "busiest_hours": ["05:00", "23:00"], "usually_lasts_up_to_minutes": 7.0}
    ]
    assert out["earlier_findings"] == {"ignore": 2}
    assert "note" in how_often(baseline, [], "sensor.unknown")
