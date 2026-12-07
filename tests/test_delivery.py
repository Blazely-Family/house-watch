"""Integration tests: routing, escalation, vision, personality, guidance and self-checks."""

import time
from datetime import timedelta
from types import MappingProxyType
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import Context, HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import llm
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.house_watch.const import DOMAIN
from custom_components.house_watch.detect import reasons_for
from custom_components.house_watch.detect.moment import Moment
from custom_components.house_watch.house.weather import wet_or_windy
from custom_components.house_watch.judge.context import guidance_lines, right_now
from custom_components.house_watch.personality.write_lines import write_lines

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


def _reasons(w, obs):
    """Run the detectors on an observation the way the main flow does (no evidence, no rarity)."""
    return reasons_for(Moment(obs=obs, profile=w.profile), w.detectors)[0]


async def _setup(hass: HomeAssistant, options=None, subentries=None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, title="House Watch", data={}, options=options or {}, subentries_data=subentries or []
    )
    entry.add_to_hass(hass)
    with patch("custom_components.house_watch.learn.bootstrap.Bootstrap.run", return_value=None):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


async def _call(api: llm.APIInstance, tool_input: llm.ToolInput):
    # Same as APIInstance.async_call_tool, minus the conversation trace.
    tool = next(t for t in api.tools if t.name == tool_input.tool_name)
    return await tool.async_call(api.api.hass, tool_input, api.llm_context)


def _rule(entity: str, severity: str = "alert", repeat: int = 0) -> ConfigSubentryData:
    return ConfigSubentryData(
        data=MappingProxyType(
            {"entities": [entity], "states": "on", "for_minutes": 0, "severity": severity, "repeat_minutes": repeat}
        ),
        subentry_type="always_rule",
        title="Door open",
        unique_id=None,
    )


def _speaker(hass: HomeAssistant, name: str, area_name: str) -> str:
    area = ar.async_get(hass).async_get_or_create(area_name)
    ent = er.async_get(hass).async_get_or_create("media_player", "test", name, suggested_object_id=name)
    er.async_get(hass).async_update_entity(ent.entity_id, area_id=area.id)
    hass.states.async_set(ent.entity_id, "idle")
    return ent.entity_id


async def test_alert_goes_near_motion_then_escalates(hass: HomeAssistant) -> None:
    tts = async_mock_service(hass, "tts", "speak")
    pushes = async_mock_service(hass, "notify", "mobile_app_a")
    kitchen = _speaker(hass, "kitchen", "Kitchen")
    office = _speaker(hass, "office", "Office")
    motion = er.async_get(hass).async_get_or_create("binary_sensor", "test", "m1", suggested_object_id="office_motion")
    er.async_get(hass).async_update_entity(
        motion.entity_id, area_id=ar.async_get(hass).async_get_area_by_name("Office").id
    )
    hass.states.async_set("binary_sensor.test_door", "off", {"device_class": "door"})
    hass.states.async_set(motion.entity_id, "off", {"device_class": "motion"})
    entry = await _setup(
        hass,
        options={"tts_entity": "tts.test", "speakers": [kitchen, office], "notify_services": ["notify.mobile_app_a"]},
        subentries=[_rule("binary_sensor.test_door")],
    )
    w = entry.runtime_data
    w.switches["speak"] = True
    w.profile_override = "home"
    hass.states.async_set(motion.entity_id, "on", {"device_class": "motion"})
    hass.states.async_set("binary_sensor.test_door", "on", {"device_class": "door"})
    await hass.async_block_till_done()
    assert tts and tts[0].data["media_player_entity_id"] == [office]
    assert len(pushes) == 1
    rec = w.records[-1]
    assert rec.delivery["panel_targets"] == [office]
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=4))
    await hass.async_block_till_done()
    assert tts[-1].data["media_player_entity_id"] == [kitchen]
    assert rec.delivery.get("escalated")


