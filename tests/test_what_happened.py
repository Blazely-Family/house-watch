"""'What happened in the last N hours': the digest helpers one by one, then the chat tool end to end."""

from __future__ import annotations

import time
from unittest.mock import patch

import pytest
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import llm
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.house_watch.const import DOMAIN
from custom_components.house_watch.findings.lookup import delivered, raised_since
from custom_components.house_watch.lookup import digest
from custom_components.house_watch.lookup.digest_power import load_runs
from custom_components.house_watch.models import Finding

HOUR = 3600.0


# --- the helpers, with no Home Assistant -------------------------------------


def test_each_entity_lands_in_the_section_its_shape_says() -> None:
    assert digest.kind_of("binary_sensor.side_door", "door") == digest.OPENING
    assert digest.kind_of("cover.garage", "garage") == digest.OPENING
    assert digest.kind_of("cover.blind", "blind") == digest.OTHER
    assert digest.kind_of("lock.front", None) == digest.LOCK
    assert digest.kind_of("binary_sensor.hall_motion", "motion") == digest.MOVEMENT
    assert digest.kind_of("binary_sensor.drive_person_detected", None) == digest.MOVEMENT
    assert digest.kind_of("binary_sensor.hall_smoke", "smoke") == digest.SAFETY
    assert digest.kind_of("event.doorbell", "doorbell") == digest.EVENT
    assert digest.kind_of("light.hall", None) == digest.OTHER
    assert digest.kind_of("sensor.hall_temperature", "temperature") is None


def test_activity_counts_openings_and_time_open_inside_the_period() -> None:
    points = [(0, "off"), (1000, "on"), (1600, "off"), (5000, "on")]
    act = digest.activity(points, start=500, stop=6000)
    assert act.times == 2 and act.moments == [1000, 5000]
    assert act.seconds == 600 + 1000 and act.now


def test_something_open_the_whole_time_is_reported_without_being_counted_as_opened() -> None:
    act = digest.activity([(0, "on")], start=500, stop=4100)
    assert act.times == 0 and act.seconds == 3600 and act.now and act.any


def test_a_dropout_is_not_an_opening() -> None:
    points = [(0, "on"), (1000, "unavailable"), (1200, "on"), (2000, "off")]
    act = digest.activity(points, start=500, stop=3000)
    assert act.times == 0 and act.seconds == 1500 and not act.now


def test_a_cover_opening_and_closing_is_one_time_open() -> None:
    points = [(0, "closed"), (1000, "opening"), (1020, "open"), (1300, "closing"), (1320, "closed")]
    act = digest.activity(points, start=500, stop=3000)
    assert act.times == 1 and act.seconds == 320


def test_events_and_other_changes_are_counted_after_the_start() -> None:
    assert digest.event_times([(0, "a"), (900, "b"), (1500, "unavailable"), (1600, "c")], start=500) == [900, 1600]
    # After a restart the same state is written back: that is not the doorbell ringing again.
    assert digest.event_times([(0, "a"), (900, "unavailable"), (960, "a")], start=500) == []
    assert digest.event_times([(700, "a"), (900, "b")], start=500) == [700, 900]
    assert digest.changes([(0, "off"), (900, "on"), (950, "on"), (1200, "off")], start=500) == (2, "off")
    assert digest.changes([(0, "off")], start=500) == (0, "off")


def test_only_long_dropouts_count_as_offline() -> None:
    blip = [(0, "on"), (1000, "unavailable"), (1090, "on")]  # a restart
    assert digest.offline(blip, start=500, stop=5000) == (0.0, False)
    gone = [(0, "on"), (1000, "unavailable"), (1900, "on"), (4000, "unavailable")]
    assert digest.offline(gone, start=500, stop=5000) == (900 + 1000, True)


def test_the_still_stretch_is_the_longest_gap_of_an_hour_or_more() -> None:
    assert digest.still_stretch([1000, 2000, 9000], start=0, stop=10000) == (2000, 9000)
    assert digest.still_stretch([1000, 2000, 3000], start=0, stop=4000) is None
    assert digest.still_stretch([], start=0, stop=2 * HOUR) == (0, 2 * HOUR)


def test_appliance_runs_use_the_live_started_and_stopped_rule() -> None:
    readings = [(0, 2.0), (1000, 3400.0), (1420, 3.0), (5000, 3300.0), (5600, 3350.0)]
    runs = load_runs(readings, start=500, stop=6000, threshold=100)
    assert runs.runs == 2 and runs.seconds == 420 + 1000 and runs.longest == 1000 and runs.now
    assert load_runs([(0, 2.0), (3000, 5.0)], start=500, stop=6000, threshold=100).runs == 0


def test_findings_are_split_into_raised_logged_and_ignored() -> None:
    def finding(ts, severity, delivery=None, shadow=False):
        return Finding(
            f"f{ts}", ts, "triage", severity, "Said.", "r", "k", "home", delivery=delivery or {}, shadow=shadow
        )

    old, sent = finding(10, "alert"), finding(200, "alert", {"panels": ["a"], "reason": "spoken"})
    held = finding(300, "advise", shadow=True)
    raised, logged, ignored = raised_since([old, finding(150, "ignore"), sent, finding(250, "log"), held], 100)
    assert raised == [sent, held] and (logged, ignored) == (1, 1)
    assert delivered(sent) == (True, "spoken")
    assert delivered(held) == (False, "recorded only (shadow mode), not sent to anyone")


