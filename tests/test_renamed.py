"""An entity given a new entity id keeps what House Watch learned about it, and its place in the settings."""

from __future__ import annotations

import time
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.house_watch.const import DOMAIN
from custom_components.house_watch.house.renamed_options import renamed_in
from custom_components.house_watch.models import Finding, Observation
from custom_components.house_watch.watcher import RENAME_SETTLE

OLD, NEW = "binary_sensor.shed_door_contact", "binary_sensor.shed_door"


def test_settings_follow_a_rename_only_where_the_entity_was_picked() -> None:
    settings = {"load_sensors": ["sensor.a", "sensor.b"], "dark_entity": "sensor.b", "name": "sensor.b is fine"}
    assert renamed_in(settings, "sensor.b", "sensor.c") == {
        "load_sensors": ["sensor.a", "sensor.c"],
        "dark_entity": "sensor.c",
        "name": "sensor.b is fine",
    }
    assert renamed_in(settings, "sensor.z", "sensor.c") is None
    layout = {"layout": "Shed\n  s: Yard [sensor.b]\n  A note about sensor.b"}
    assert renamed_in(layout, "sensor.b", "sensor.c") is None  # only when told which text names entities
    assert renamed_in(layout, "sensor.b", "sensor.c", in_brackets=("layout",)) == {
        "layout": "Shed\n  s: Yard [sensor.c]\n  A note about sensor.b"
    }


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_renamed_entity_keeps_what_was_learned(hass: HomeAssistant) -> None:
    registry = er.async_get(hass)
    registry.async_get_or_create("binary_sensor", "test", "door-1", suggested_object_id="shed_door_contact")
    registry.async_get_or_create("sensor", "test", "meter-1", suggested_object_id="heater_power")
    hass.states.async_set(OLD, "off", {"device_class": "door", "friendly_name": "Shed door"})
    hass.states.async_set("sensor.heater_power", "0", {"device_class": "power", "unit_of_measurement": "W"})
    rule = ConfigSubentryData(
        data={"name": "Shed door", "entities": [OLD], "states": ["on"], "severity": "advise"},
        subentry_type="always_rule",
        title="Shed door",
        unique_id=None,
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="House Watch",
        data={},
        options={"load_sensors": ["sensor.heater_power"]},
        subentries_data=[rule],
    )
    entry.add_to_hass(hass)
    with (
        patch("custom_components.house_watch.learn.bootstrap.Bootstrap.run", return_value=None),
        patch("custom_components.house_watch.watcher.learn_power_history", return_value=None),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        memory = entry.runtime_data.memory
        now = dt_util.now()
        memory.baseline.add_transition(OLD, "on", now, True)
        memory.baseline.add_transition(OLD + "_2", "on", now, True)  # a different door whose id starts the same
        memory.baseline.add_duration(OLD, "on", 40.0)
        memory.since[OLD] = ["off", 123.0]
        opened = Observation(time.time(), OLD, "binary_sensor", "Shed door", "off", "on")
        memory.pairs.seen[f"{OLD}|on"] = 7
        memory.pairs.seen[f"{OLD}_2|on"] = 3
        memory.pairs.follows["light.porch|on"] = {f"{OLD}|on": 5}
        memory.suppressed[f"opening-left-open:{OLD}"] = 0
        memory.power_learned = ["sensor.heater_power"]
        memory.records.append(Finding("f1", opened.ts, "triage", "log", "Said.", "r", "k", "home", entity_ids=[OLD]))

        # A device rename gives several entities new ids at once.
        registry.async_update_entity(OLD, new_entity_id=NEW)
        registry.async_update_entity("sensor.heater_power", new_entity_id="sensor.boiler_power")
        await hass.async_block_till_done()
        assert memory.baseline.counts[NEW]["on"] and memory.power_learned == ["sensor.boiler_power"]
        # A moment later the settings follow, which reloads House Watch: what it learned must survive that.
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=RENAME_SETTLE + 1))
        await hass.async_block_till_done()
        assert entry.runtime_data.memory is not memory
        memory = entry.runtime_data.memory

    # What was learned moved with it; the other door's learning stayed put.
    assert OLD not in memory.baseline.counts and memory.baseline.counts[NEW]["on"]
    assert memory.baseline.counts[OLD + "_2"]["on"] and not memory.baseline.is_novel_entity(NEW)
    assert memory.baseline.durations[NEW]["on"] == [40.0]
    assert memory.since[NEW] == ["off", 123.0] and OLD not in memory.since
    assert memory.pairs.seen[f"{NEW}|on"] == 7 and memory.pairs.seen[f"{OLD}_2|on"] == 3
    assert memory.pairs.follows["light.porch|on"] == {f"{NEW}|on": 5}
    assert memory.suppressed == {f"opening-left-open:{NEW}": 0}
    assert memory.power_learned == ["sensor.boiler_power"]
    assert memory.records[-1].entity_ids == [NEW]
    # And the settings follow: the picked meter and the rule both point at the new ids.
    assert entry.options["load_sensors"] == ["sensor.boiler_power"]
    assert [sub.data["entities"] for sub in entry.subentries.values()] == [[NEW]]
