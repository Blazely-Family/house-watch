"""Integration tests with a real Home Assistant test instance."""

from types import MappingProxyType
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.house_watch.const import DOMAIN

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


async def _setup(hass: HomeAssistant, options=None, subentries=None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="House Watch",
        data={},
        options=options or {},
        subentries_data=subentries or [],
    )
    entry.add_to_hass(hass)
    with patch("custom_components.house_watch.learn.bootstrap.Bootstrap.run", return_value=None):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


async def test_setup_creates_device_entities(hass: HomeAssistant) -> None:
    await _setup(hass)
    assert hass.states.get("sensor.house_watch_health") is not None
    assert hass.states.get("sensor.house_watch_profile") is not None
    assert hass.states.get("switch.house_watch_shadow_mode").state == "on"
    assert hass.states.get("switch.house_watch_speak_alerts").state == "off"
    assert hass.states.get("select.house_watch_profile_override").state == "auto"


async def test_always_rule_fires_and_resolves(hass: HomeAssistant) -> None:
    hass.states.async_set("binary_sensor.test_door", "off", {"device_class": "door"})
    sub = ConfigSubentryData(
        data=MappingProxyType(
            {"entities": ["binary_sensor.test_door"], "states": "on", "for_minutes": 0, "severity": "advise"}
        ),
        subentry_type="always_rule",
        title="Door open",
        unique_id=None,
    )
    entry = await _setup(hass, subentries=[sub])
    hass.states.async_set("binary_sensor.test_door", "on", {"device_class": "door"})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.house_watch_open_advisories").state == "1"
    hass.states.async_set("binary_sensor.test_door", "off", {"device_class": "door"})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.house_watch_open_advisories").state == "0"
    assert entry.runtime_data.records[-1].resolved


async def test_unexplained_opening_away_goes_to_llm(hass: HomeAssistant) -> None:
    calls: list[ServiceCall] = []

    async def fake_generate(call: ServiceCall):
        calls.append(call)
        return {
            "data": {
                "verdict": "alert",
                "headline": "Test door opened, nobody home.",
                "reason": "No request.",
                "entity_ids": ["binary_sensor.test_door"],
                "dedupe_key": "door",
            }
        }

    hass.services.async_register("ai_task", "generate_data", fake_generate, supports_response=SupportsResponse.ONLY)
    hass.states.async_set("ai_task.test", "ok")
    hass.states.async_set("person.a", "not_home")
    hass.states.async_set("binary_sensor.test_door", "off", {"device_class": "door"})
    entry = await _setup(hass, options={"ai_task_entity": "ai_task.test"})
    w = entry.runtime_data
    hass.states.async_set("binary_sensor.test_door", "on", {"device_class": "door"})
    await hass.async_block_till_done()
    assert w.batcher.pending, "opening while away should be a candidate"
    w.batcher.flush()
    job = await w.jobs.queue.get()
    await w._run_job(job)
    await hass.async_block_till_done()
    assert calls and "## Events to judge" in calls[0].data["instructions"]
    rec = w.records[-1]
    assert rec.source == "triage" and rec.shadow  # shadow mode on by default
    assert rec.delivery.get("reason") == "shadow mode"


async def test_feedback_never_suppresses(hass: HomeAssistant) -> None:
    hass.states.async_set("binary_sensor.test_door", "off", {"device_class": "door"})
    sub = ConfigSubentryData(
        data=MappingProxyType(
            {
                "entities": ["binary_sensor.test_door"],
                "states": "on",
                "for_minutes": 0,
                "severity": "advise",
                "repeat_minutes": 0,
            }
        ),
        subentry_type="always_rule",
        title="Door open",
        unique_id=None,
    )
    entry = await _setup(hass, subentries=[sub])
    hass.states.async_set("binary_sensor.test_door", "on", {"device_class": "door"})
    await hass.async_block_till_done()
    await hass.services.async_call(DOMAIN, "feedback", {"verdict": "never"}, blocking=True)
    key = entry.runtime_data.records[-1].dedupe_key
    assert entry.runtime_data.suppressed[key] == 0
    resp = await hass.services.async_call(DOMAIN, "get_findings", {}, blocking=True, return_response=True)
    assert resp["findings"][-1]["feedback"] == "never"


@pytest.mark.parametrize("user_input", [{}])
async def test_config_flow(hass: HomeAssistant, user_input) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] == "form"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input)
    assert result["type"] == "create_entry"
