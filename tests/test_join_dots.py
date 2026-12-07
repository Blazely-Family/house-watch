"""End to end: picked meters become facts, dots reach the judge, the second opinion, and the lookup tools.

All names and entities are invented.
"""

import asyncio
import time
from unittest.mock import patch

import pytest
from homeassistant.core import Context, HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import llm
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.house_watch.const import DOMAIN
from custom_components.house_watch.judge.context import recent_lines
from custom_components.house_watch.lookup.which_entity import which_entity
from custom_components.house_watch.models import Candidate, Evidence, Finding, Observation

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

POWER = {"device_class": "power", "unit_of_measurement": "W"}
VOLTS = {"device_class": "voltage", "unit_of_measurement": "V", "friendly_name": "Mains voltage"}
HOT_WATER = POWER | {"friendly_name": "Hot water power"}


async def _setup(hass: HomeAssistant, options=None) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="House Watch", data={}, options=options or {})
    entry.add_to_hass(hass)
    with (
        patch("custom_components.house_watch.learn.bootstrap.Bootstrap.run", return_value=None),
        patch("custom_components.house_watch.watcher.learn_power_history", return_value=None),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


def _verdict(verdict: str, headline: str = "Something happened.", ids=None) -> dict:
    return {
        "data": {
            "verdict": verdict,
            "headline": headline,
            "reason": "Because.",
            "entity_ids": ids or [],
            "dedupe_key": "k",
        }
    }


def _fake_models(hass: HomeAssistant, answers: dict, asks: list, *, slow: str | None = None) -> None:
    """Register ai_task.generate_data: each entity answers with its verdict; `slow` never answers in time."""

    async def fake_generate(call: ServiceCall):
        asks.append(call)
        if call.data["entity_id"] == slow:
            await asyncio.sleep(5)
        return _verdict(answers[call.data["entity_id"]])

    hass.services.async_register("ai_task", "generate_data", fake_generate, supports_response=SupportsResponse.ONLY)
    for entity_id in answers:
        hass.states.async_set(entity_id, "ok")


def _candidate(w, entity_id="binary_sensor.side_door") -> None:
    obs = Observation(time.time(), entity_id, "binary_sensor", "Side door", "off", "on", device_class="door")
    w.batcher.pending.append(Candidate(obs, ["rare for this time"], Evidence()))


async def _judge(hass: HomeAssistant, w) -> None:
    w.batcher.flush()
    await w._run_job(await w.jobs.queue.get())
    await hass.async_block_till_done()


async def test_picked_meters_become_facts_and_raw_watts_stay_out(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.hot_water_power", "0", HOT_WATER)
    hass.states.async_set("sensor.mains_power", "80", POWER)
    entry = await _setup(
        hass, options={"load_sensors": ["sensor.hot_water_power"], "supply_sensors": ["sensor.mains_power"]}
    )
    w = entry.runtime_data
    now = dt_util.now()
    for i in range(40):  # an hourly normal of about 80 W: unpicked, a jump to 3,500 W would be "5 sigma"
        w.memory.baseline.add_value("sensor.mains_power", 80 + i % 3, now)
    hass.states.async_set("sensor.mains_power", "82", POWER)
    hass.states.async_set("sensor.mains_power", "3500", POWER)
    hass.states.async_set("sensor.hot_water_power", "3400", HOT_WATER)
    await hass.async_block_till_done()
    assert not w.batcher.pending  # no "unusual value" candidate, and a load starting isn't judged on its own
    recent = recent_lines(w.memory)
    assert len(recent) == 1 and recent[0].endswith("Hot water power: stopped -> started (watts=3400)")
    assert [i["what"] for i in w.recent_activity(5)] == ["Hot water power: stopped -> started (watts=3400)"]
    assert w.memory.baseline.times_seen("sensor.hot_water_power", "started") == 1
    hass.states.async_set("sensor.hot_water_power", "1", HOT_WATER)
    await hass.async_block_till_done()
    assert recent_lines(w.memory)[-1].split(" ", 1)[1].startswith("Hot water power: started -> stopped")


async def test_voltage_out_of_range_is_judged_then_closes_itself(hass: HomeAssistant, freezer) -> None:
    asks: list[ServiceCall] = []

    async def fake_generate(call: ServiceCall):
        asks.append(call)
        return _verdict("advise", "Mains voltage is high.", ["sensor.mains_voltage"])

    hass.services.async_register("ai_task", "generate_data", fake_generate, supports_response=SupportsResponse.ONLY)
    hass.states.async_set("ai_task.test", "ok")
    hass.states.async_set("sensor.mains_voltage", "240", VOLTS)
    entry = await _setup(hass, options={"ai_task_entity": "ai_task.test", "voltage_sensors": ["sensor.mains_voltage"]})
    w = entry.runtime_data
    w.switches["shadow_mode"] = False
    hass.states.async_set("sensor.mains_voltage", "241", VOLTS)
    hass.states.async_set("sensor.mains_voltage", "258", VOLTS)
    await hass.async_block_till_done()
    assert not w.batcher.pending  # one high reading isn't news
    freezer.tick(70)
    hass.states.async_set("sensor.mains_voltage", "259", VOLTS)
    await hass.async_block_till_done()
    assert len(w.batcher.pending) == 1
    await _judge(hass, w)
    brief = asks[0].data["instructions"]
    assert "Mains voltage: normal -> out of range (volts=259, minutes=1.2)" in brief
    assert "supply voltage 259 V has been above 253 V for 1 min" in brief
    assert "has been out of range 0 times before" in brief
    rec = w.records[-1]
    assert rec.severity == "advise" and not rec.resolved and w.open_advisories()
    freezer.tick(60)
    hass.states.async_set("sensor.mains_voltage", "240", VOLTS)
    await hass.async_block_till_done()
    assert rec.resolved and not w.open_advisories()
    assert w.memory.baseline.times_seen("sensor.mains_voltage", "out of range") == 1


async def test_a_plug_near_its_rating_is_judged_then_closes_itself(hass: HomeAssistant, freezer) -> None:
    asks: list[ServiceCall] = []

    async def fake_generate(call: ServiceCall):
        asks.append(call)
        return _verdict("advise", "The heater plug is near its limit.", ["sensor.heater_plug_power"])

    hass.services.async_register("ai_task", "generate_data", fake_generate, supports_response=SupportsResponse.ONLY)
    hass.states.async_set("ai_task.test", "ok")
    heater = POWER | {"friendly_name": "Heater plug power"}
    hass.states.async_set("sensor.heater_plug_power", "5", heater)
    entry = await _setup(hass, options={"ai_task_entity": "ai_task.test", "plug_sensors": ["sensor.heater_plug_power"]})
    w = entry.runtime_data
    w.switches["shadow_mode"] = False
    hass.states.async_set("sensor.heater_plug_power", "1200", heater)
    await hass.async_block_till_done()
    assert not w.batcher.pending  # half the rating is nothing
    hass.states.async_set("sensor.heater_plug_power", "2210", heater)
    hass.states.async_set("sensor.heater_plug_power", "2250", heater)
    await hass.async_block_till_done()
    assert len(w.batcher.pending) == 1  # raised on the first reading, once
    await _judge(hass, w)
    brief = asks[0].data["instructions"]
    assert "Heater plug power: normal -> near its rating (watts=2210, rated_watts=2400)" in brief
    assert "drawing 2,210 W, within 10% of the 2,400 W a plug like this is rated for" in brief
    assert "has been this close to its rating 0 times before" in brief
    rec = w.records[-1]
    assert rec.severity == "advise" and not rec.resolved
    freezer.tick(240)
    hass.states.async_set("sensor.heater_plug_power", "8", heater)
    await hass.async_block_till_done()
    assert rec.resolved and not w.open_advisories()
    assert w.memory.baseline.times_seen("sensor.heater_plug_power", "near its rating") == 1
    assert w.memory.baseline.durations["sensor.heater_plug_power"]["near its rating"] == [240]


async def test_a_plug_can_be_an_appliance_meter_as_well(hass: HomeAssistant) -> None:
    oven = POWER | {"friendly_name": "Bench oven power"}
    hass.states.async_set("sensor.bench_oven_power", "0", oven)
    picked = ["sensor.bench_oven_power"]
    entry = await _setup(hass, options={"load_sensors": picked, "plug_sensors": picked})
    w = entry.runtime_data
    hass.states.async_set("sensor.bench_oven_power", "2300", oven)
    await hass.async_block_till_done()
    whats = [i["what"] for i in w.recent_activity(5)]
    assert "Bench oven power: stopped -> started (watts=2300)" in whats  # the appliance, a fact only
    assert "Bench oven power: normal -> near its rating (watts=2300, rated_watts=2400)" in whats
    assert [c.reasons for c in w.batcher.pending] == [
        ["drawing 2,300 W, within 10% of the 2,400 W a plug like this is rated for"]
    ]


async def test_power_must_stay_unusual_for_a_few_minutes_other_readings_count_at_once(
    hass: HomeAssistant, freezer
) -> None:
    desk = POWER | {"friendly_name": "Desk plug power"}
    room = {"device_class": "temperature", "unit_of_measurement": "°C", "friendly_name": "Study temperature"}
    hass.states.async_set("sensor.desk_plug_power", "36", desk)
    hass.states.async_set("sensor.study_temperature", "20", room)
    entry = await _setup(hass)
    w = entry.runtime_data
    now = dt_util.now()
    for i in range(40):
        w.memory.baseline.add_value("sensor.desk_plug_power", 35 + i % 3, now)
        w.memory.baseline.add_value("sensor.study_temperature", 20 + (i % 3) / 10, now)
    hass.states.async_set("sensor.desk_plug_power", "70", desk)  # one stray sample
    hass.states.async_set("sensor.desk_plug_power", "37", desk)
    await hass.async_block_till_done()
    assert not w.batcher.pending
    for watts in ("410", "405", "412", "408"):  # something is really running: a minute apart
        hass.states.async_set("sensor.desk_plug_power", watts, desk)
        await hass.async_block_till_done()
        freezer.tick(60)
    assert len(w.batcher.pending) == 1
    assert w.batcher.pending[0].reasons[0].endswith("and has stayed that far out for 3 min")
    hass.states.async_set("sensor.study_temperature", "31", room)
    await hass.async_block_till_done()
    assert len(w.batcher.pending) == 2  # a temperature that far out counts on its first reading


async def test_the_judge_is_told_what_changed_just_before_and_how_often(hass: HomeAssistant) -> None:
    asks: list[ServiceCall] = []
    _fake_models(hass, {"ai_task.test": "log"}, asks)
    hass.states.async_set("person.a", "not_home")
    hass.states.async_set("binary_sensor.side_door", "off", {"device_class": "door"})
    hass.states.async_set("switch.pump", "off")
    entry = await _setup(hass, options={"ai_task_entity": "ai_task.test"})
    w = entry.runtime_data
    w.records.append(
        Finding(
            "old",
            time.time() - 3600,
            "triage",
            "ignore",
            "Side door opened again.",
            "r",
            "k",
            "away",
            entity_ids=["binary_sensor.side_door"],
        )
    )
    hass.states.async_set("switch.pump", "on")
    await hass.async_block_till_done()
    hass.states.async_set("binary_sensor.side_door", "on", {"device_class": "door"})
    await hass.async_block_till_done()
    await _judge(hass, w)
    brief = asks[0].data["instructions"]
    assert "changed elsewhere just before: pump: off -> on, 0 s earlier" in brief
    assert "this has not been seen before" in brief
    assert "## Your earlier findings about the same things\n- 1 in the last 14 days: 1 ignore" in brief
    assert w.memory.pairs.follows["binary_sensor.side_door|on"] == {"switch.pump|on": 1}


async def test_an_advisory_waits_for_the_second_opinion(hass: HomeAssistant) -> None:
    asks: list[ServiceCall] = []
    _fake_models(hass, {"ai_task.fast": "advise", "ai_task.thinker": "log"}, asks)
    entry = await _setup(hass, options={"ai_task_entity": "ai_task.fast", "second_opinion_entity": "ai_task.thinker"})
    w = entry.runtime_data
    w.switches["shadow_mode"] = False
    _candidate(w)
    await _judge(hass, w)
    assert [c.data["entity_id"] for c in asks] == ["ai_task.fast", "ai_task.thinker"]
    assert "## Second look" in asks[1].data["instructions"] and "- verdict: advise" in asks[1].data["instructions"]
    rec = w.records[-1]
    assert rec.severity == "log" and not w.open_advisories()
    assert rec.llm["second_opinion"]["outcome"] == "changed the verdict"
    assert rec.llm["second_opinion"]["first_verdict"] == "advise"
    # Things only logged or ignored never get a second look, and the switch turns it off.
    asks.clear()
    _fake_models(hass, {"ai_task.fast": "log", "ai_task.thinker": "alert"}, asks)
    _candidate(w)
    await _judge(hass, w)
    assert [c.data["entity_id"] for c in asks] == ["ai_task.fast"]


async def test_an_alert_goes_out_first_and_is_stood_down_after(hass: HomeAssistant) -> None:
    asks: list[ServiceCall] = []
    _fake_models(hass, {"ai_task.fast": "alert", "ai_task.thinker": "ignore"}, asks)
    entry = await _setup(hass, options={"ai_task_entity": "ai_task.fast", "second_opinion_entity": "ai_task.thinker"})
    w = entry.runtime_data
    w.switches["shadow_mode"] = False
    order: list[str] = []
    emit = w.judge_events.emit

    def spy(finding, **kw):
        order.append(f"emit {finding.severity} after {len(asks)} ask(s)")
        emit(finding, **kw)

    w.judge_events.emit = spy
    _candidate(w)
    await _judge(hass, w)
    assert order == ["emit alert after 1 ask(s)"] and len(asks) == 2
    rec = w.records[-1]
    assert rec.severity == "alert" and rec.resolved and rec.llm["second_opinion"]["stood_down"]
    assert not w.open_advisories()


async def test_a_second_opinion_that_runs_out_of_time_changes_nothing(hass: HomeAssistant) -> None:
    asks: list[ServiceCall] = []
    _fake_models(hass, {"ai_task.fast": "advise", "ai_task.thinker": "ignore"}, asks, slow="ai_task.thinker")
    entry = await _setup(hass, options={"ai_task_entity": "ai_task.fast", "second_opinion_entity": "ai_task.thinker"})
    w = entry.runtime_data
    w.switches["shadow_mode"] = False
    w.tunables["second_opinion_seconds"] = 0.05
    _candidate(w)
    await _judge(hass, w)
    rec = w.records[-1]
    assert rec.severity == "advise" and rec.llm["second_opinion"]["outcome"] == "ran out of time"
    assert w.llm_available is True  # the thinker being slow says nothing about the main model


async def test_a_second_opinion_with_no_headline_still_counts(hass: HomeAssistant) -> None:
    async def fake_generate(call: ServiceCall):
        if call.data["entity_id"] == "ai_task.thinker":
            return _verdict("log", headline="")  # stood down, and nothing to say about it
        return _verdict("advise", headline="Side door opened.")

    hass.services.async_register("ai_task", "generate_data", fake_generate, supports_response=SupportsResponse.ONLY)
    entry = await _setup(hass, options={"ai_task_entity": "ai_task.fast", "second_opinion_entity": "ai_task.thinker"})
    w = entry.runtime_data
    w.switches["shadow_mode"] = False
    _candidate(w)
    await _judge(hass, w)
    rec = w.records[-1]
    assert rec.severity == "log" and rec.headline == "Side door opened."
    assert rec.llm["second_opinion"]["outcome"] == "changed the verdict"


async def test_a_conversation_agent_can_give_the_second_opinion(hass: HomeAssistant) -> None:
    asks: list[ServiceCall] = []
    said: list[ServiceCall] = []
    _fake_models(hass, {"ai_task.fast": "advise"}, asks)

    async def fake_process(call: ServiceCall):
        said.append(call)
        speech = "Looked at the history.\nVERDICT: log | Side door, as most mornings | It opens at this time most days."
        return {"response": {"speech": {"plain": {"speech": speech}}}}

    hass.services.async_register("conversation", "process", fake_process, supports_response=SupportsResponse.ONLY)
    entry = await _setup(
        hass, options={"ai_task_entity": "ai_task.fast", "second_opinion_entity": "conversation.thinker"}
    )
    w = entry.runtime_data
    w.switches["shadow_mode"] = False
    _candidate(w)
    await _judge(hass, w)
    assert said[0].data["agent_id"] == "conversation.thinker" and "VERDICT:" in said[0].data["text"]
    assert said[0].context.user_id is None  # no user, so the agent's House Watch tools can only read
    rec = w.records[-1]
    assert rec.severity == "log" and rec.headline == "Side door, as most mornings"


async def test_chat_can_look_up_history_what_else_changed_and_how_often(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.hot_water_power", "0", HOT_WATER)
    hass.states.async_set("binary_sensor.side_door", "off", {"device_class": "door", "friendly_name": "Side door"})
    hass.states.async_set("person.a", "home")
    entry = await _setup(hass)
    w = entry.runtime_data
    now = time.time()
    w.records.append(Finding("f1", now - 600, "triage", "log", "Mains jumped.", "r", "k", "home"))

    def row(ts, state):
        return {"last_changed": dt_util.utc_from_timestamp(ts), "state": state}

    async def fake_fetch(house, start, stop, entity_ids):
        assert "person.a" not in entity_ids  # people's whereabouts are never looked up
        history = {
            "sensor.hot_water_power": [row(now - 900, "0"), row(now - 620, "3400"), row(now - 200, "2")],
            "binary_sensor.side_door": [row(now - 900, "off"), row(now - 590, "on")],
        }
        return {e: [r for r in rows if r["last_changed"] <= stop] for e, rows in history.items() if e in entity_ids}

    ctx = llm.LLMContext(platform="test", context=Context(), language="en", assistant=None, device_id=None)
    api = await llm.async_get_api(hass, DOMAIN, ctx)

    async def call(name, args):
        tool = next(t for t in api.tools if t.name == name)
        return await tool.async_call(hass, llm.ToolInput(name, args), ctx)

    with (
        patch("custom_components.house_watch.lookup.history.fetch_day", fake_fetch),
        patch("custom_components.house_watch.lookup.around.fetch_day", fake_fetch),
    ):
        history = await call("house_watch_history", {"entity": "hot water power", "hours": 1})
        assert history["highest"] == 3400 and history["times_above"]["count"] == 1 and history["unit"] == "W"
        around = await call("house_watch_around", {"finding_id": "f1", "minutes": 5})
        assert [c["what"] for c in around["changes"]] == ["Hot water power: 0 -> 3400 W", "Side door: off -> on"]
        assert "error" in await call("house_watch_history", {"entity": "person.a"})
        assert "error" in await call("house_watch_history", {"entity": "nothing like this"})
    w.memory.baseline.add_transition("binary_sensor.side_door", "on", dt_util.now(), True)
    often = await call("house_watch_how_often", {"entity": "Side door"})
    assert often["learned"][0]["state"] == "on" and often["learned"][0]["times_seen"] == 1


async def test_a_name_that_fits_the_relay_looks_up_the_picked_meter_beside_it(hass: HomeAssistant) -> None:
    entry = await _setup(hass, {"load_sensors": ["sensor.water_heater_power"]})
    device = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={("test", "heater")})
    entities = er.async_get(hass)
    entities.async_get_or_create("switch", "test", "relay", suggested_object_id="water_heater", device_id=device.id)
    entities.async_get_or_create(
        "sensor", "test", "power", suggested_object_id="water_heater_power", device_id=device.id
    )
    hass.states.async_set("switch.water_heater", "on", {"friendly_name": "Water heater"})
    hass.states.async_set("sensor.water_heater_power", "0", POWER | {"friendly_name": "Water heater power"})
    hass.states.async_set("switch.water_pump", "on", {"friendly_name": "Water pump"})
    w = entry.runtime_data
    assert which_entity(w.house, "Water heater") == "sensor.water_heater_power"  # the meter, not the relay
    assert which_entity(w.house, "switch.water_heater") == "switch.water_heater"  # an id is taken as given
    assert "did_you_mean" in which_entity(w.house, "water")  # two devices: still asks which


async def test_the_meter_can_sit_on_a_sub_device_of_the_relay(hass: HomeAssistant) -> None:
    entry = await _setup(hass, {"load_sensors": ["sensor.water_heater_ch1_power", "sensor.bench_plug_power"]})
    devices, entities = dr.async_get(hass), er.async_get(hass)
    relay = devices.async_get_or_create(config_entry_id=entry.entry_id, identifiers={("test", "heater")})
    hub = devices.async_get_or_create(config_entry_id=entry.entry_id, identifiers={("test", "hub")})
    for object_id, parent in (
        ("water_heater_ch1_power", relay),
        ("water_heater_ch2_power", relay),
        ("bench_plug_power", hub),
    ):
        under = devices.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={("test", object_id)},
            via_device=next(iter(parent.identifiers)),
        )
        entities.async_get_or_create("sensor", "test", object_id, suggested_object_id=object_id, device_id=under.id)
    entities.async_get_or_create("switch", "test", "relay", suggested_object_id="water_heater", device_id=relay.id)
    entities.async_get_or_create("switch", "test", "hub", suggested_object_id="hub", device_id=hub.id)
    hass.states.async_set("switch.water_heater", "on", {"friendly_name": "Water heater"})
    hass.states.async_set("switch.hub", "on", {"friendly_name": "Hub"})
    hass.states.async_set("sensor.water_heater_ch1_power", "0", POWER | {"friendly_name": "Water heater CH1 power"})
    hass.states.async_set("sensor.water_heater_ch2_power", "0", POWER | {"friendly_name": "Water heater CH2 power"})
    hass.states.async_set("sensor.bench_plug_power", "0", POWER | {"friendly_name": "Bench plug power"})
    w = entry.runtime_data
    # The relay's name finds the one picked meter under it (the other channel isn't picked).
    assert which_entity(w.house, "Water heater") == "sensor.water_heater_ch1_power"
    # A hub is not an appliance: a picked meter that hangs off it under another name isn't what "Hub" means.
    assert which_entity(w.house, "Hub") == "switch.hub"


async def test_meters_and_second_opinion_can_be_picked_in_configure(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.hot_water_power", "0", POWER)
    hass.states.async_set("sensor.mains_voltage", "240", VOLTS)
    hass.states.async_set("conversation.thinker", "ok")
    entry = await _setup(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "settings"})
    picked = {
        "load_sensors": ["sensor.hot_water_power"],
        "voltage_sensors": ["sensor.mains_voltage"],
        "plug_sensors": ["sensor.hot_water_power"],
        "second_opinion_entity": "conversation.thinker",
    }
    with patch("custom_components.house_watch.watcher.learn_power_history", return_value=None):
        result = await hass.config_entries.options.async_configure(result["flow_id"], picked)
        await hass.async_block_till_done()
    assert result["type"] == "create_entry"
    w = entry.runtime_data
    assert w.house.power_role("sensor.hot_water_power") == "load"
    assert w.house.power_role("sensor.mains_voltage") == "voltage"
    assert w.house.is_plug("sensor.hot_water_power") and not w.house.is_plug("sensor.mains_voltage")
    assert hass.states.get("number.house_watch_voltage_high").state == "253.0"
    assert hass.states.get("number.house_watch_plug_rating").state == "2400.0"
    assert hass.states.get("number.house_watch_plug_near_rating_margin").state == "10.0"
    assert hass.states.get("number.house_watch_unusual_power_for_at_least").state == "3.0"
    assert hass.states.get("number.house_watch_second_opinion_time_limit").state == "30.0"
    assert hass.states.get("switch.house_watch_second_opinion").state == "on"


async def test_a_cover_disagreeing_with_the_cover_it_hangs_off_is_put_up_for_review(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    w = entry.runtime_data
    devices, entities = dr.async_get(hass), er.async_get(hass)
    shed = devices.async_get_or_create(config_entry_id=entry.entry_id, identifiers={("test", "shed")})
    timer = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "shed_timer")}, via_device=("test", "shed")
    )
    entities.async_get_or_create("cover", "test", "shed", suggested_object_id="shed", device_id=shed.id)
    entities.async_get_or_create("cover", "test", "timer", suggested_object_id="shed_timer", device_id=timer.id)
    garage = {"device_class": "garage"}
    hass.states.async_set("cover.shed", "closed", garage | {"friendly_name": "Shed"})
    hass.states.async_set("cover.shed_timer", "closed", garage | {"friendly_name": "Shed timer"})
    await hass.async_block_till_done()
    assert w.review.long_running() == ([], [])
    # The hardware says it opened an hour ago; the timer never heard about it.
    hass.states.async_set("cover.shed", "open", garage | {"friendly_name": "Shed"})
    await hass.async_block_till_done()
    assert not any("disagreed" in line for line in w.review.long_running()[0])  # only just now
    now = time.time()
    w.memory.since["cover.shed"] = ["open", now - 3600]
    w.memory.since["cover.shed_timer"] = ["closed", now - 7200]
    lines, ids = w.review.long_running()
    assert ids[:2] == ["cover.shed_timer", "cover.shed"]
    assert "Shed timer says closed, but Shed (cover.shed), the device it is linked to, says open" in lines[0]
    assert "disagreed for 60 min" in lines[0]
    # The evidence for the timer's own changes now includes what happened on the shed's device.
    info = w.house.info("cover.shed_timer", hass.states.get("cover.shed_timer"))
    assert info.parent_device_id == shed.id