async def test_acknowledging_stops_escalation(hass: HomeAssistant) -> None:
    tts = async_mock_service(hass, "tts", "speak")
    async_mock_service(hass, "notify", "mobile_app_a")
    kitchen = _speaker(hass, "kitchen", "Kitchen")
    bedroom = _speaker(hass, "bedroom", "Bedroom")
    bedroom_area = ar.async_get(hass).async_get_area_by_name("Bedroom").id
    hass.states.async_set("binary_sensor.test_door", "off", {"device_class": "door"})
    entry = await _setup(
        hass,
        options={
            "tts_entity": "tts.test",
            "speakers": [kitchen, bedroom],
            "quiet_areas": [bedroom_area],
            "notify_services": ["notify.mobile_app_a"],
        },
        subentries=[_rule("binary_sensor.test_door")],
    )
    w = entry.runtime_data
    w.switches["speak"] = True
    w.profile_override = "night"
    hass.states.async_set("binary_sensor.test_door", "on", {"device_class": "door"})
    await hass.async_block_till_done()
    assert tts[0].data["media_player_entity_id"] == [kitchen]  # bedroom stays quiet
    rec = w.records[-1]
    hass.bus.async_fire("mobile_app_notification_action", {"action": f"HOUSE_WATCH|ack|{rec.id}"})
    await hass.async_block_till_done()
    assert rec.acked
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=4))
    await hass.async_block_till_done()
    assert len(tts) == 1


async def test_vision_feeds_triage_and_talks_back(hass: HomeAssistant) -> None:
    tts = async_mock_service(hass, "tts", "speak")
    asks: list[ServiceCall] = []

    async def fake_generate(call: ServiceCall):
        asks.append(call)
        if call.data.get("attachments"):
            return {
                "data": {"description": "A person in a white hoodie by the gate.", "people": 1, "look": "white hoodie"}
            }
        return {
            "data": {
                "verdict": "alert",
                "headline": "Person at the gate at night.",
                "reason": "Nobody expected.",
                "entity_ids": [],
                "dedupe_key": "gate-person",
            }
        }

    hass.services.async_register("ai_task", "generate_data", fake_generate, supports_response=SupportsResponse.ONLY)
    hass.states.async_set("ai_task.test", "ok")
    reg = er.async_get(hass)
    from homeassistant.helpers import device_registry as dr

    cfg = MockConfigEntry(domain="test")
    cfg.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(config_entry_id=cfg.entry_id, identifiers={("test", "cam")})
    cam = reg.async_get_or_create("camera", "test", "cam", suggested_object_id="gate", device_id=device.id)
    spk = reg.async_get_or_create(
        "media_player", "test", "cam_spk", suggested_object_id="gate_speaker", device_id=device.id
    )
    person = reg.async_get_or_create(
        "binary_sensor", "test", "cam_p", suggested_object_id="gate_person", device_id=device.id
    )
    hass.states.async_set(cam.entity_id, "idle")
    hass.states.async_set(spk.entity_id, "idle")
    hass.states.async_set(person.entity_id, "off", {"device_class": "occupancy"})
    hass.states.async_set("person.a", "not_home")
    entry = await _setup(
        hass, options={"ai_task_entity": "ai_task.test", "cameras": [cam.entity_id], "tts_entity": "tts.test"}
    )
    w = entry.runtime_data
    w.switches["shadow_mode"] = False
    w.switches["talk_back"] = True
    hass.states.async_set(person.entity_id, "on", {"device_class": "occupancy"})
    await hass.async_block_till_done()
    w.batcher.flush()
    job = await w.jobs.queue.get()
    assert job.priority == 0 and job.looks == [(cam.entity_id, "person")]
    await w._run_job(job)
    await hass.async_block_till_done()
    assert asks[0].data["attachments"][0]["media_content_id"] == f"media-source://camera/{cam.entity_id}"
    assert "white hoodie" in asks[1].data["instructions"]
    rec = w.records[-1]
    assert rec.evidence["seen"][0]["look"] == "white hoodie"
    said = [c for c in tts if c.data["media_player_entity_id"] == spk.entity_id]
    assert said and "you in the white hoodie" in said[0].data["message"]