# --- end to end ---------------------------------------------------------------


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_chat_can_ask_what_happened_in_the_last_hours(hass: HomeAssistant) -> None:
    power = {"device_class": "power", "unit_of_measurement": "kW", "friendly_name": "Hot water power"}
    hass.states.async_set("sensor.hot_water_power", "0", power)
    hass.states.async_set("sensor.hall_temperature", "20", {"device_class": "temperature"})
    hass.states.async_set("binary_sensor.side_door", "on", {"device_class": "door", "friendly_name": "Side door"})
    hass.states.async_set(
        "binary_sensor.back_window", "off", {"device_class": "window", "friendly_name": "Back window"}
    )
    hass.states.async_set(
        "binary_sensor.hall_motion", "off", {"device_class": "motion", "friendly_name": "Hall motion"}
    )
    hass.states.async_set(
        "binary_sensor.hall_smoke", "unavailable", {"device_class": "smoke", "friendly_name": "Hall smoke"}
    )
    hass.states.async_set("event.doorbell", "x", {"friendly_name": "Doorbell"})
    hass.states.async_set("light.hall", "off", {"friendly_name": "Hall light"})
    hass.states.async_set("person.a", "home")

    entry = MockConfigEntry(
        domain=DOMAIN, title="House Watch", data={}, options={"load_sensors": ["sensor.hot_water_power"]}
    )
    entry.add_to_hass(hass)
    with (
        patch("custom_components.house_watch.learn.bootstrap.Bootstrap.run", return_value=None),
        patch("custom_components.house_watch.watcher.learn_power_history", return_value=None),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    w = entry.runtime_data
    now = time.time()

    def ago(hours: float) -> float:
        return now - hours * HOUR

    w.records.append(Finding("f1", ago(5), "triage", "advise", "Side door opened late.", "r", "k", "home", shadow=True))
    w.records.append(Finding("f2", ago(4), "triage", "log", "Hot water ran.", "r", "k2", "home"))
    w.records.append(Finding("f0", ago(30), "triage", "alert", "Long ago.", "r", "k3", "home"))

    def row(ts, state):
        return {"last_changed": dt_util.utc_from_timestamp(ts), "state": state}

    history = {
        "sensor.hot_water_power": [row(ago(13), "0"), row(ago(6), "3.4"), row(ago(5.9), "0.002")],
        "binary_sensor.side_door": [row(ago(13), "off"), row(ago(5), "on"), row(ago(4.9), "off"), row(ago(1), "on")],
        "binary_sensor.back_window": [row(ago(13), "off")],
        "binary_sensor.hall_motion": [row(ago(13), "off"), row(ago(11), "on"), row(ago(10.99), "off")],
        "binary_sensor.hall_smoke": [row(ago(13), "off"), row(ago(3), "unavailable")],
        "event.doorbell": [row(ago(13), "x"), row(ago(5.01), "y")],
        "light.hall": [row(ago(13), "off"), row(ago(11), "on"), row(ago(10.5), "off")],
    }
    asked: list[list[str]] = []

    async def fake_fetch(house, start, stop, entity_ids):
        asked.append(entity_ids)
        return {e: rows for e, rows in history.items() if e in entity_ids}

    ctx = llm.LLMContext(platform="test", context=Context(), language="en", assistant=None, device_id=None)
    api = await llm.async_get_api(hass, DOMAIN, ctx)
    tool = next(t for t in api.tools if t.name == "house_watch_what_happened")
    with patch("custom_components.house_watch.lookup.what_happened.fetch_day", fake_fetch):
        got = await tool.async_call(hass, llm.ToolInput(tool.name, {"hours": 12}), ctx)

    # People and plain readings are never read; the picked appliance meter is.
    assert "person.a" not in asked[0] and "sensor.hall_temperature" not in asked[0]
    assert "sensor.hot_water_power" in asked[0]

    assert got["hours"] == 12
    assert [r["said"] for r in got["house_watch_raised"]] == ["Side door opened late."]
    assert got["house_watch_raised"][0]["sent"] is False
    assert (got["logged_quietly"], got["ignored"]) == (1, 0)

    (door,) = got["openings"]  # the window never opened, so it isn't listed
    assert door["name"] == "Side door" and door["times_opened"] == 2 and door["open_now"]
    assert door["minutes_open"] == pytest.approx(66, abs=0.2)
    assert got["movement"] == [
        {"name": "Hall motion", "times": 1, "first": minute(ago(11)), "last": minute(ago(11)), "active_now": False}
    ]
    assert got["events"][0]["name"] == "Doorbell" and got["events"][0]["times"] == 1
    assert got["other_changes"] == [{"name": "Hall light", "changes": 2, "now": "off"}]
    assert got["appliances"] == [
        {"name": "Hot water power", "runs": 1, "minutes_running": 6.0, "longest_minutes": 6.0, "running_now": False}
    ]
    assert got["safety"] == []
    assert got["offline"] == [{"name": "Hall smoke", "minutes": 180.0, "offline_now": True}]
    # Nothing opened, moved or rang between the motion 11 hours ago and the doorbell 5 hours ago.
    assert got["still"]["hours"] == pytest.approx(6, abs=0.1)
    assert got["left_out"] == {}


def minute(ts: float) -> str:
    return dt_util.as_local(dt_util.utc_from_timestamp(ts)).strftime("%a %d %b %H:%M")
