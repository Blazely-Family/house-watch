"""House Watch: a local AI that keeps an eye on the house."""

from __future__ import annotations

import time
from dataclasses import asdict
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import llm

from .const import DOMAIN
from .llm_api import HouseWatchAPI
from .watcher import Watcher

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.EVENT,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

type HouseWatchConfigEntry = ConfigEntry[Watcher]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Register services once."""

    def _watcher() -> Watcher:
        for entry in hass.config_entries.async_loaded_entries(DOMAIN):
            return entry.runtime_data
        raise ServiceValidationError("House Watch is not set up")

    async def get_findings(call: ServiceCall) -> ServiceResponse:
        w = _watcher()
        limit = call.data["limit"]
        hours = call.data["hours"]
        since = time.time() - hours * 3600
        recs = [r.as_dict() for r in w.records if r.ts >= since][-limit:]
        return {"findings": recs, "profile": w.profile, "suppressed": dict(w.suppressed)}

    async def feedback(call: ServiceCall) -> None:
        if not _watcher().feedback(call.data.get("finding_id"), call.data["verdict"]):
            raise ServiceValidationError("No matching finding")

    async def snooze(call: ServiceCall) -> None:
        _watcher().snooze(call.data["dedupe_key"], call.data["hours"])

    async def unsnooze(call: ServiceCall) -> None:
        _watcher().unsnooze(call.data["dedupe_key"])

    async def acknowledge(call: ServiceCall) -> None:
        if not _watcher().acknowledge(call.data.get("finding_id")):
            raise ServiceValidationError("No matching finding")

    async def _who(call: ServiceCall) -> str | None:
        if not call.context.user_id:
            return None
        user = await hass.auth.async_get_user(call.context.user_id)
        return user.name if user and user.name else call.context.user_id

    async def add_guidance(call: ServiceCall) -> ServiceResponse:
        return {"guidance": _watcher().add_guidance(call.data["text"], by=await _who(call))}

    async def remove_guidance(call: ServiceCall) -> None:
        if not _watcher().remove_guidance(call.data["guidance_id"], by=await _who(call)):
            raise ServiceValidationError("No matching guidance")

    async def get_notebook(call: ServiceCall) -> ServiceResponse:
        w = _watcher()
        return {
            "notes": [asdict(note) for note in w.notebook],
            "struck": list(w.memory.notebook.struck),
            "looks": list(w.patrols)[-call.data["looks"] :],
        }

    async def strike_note(call: ServiceCall) -> None:
        if _watcher().strike_note(call.data["note_id"].strip().lower()) is None:
            raise ServiceValidationError("No matching note")

    hass.services.async_register(
        DOMAIN,
        "get_notebook",
        get_notebook,
        schema=vol.Schema({vol.Optional("looks", default=10): vol.All(int, vol.Range(min=1, max=200))}),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN, "strike_note", strike_note, schema=vol.Schema({vol.Required("note_id"): cv.string})
    )
    hass.services.async_register(
        DOMAIN,
        "get_findings",
        get_findings,
        schema=vol.Schema(
            {
                vol.Optional("limit", default=20): vol.All(int, vol.Range(min=1, max=300)),
                vol.Optional("hours", default=24): vol.All(vol.Coerce(float), vol.Range(min=0.1, max=720)),
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "feedback",
        feedback,
        schema=vol.Schema(
            {
                vol.Optional("finding_id"): cv.string,
                vol.Required("verdict"): vol.In(["useful", "not_useful", "never"]),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "snooze",
        snooze,
        schema=vol.Schema(
            {
                vol.Required("dedupe_key"): cv.string,
                vol.Optional("hours", default=24): vol.All(vol.Coerce(float), vol.Range(min=0, max=24 * 365)),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN, "unsnooze", unsnooze, schema=vol.Schema({vol.Required("dedupe_key"): cv.string})
    )
    hass.services.async_register(
        DOMAIN, "acknowledge", acknowledge, schema=vol.Schema({vol.Optional("finding_id"): cv.string})
    )
    hass.services.async_register(
        DOMAIN,
        "add_guidance",
        add_guidance,
        schema=vol.Schema({vol.Required("text"): vol.All(cv.string, vol.Length(min=1, max=300))}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, "remove_guidance", remove_guidance, schema=vol.Schema({vol.Required("guidance_id"): cv.string})
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: HouseWatchConfigEntry) -> bool:
    """Start the watcher for this entry."""
    watcher = Watcher(hass, entry)
    entry.runtime_data = watcher
    await watcher.async_start()
    entry.async_on_unload(llm.async_register_api(hass, HouseWatchAPI(hass, watcher)))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: HouseWatchConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: HouseWatchConfigEntry) -> bool:
    """Stop the watcher."""
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        await entry.runtime_data.async_stop()
    return ok