async def test_reminders_use_the_phrase_bank_but_first_alert_is_plain(hass: HomeAssistant) -> None:
    async def fake_generate(call: ServiceCall):
        return {"data": {"first": ["{name} is still open, just so you know."], "repeat": ["{name}, again."]}}

    hass.services.async_register("ai_task", "generate_data", fake_generate, supports_response=SupportsResponse.ONLY)
    hass.states.async_set("ai_task.test", "ok")
    hass.states.async_set("binary_sensor.test_door", "off", {"device_class": "door", "friendly_name": "Test door"})
    entry = await _setup(
        hass, options={"ai_task_entity": "ai_task.test"}, subentries=[_rule("binary_sensor.test_door", repeat=1)]
    )
    w = entry.runtime_data
    await write_lines(w.house, w.memory, w.ask, w.rules.rules)
    assert w.bank.lines
    hass.states.async_set("binary_sensor.test_door", "on", {"device_class": "door", "friendly_name": "Test door"})
    await hass.async_block_till_done()
    assert w.records[-1].headline == "Test door is on."
    for key in w.rules.fired_at:
        w.rules.fired_at[key] -= 120  # the reminder is due
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()
    assert w.records[-1].headline == "Test door is still open, just so you know."


async def test_chat_guidance_needs_admin_confirmation_and_undoes(
    hass: HomeAssistant, hass_admin_user, hass_read_only_user
) -> None:
    entry = await _setup(hass)
    w = entry.runtime_data

    def ctx(user):
        return llm.LLMContext(
            platform="test", context=Context(user_id=user.id), language="en", assistant=None, device_id=None
        )

    api = await llm.async_get_api(hass, DOMAIN, ctx(hass_admin_user))
    preview = await _call(api, llm.ToolInput("house_watch_add_guidance", {"text": "School run at 8 is normal"}))
    assert preview["needs_confirmation"] and not w.guidance
    done = await _call(
        api, llm.ToolInput("house_watch_add_guidance", {"text": "School run at 8 is normal", "confirmed": True})
    )
    assert done["done"] and w.guidance[0]["text"] == "School run at 8 is normal"
    assert "School run" in "\n".join(guidance_lines(w.memory))
    undone = await _call(api, llm.ToolInput("house_watch_undo", {"confirmed": True}))
    assert undone["done"] and not w.guidance

    ro = await llm.async_get_api(hass, DOMAIN, ctx(hass_read_only_user))
    denied = await _call(ro, llm.ToolInput("house_watch_add_guidance", {"text": "x", "confirmed": True}))
    assert "error" in denied and not w.guidance
    status = await _call(ro, llm.ToolInput("house_watch_status", {}))
    assert status["health"] in ("ok", "degraded", "failed")


async def test_rules_can_only_be_paused_for_a_day_by_chat(hass: HomeAssistant, hass_admin_user) -> None:
    hass.states.async_set("binary_sensor.test_door", "off", {"device_class": "door"})
    entry = await _setup(hass, subentries=[_rule("binary_sensor.test_door", severity="advise")])
    w = entry.runtime_data
    hass.states.async_set("binary_sensor.test_door", "on", {"device_class": "door"})
    await hass.async_block_till_done()
    rec = w.records[-1]
    ctx = llm.LLMContext(
        platform="test", context=Context(user_id=hass_admin_user.id), language="en", assistant=None, device_id=None
    )
    api = await llm.async_get_api(hass, DOMAIN, ctx)
    res = await _call(api, llm.ToolInput("house_watch_silence", {"finding_id": rec.id, "hours": 0, "confirmed": True}))
    assert res["for"] == "24 hours"
    assert w.suppressed[rec.dedupe_key] > 0
    why = await _call(api, llm.ToolInput("house_watch_explain", {"finding_id": rec.id}))
    assert why["silenced"] and "Always-tell-me rule" in why["reason"]


