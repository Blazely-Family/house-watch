"""Baseline bootstrap from the recorder."""

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.house_watch.const import DOMAIN
from custom_components.house_watch.learn.seed_since import seed_since

pytestmark = pytest.mark.usefixtures("recorder_mock", "enable_custom_integrations")


async def test_bootstrap_learns_from_recorder(hass: HomeAssistant) -> None:
    from pytest_homeassistant_custom_component.components.recorder.common import (
        async_wait_recording_done as wait_done,
    )

    hass.states.async_set("binary_sensor.test_door", "off", {"device_class": "door"})
    await hass.async_block_till_done()
    for state in ("on", "off", "on", "off"):
        hass.states.async_set("binary_sensor.test_door", state, {"device_class": "door"})
        await hass.async_block_till_done()
    await wait_done(hass)
    entry = MockConfigEntry(domain=DOMAIN, title="House Watch", data={}, options={})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    w = entry.runtime_data
    await w.bootstrap.run()
    assert w.bootstrap.state == "done"
    assert "binary_sensor.test_door" in w.memory.baseline.counts


async def test_history_beats_restored_since(hass: HomeAssistant) -> None:
    """Startup records 'since now'; the history pass must replace it with the real start."""
    from pytest_homeassistant_custom_component.components.recorder.common import (
        async_wait_recording_done as wait_done,
    )

    hass.states.async_set("lock.shed", "locked")
    await hass.async_block_till_done()
    hass.states.async_set("lock.shed", "unlocked")
    await hass.async_block_till_done()
    await wait_done(hass)
    real_start = hass.states.get("lock.shed").last_changed.timestamp()
    entry = MockConfigEntry(domain=DOMAIN, title="House Watch", data={}, options={})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    w = entry.runtime_data
    w.memory.since["lock.shed"] = ["unlocked", real_start + 3600]  # what a restart left behind
    await seed_since(w.house, w.memory)
    assert w.memory.since["lock.shed"][1] == pytest.approx(real_start, abs=1)
    assert w.memory.to_dict()["since_version"] == 2