async def test_self_check_announces_after_grace(hass: HomeAssistant) -> None:
    hass.states.async_set("ai_task.test", "unavailable")
    entry = await _setup(hass, options={"ai_task_entity": "ai_task.test"})
    w = entry.runtime_data
    w._tick_health(None)
    assert not any(r.dedupe_key == "self:health" for r in w.records)
    w.self_alert.bad_since -= 600
    w._tick_health(None)
    rec = w.records[-1]
    assert rec.dedupe_key == "self:health" and "language model" in rec.headline
    hass.states.async_set("ai_task.test", "ok")
    w.ask.available = True
    w._tick_health(None)
    assert rec.resolved


async def test_options_guidance_step(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "menu"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "guidance"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"guidance": "One\nTwo\n"})
    assert result["type"] == "create_entry"
    assert [g["text"] for g in entry.runtime_data.guidance] == ["One", "Two"]


async def test_durations_survive_restarts_and_always_on_is_skipped(hass: HomeAssistant) -> None:
    hass.states.async_set("switch.fridge", "on")
    hass.states.async_set("binary_sensor.shed_door", "on", {"device_class": "door"})
    entry = await _setup(hass)
    w = entry.runtime_data
    now = time.time()
    # The fridge has been on for a month and never seen off; the door was opened 3 h ago.
    w.memory.since["switch.fridge"] = ["on", now - 30 * 86400]
    w.memory.since["binary_sensor.shed_door"] = ["on", now - 3 * 3600]
    lines, ids = w.review.long_running()
    assert "switch.fridge" not in ids
    assert "binary_sensor.shed_door" in ids
    assert "for 180 min" in lines[ids.index("binary_sensor.shed_door")]
    # Coming back from unavailable is not a new transition, and keeps the real start.
    counts_before = dict(w.memory.baseline.counts.get("binary_sensor.shed_door", {}))
    hass.states.async_set("binary_sensor.shed_door", "unavailable", {"device_class": "door"})
    hass.states.async_set("binary_sensor.shed_door", "on", {"device_class": "door"})
    await hass.async_block_till_done()
    assert w.memory.since["binary_sensor.shed_door"][1] == pytest.approx(now - 3 * 3600)
    assert dict(w.memory.baseline.counts.get("binary_sensor.shed_door", {})) == counts_before


async def test_chat_says_shadow_findings_were_not_sent_and_names_people(hass: HomeAssistant, hass_admin_user) -> None:
    hass.states.async_set("binary_sensor.test_door", "off", {"device_class": "door"})
    entry = await _setup(hass, subentries=[_rule("binary_sensor.test_door", severity="advise")])
    w = entry.runtime_data
    hass.states.async_set("binary_sensor.test_door", "on", {"device_class": "door"})
    await hass.async_block_till_done()
    ctx = llm.LLMContext(
        platform="test", context=Context(user_id=hass_admin_user.id), language="en", assistant=None, device_id=None
    )
    api = await llm.async_get_api(hass, DOMAIN, ctx)
    from custom_components.house_watch.models import Finding

    w.records.append(
        Finding(
            id="abc",
            ts=time.time(),
            source="triage",
            severity="advise",
            headline="Someone at the porch",
            reason="r",
            dedupe_key="porch",
            profile="home",
            delivery={"panels": False, "phones": False, "advisory": False, "reason": "shadow mode"},
            shadow=True,
        )
    )
    recent = await _call(api, llm.ToolInput("house_watch_recent", {}))
    sent = {f["id"]: f for f in recent["findings"]}
    assert sent["abc"]["sent"] is False and "not sent" in sent["abc"]["delivery"]
    assert any(f["sent"] for f in recent["findings"] if f["id"] != "abc")  # rules deliver even in shadow
    activity = await _call(api, llm.ToolInput("house_watch_activity", {}))
    assert any("binary_sensor" not in c["what"] and "on" in c["what"] for c in activity["changes"])
    await _call(api, llm.ToolInput("house_watch_add_guidance", {"text": "Shed door is fine", "confirmed": True}))
    assert w.guidance[0]["by"] == hass_admin_user.name


async def test_restored_and_stale_events_are_not_activity(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    w = entry.runtime_data
    old = (dt_util.utcnow() - timedelta(hours=2)).isoformat()
    # Restored at startup (no old state): ignored.
    hass.states.async_set("event.gate_vehicle", old, {"event_type": "detected", "license_plate": "ABC123"})
    # Comes back after an outage with the same old event: ignored.
    hass.states.async_set("event.gate_vehicle", "unavailable")
    hass.states.async_set("event.gate_vehicle", old, {"event_type": "detected", "license_plate": "ABC123"})
    # A sensor restored at startup: ignored.
    hass.states.async_set("sensor.ams_temperature", "21.2", {"device_class": "temperature"})
    await hass.async_block_till_done()
    assert not [o for o in w.memory.timeline if o.entity_id in ("event.gate_vehicle", "sensor.ams_temperature")]
    # A fresh event is seen.
    hass.states.async_set(
        "event.gate_vehicle", dt_util.utcnow().isoformat(), {"event_type": "detected", "license_plate": "ABC123"}
    )
    await hass.async_block_till_done()
    assert [o for o in w.memory.timeline if o.entity_id == "event.gate_vehicle"]


async def test_weather_reaches_the_judgement(hass: HomeAssistant) -> None:
    hass.states.async_set(
        "weather.home",
        "pouring",
        {
            "temperature": 11,
            "temperature_unit": "°C",
            "wind_speed": 30,
            "wind_gust_speed": 55,
            "wind_speed_unit": "km/h",
        },
    )
    entry = await _setup(hass, options={"weather": "weather.home"})
    assert right_now(entry.runtime_data.house)["weather"] == "forecast pouring, 11°C, gusts 55 km/h"


async def test_open_doors_are_reviewed_when_it_rains(hass: HomeAssistant) -> None:
    hass.states.async_set("weather.home", "sunny", {"wind_gust_speed": 10, "wind_speed_unit": "km/h"})
    hass.states.async_set("binary_sensor.back_door", "on", {"device_class": "door"})
    entry = await _setup(hass, options={"weather": "weather.home"})
    w = entry.runtime_data
    assert "binary_sensor.back_door" not in w.review.long_running()[1]
    hass.states.async_set("weather.home", "pouring", {"wind_gust_speed": 10, "wind_speed_unit": "km/h"})
    assert "binary_sensor.back_door" in w.review.long_running()[1]
    hass.states.async_set("weather.home", "cloudy", {"wind_gust_speed": 70, "wind_speed_unit": "km/h"})
    assert "binary_sensor.back_door" in w.review.long_running()[1]


async def test_live_sensors_beat_the_forecast(hass: HomeAssistant) -> None:
    hass.states.async_set("weather.home", "rainy", {})  # a daily forecast icon, not rain now
    hass.states.async_set("sensor.rain_rate", "0.0", {"unit_of_measurement": "mm/h"})
    hass.states.async_set("sensor.gust", "10", {"unit_of_measurement": "m/s"})  # 36 km/h
    hass.states.async_set("binary_sensor.back_door", "on", {"device_class": "door"})
    opts = {"weather": "weather.home", "rain_sensor": "sensor.rain_rate", "gust_sensor": "sensor.gust"}
    entry = await _setup(hass, options=opts)
    w = entry.runtime_data
    assert wet_or_windy(w.house) is None
    hass.states.async_set("sensor.rain_rate", "1.4", {"unit_of_measurement": "mm/h"})
    assert wet_or_windy(w.house) == "raining 1.4 mm/h"
    hass.states.async_set("sensor.rain_rate", "0.0", {"unit_of_measurement": "mm/h"})
    hass.states.async_set("sensor.gust", "20", {"unit_of_measurement": "m/s"})  # 72 km/h
    assert wet_or_windy(w.house) == "gusts 72 km/h"
    assert "binary_sensor.back_door" in w.review.long_running()[1]


async def test_vision_uses_the_frame_from_the_moment_of_detection(hass: HomeAssistant, tmp_path) -> None:
    snaps = async_mock_service(hass, "camera", "snapshot")
    hass.config.media_dirs = {"local": str(tmp_path)}
    hass.states.async_set("ai_task.test", "ok")
    reg = er.async_get(hass)
    area = ar.async_get(hass).async_create("Drive")
    reg.async_get_or_create("camera", "test", "drive", suggested_object_id="drive")
    reg.async_update_entity("camera.drive", area_id=area.id)
    hass.states.async_set("camera.drive", "idle")
    plate = reg.async_get_or_create("event", "test", "drive_v", suggested_object_id="drive_vehicle")
    reg.async_update_entity(plate.entity_id, area_id=area.id)
    hass.states.async_set(plate.entity_id, "unknown")
    entry = await _setup(hass, options={"ai_task_entity": "ai_task.test", "cameras": ["camera.drive"]})
    w = entry.runtime_data
    hass.states.async_set(
        plate.entity_id, dt_util.utcnow().isoformat(), {"event_type": "detected", "license_plate": "XYZ123"}
    )
    await hass.async_block_till_done()
    await hass.async_block_till_done()
    assert snaps and snaps[0].data["filename"].startswith(str(tmp_path))
    media = w.snapshots.latest["camera.drive"][1]
    assert media.startswith("media-source://media_source/local/house_watch/drive-")


async def test_regular_plates_and_repeat_sightings_are_not_news(hass: HomeAssistant) -> None:
    from custom_components.house_watch.models import Observation

    entry = await _setup(hass)
    w = entry.runtime_data
    now = time.time()

    def reasons(ts):
        obs = Observation(
            ts=ts,
            entity_id="event.v",
            domain="event",
            name="V",
            old=None,
            new="detected",
            attrs={"license_plate": "ABC123"},
        )
        return [r for r in _reasons(w, obs) if "plate" in r]

    assert reasons(now - 3 * 86400)  # first ever: news
    assert not reasons(now - 3 * 86400 + 60)  # same visit
    assert reasons(now - 2 * 86400)  # second day
    assert reasons(now - 86400)  # third day
    assert not reasons(now)  # seen on three earlier days: a regular


async def test_a_likely_misread_of_a_known_plate_is_not_news(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options={"known_plates": "ABC123"})
    w = entry.runtime_data
    hass.states.async_set("event.drive_vehicle", "unknown")
    await hass.async_block_till_done()

    def seen_with(plate: str, guesses: list[str]):
        nested = {"topKCandidate": [{"name": guess, "confidence": 0.8} for guess in guesses]}
        hass.states.async_set(
            "event.drive_vehicle",
            dt_util.utcnow().isoformat(),
            {"event_type": "detected", "license_plate": plate, "attributes": nested},
        )
        return [o for o in w.memory.timeline if o.entity_id == "event.drive_vehicle"][-1]

    misread = seen_with("A8C123", ["A8C123", "ABC123"])
    await hass.async_block_till_done()
    assert misread.attrs["likely_plate"] == "ABC123"
    assert misread.attrs["known_vehicle"] == "yes"
    assert not [r for r in _reasons(w, misread) if "plate" in r]
    assert "A8C123" not in w.memory.plates  # remembered as the plate it most likely is
    assert w.memory.plates["ABC123"] >= 1

    stranger = seen_with("QRS555", ["QRS555", "QR5555"])
    await hass.async_block_till_done()
    assert "likely_plate" not in stranger.attrs and "known_vehicle" not in stranger.attrs
    assert w.memory.plates["QRS555"] == 1
    stranger.ts += 3600  # a later visit, so it isn't the same sighting counted twice
    assert [r for r in _reasons(w, stranger) if "plate" in r]


async def test_the_judge_is_told_how_guarded_the_house_is(hass: HomeAssistant) -> None:
    hass.states.async_set("person.sam", "home")
    hass.states.async_set("alarm_control_panel.house", "disarmed")
    entry = await _setup(hass, options={"alarm_panel": "alarm_control_panel.house"})
    house = entry.runtime_data.house
    assert right_now(house)["the house"] == "someone is home, no alarm is armed"
    assert house.lived_in
    hass.states.async_set("alarm_control_panel.house", "armed_night")
    assert right_now(house)["the house"] == "someone is home, the alarm is armed (armed night)"
    assert not house.lived_in
    hass.states.async_set("alarm_control_panel.house", "disarmed")
    hass.states.async_set("person.sam", "not_home")
    assert right_now(house)["the house"] == "nobody is home, no alarm is armed"
    assert not house.lived_in


async def test_tiny_changes_on_steady_sensors_are_not_flagged(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    w = entry.runtime_data
    now_dt = dt_util.now()
    for i in range(40):
        w.memory.baseline.add_value("sensor.ams_humidity", 39 + (i % 2) * 0.1, now_dt)
    hass.states.async_set("sensor.ams_humidity", "39", {"device_class": "humidity"})
    await hass.async_block_till_done()
    hass.states.async_set("sensor.ams_humidity", "38", {"device_class": "humidity"})
    await hass.async_block_till_done()
    assert not w.batcher.pending
    hass.states.async_set("sensor.ams_humidity", "70", {"device_class": "humidity"})
    await hass.async_block_till_done()
    assert w.batcher.pending
    assert all(i["entity_id"] != "sensor.ams_humidity" for i in w.recent_activity(5))
    assert any(i["entity_id"] == "sensor.ams_humidity" for i in w.recent_activity(5, readings=True))


async def test_chat_knows_who_it_is_talking_to_and_what_triggered_findings(
    hass: HomeAssistant, hass_admin_user
) -> None:
    from custom_components.house_watch.models import Finding

    entry = await _setup(hass)
    w = entry.runtime_data
    w.records.append(
        Finding(
            id="h1",
            ts=time.time(),
            source="triage",
            severity="advise",
            headline="Someone left a door open?",
            reason="r",
            dedupe_key="k",
            profile="home",
            evidence={"items": ["sensor.ams_humidity — AMS Humidity: 39 -> 38. Flagged because: odd value."]},
            shadow=True,
        )
    )
    ctx = llm.LLMContext(
        platform="test", context=Context(user_id=hass_admin_user.id), language="en", assistant=None, device_id=None
    )
    api = await llm.async_get_api(hass, DOMAIN, ctx)
    assert f"You are talking to {hass_admin_user.name}." in api.api_prompt
    recent = await _call(api, llm.ToolInput("house_watch_recent", {}))
    assert "sensor.ams_humidity" in recent["findings"][-1]["triggered_by"][0]


async def test_busy_bursts_are_split_not_truncated_and_activity_pages(hass: HomeAssistant, hass_admin_user) -> None:
    from custom_components.house_watch.models import Candidate, Evidence, Observation

    hass.states.async_set("ai_task.test", "ok")
    entry = await _setup(hass, options={"ai_task_entity": "ai_task.test"})
    w = entry.runtime_data
    for i in range(50):
        obs = Observation(
            ts=time.time(), entity_id=f"binary_sensor.d{i}", domain="binary_sensor", name=f"D{i}", old="off", new="on"
        )
        w.batcher.pending.append(Candidate(obs, ["rare"], Evidence()))
        w.memory.timeline.append(obs)
    w.batcher.flush()
    jobs = [w.jobs.queue.get_nowait() for _ in range(w.jobs.queue.qsize())]
    assert sum(len(j.items) for j in jobs) == 50 and len(jobs) == 5
    ctx = llm.LLMContext(
        platform="test", context=Context(user_id=hass_admin_user.id), language="en", assistant=None, device_id=None
    )
    api = await llm.async_get_api(hass, DOMAIN, ctx)
    first = await _call(api, llm.ToolInput("house_watch_activity", {}))
    assert first["total"] == 50 and len(first["changes"]) == 40 and first["more"] == 10
    nxt = await _call(api, llm.ToolInput("house_watch_activity", {"offset": first["next_offset"]}))
    assert len(nxt["changes"]) == 10 and nxt["more"] == 0


async def test_late_judgements_are_not_spoken(hass: HomeAssistant) -> None:
    from custom_components.house_watch.models import Finding

    entry = await _setup(hass)
    w = entry.runtime_data
    w.switches["shadow_mode"] = False
    w.switches["speak"] = True

    def finding(key):
        return Finding(
            id=key,
            ts=time.time(),
            source="triage",
            severity="alert",
            headline="h",
            reason="r",
            dedupe_key=key,
            profile="home",
        )

    late = finding("late")
    w.delivery.emit(late, from_llm=True, late=True)
    assert late.delivery["panels"] is False and late.delivery["phones"] and "not spoken" in late.delivery["reason"]
    on_time = finding("on_time")
    w.delivery.emit(on_time, from_llm=True)
    assert on_time.delivery["panels"] is True


async def test_derived_helpers_and_labelled_devices_are_skipped(hass: HomeAssistant) -> None:
    from homeassistant.helpers import device_registry as dr

    reg = er.async_get(hass)
    avg = reg.async_get_or_create("sensor", "min_max", "avg", suggested_object_id="kitchen_average")
    cfg = MockConfigEntry(domain="test")
    cfg.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=cfg.entry_id, identifiers={("test", "meter")})
    dr.async_get(hass).async_update_device(dev.id, labels={"house_watch_ignore"})
    phase = reg.async_get_or_create("sensor", "test", "pa", suggested_object_id="phase_a", device_id=dev.id)
    plain = reg.async_get_or_create("binary_sensor", "test", "door", suggested_object_id="door")
    entry = await _setup(hass)
    w = entry.runtime_data
    for e in (avg, phase, plain):
        hass.states.async_set(e.entity_id, "1")
    assert w.house.info(avg.entity_id, hass.states.get(avg.entity_id)).excluded
    assert w.house.info(phase.entity_id, hass.states.get(phase.entity_id)).excluded
    assert not w.house.info(plain.entity_id, hass.states.get(plain.entity_id)).excluded


async def test_known_plates_take_misreads_and_names(hass: HomeAssistant) -> None:
    from custom_components.house_watch.house.known_plates import parse_known_plates
    from custom_components.house_watch.models import Observation

    known = parse_known_plates("ABC123, abc-1z3 = Sam's ute\nXYZ789\nQRS1, QRS2")
    assert known == {"ABC123": "Sam's ute", "ABC1Z3": "Sam's ute", "XYZ789": "", "QRS1": "", "QRS2": ""}

    entry = await _setup(hass, options={"known_plates": "ABC123, ABC1Z3 = Sam's ute"})
    w = entry.runtime_data
    obs = Observation(
        ts=time.time(),
        entity_id="event.v",
        domain="event",
        name="V",
        old=None,
        new="detected",
        attrs={"license_plate": "ABC 1Z3"},
    )
    assert not [r for r in _reasons(w, obs) if "plate" in r]

    hass.states.async_set("event.drive_vehicle", "unknown")
    await hass.async_block_till_done()
    hass.states.async_set(
        "event.drive_vehicle", dt_util.utcnow().isoformat(), {"event_type": "detected", "license_plate": "ABC1Z3"}
    )
    await hass.async_block_till_done()
    seen = [o for o in w.memory.timeline if o.entity_id == "event.drive_vehicle"]
    assert seen and seen[-1].attrs["vehicle_of"] == "Sam's ute"
    assert "vehicle_of=Sam's ute" in seen[-1].short()
