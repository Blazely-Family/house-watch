"""Config flow, options and 'always tell me' rule subentries."""

from __future__ import annotations

import re
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector

from .const import (
    CONF_AI_TASK_ENTITY,
    CONF_ALARM_PANEL,
    CONF_ANNOUNCE_SCRIPT,
    CONF_CAMERAS,
    CONF_DARK_ENTITY,
    CONF_GUST_SENSOR,
    CONF_HOUSE_NOTES,
    CONF_IGNORE_LABEL,
    CONF_KNOWN_PLATES,
    CONF_LAYOUT,
    CONF_LOAD_SENSORS,
    CONF_NOTIFY_SERVICES,
    CONF_PERSONA,
    CONF_PERSONS,
    CONF_PLUG_SENSORS,
    CONF_QUIET_AREAS,
    CONF_RAIN_SENSOR,
    CONF_SECOND_OPINION,
    CONF_SPEAKERS,
    CONF_SUPPLY_SENSORS,
    CONF_TALKBACK_MESSAGE,
    CONF_TTS_ENTITY,
    CONF_VOLTAGE_SENSORS,
    CONF_WEATHER,
    DEFAULT_IGNORE_LABEL,
    DEFAULT_PERSONA,
    DOMAIN,
    NAME,
    PROFILES,
    RULE_ENTITIES,
    RULE_FOR_MINUTES,
    RULE_MESSAGE,
    RULE_ONLY_DARK,
    RULE_PROFILES,
    RULE_REPEAT_MINUTES,
    RULE_SEVERITY,
    RULE_STATES,
    SEVERITY_ADVISE,
    SEVERITY_ALERT,
    SUBENTRY_ALWAYS_RULE,
)
from .layout.glass import glass_at
from .layout.match import make_plan
from .layout.read_layout import read_layout


def _notify_services(hass: HomeAssistant) -> list[str]:
    return sorted(
        name
        for name in hass.services.async_services_for_domain("notify")
        if name not in ("send_message", "persistent_notification", "notify")
    )


def _settings_schema(hass: HomeAssistant, current: dict[str, Any]) -> vol.Schema:
    """Main settings, shared by setup and options."""

    def opt(key: str, default: Any = None) -> Any:
        val = current.get(key, default)
        return {"suggested_value": val} if val not in (None, "", []) else {}

    return vol.Schema(
        {
            vol.Optional(CONF_AI_TASK_ENTITY, description=opt(CONF_AI_TASK_ENTITY)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="ai_task")
            ),
            vol.Optional(CONF_SECOND_OPINION, description=opt(CONF_SECOND_OPINION)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=["ai_task", "conversation"])
            ),
            vol.Optional(CONF_DARK_ENTITY, description=opt(CONF_DARK_ENTITY)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=["binary_sensor", "input_boolean"])
            ),
            vol.Optional(CONF_PERSONS, description=opt(CONF_PERSONS)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="person", multiple=True)
            ),
            vol.Optional(CONF_ALARM_PANEL, description=opt(CONF_ALARM_PANEL)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="alarm_control_panel")
            ),
            vol.Optional(CONF_WEATHER, description=opt(CONF_WEATHER)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="weather")
            ),
            vol.Optional(CONF_RAIN_SENSOR, description=opt(CONF_RAIN_SENSOR)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor", device_class="precipitation_intensity")
            ),
            vol.Optional(CONF_GUST_SENSOR, description=opt(CONF_GUST_SENSOR)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor", device_class="wind_speed")
            ),
            vol.Optional(CONF_ANNOUNCE_SCRIPT, description=opt(CONF_ANNOUNCE_SCRIPT)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="script")
            ),
            vol.Optional(CONF_TTS_ENTITY, description=opt(CONF_TTS_ENTITY)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="tts")
            ),
            vol.Optional(CONF_SPEAKERS, description=opt(CONF_SPEAKERS)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="media_player", multiple=True)
            ),
            vol.Optional(CONF_QUIET_AREAS, description=opt(CONF_QUIET_AREAS)): selector.AreaSelector(
                selector.AreaSelectorConfig(multiple=True)
            ),
            vol.Optional(CONF_NOTIFY_SERVICES, description=opt(CONF_NOTIFY_SERVICES)): selector.SelectSelector(
                selector.SelectSelectorConfig(options=_notify_services(hass), multiple=True, custom_value=True)
            ),
            vol.Optional(
                CONF_IGNORE_LABEL, description={"suggested_value": current.get(CONF_IGNORE_LABEL, DEFAULT_IGNORE_LABEL)}
            ): selector.LabelSelector(),
            vol.Optional(
                CONF_PERSONA, description={"suggested_value": current.get(CONF_PERSONA, DEFAULT_PERSONA)}
            ): selector.TextSelector(selector.TextSelectorConfig(multiline=True)),
            vol.Optional(CONF_HOUSE_NOTES, description=opt(CONF_HOUSE_NOTES)): selector.TextSelector(
                selector.TextSelectorConfig(multiline=True)
            ),
            vol.Optional(CONF_KNOWN_PLATES, description=opt(CONF_KNOWN_PLATES)): selector.TextSelector(
                selector.TextSelectorConfig(multiline=True)
            ),
            vol.Optional(CONF_CAMERAS, description=opt(CONF_CAMERAS)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="camera", multiple=True)
            ),
            vol.Optional(CONF_TALKBACK_MESSAGE, description=opt(CONF_TALKBACK_MESSAGE)): selector.TextSelector(),
            vol.Optional(CONF_LOAD_SENSORS, description=opt(CONF_LOAD_SENSORS)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor", device_class="power", multiple=True)
            ),
            vol.Optional(CONF_SUPPLY_SENSORS, description=opt(CONF_SUPPLY_SENSORS)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor", device_class="power", multiple=True)
            ),
            vol.Optional(CONF_VOLTAGE_SENSORS, description=opt(CONF_VOLTAGE_SENSORS)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor", device_class="voltage", multiple=True)
            ),
            vol.Optional(CONF_PLUG_SENSORS, description=opt(CONF_PLUG_SENSORS)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor", device_class="power", multiple=True)
            ),
        }
    )


class HouseWatchConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up House Watch."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Single step: the main settings (all optional)."""
        if user_input is not None:
            return self.async_create_entry(title=NAME, data={}, options=user_input)
        return self.async_show_form(step_id="user", data_schema=_settings_schema(self.hass, {}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Options flow."""
        return HouseWatchOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry: ConfigEntry) -> dict[str, type[ConfigSubentryFlow]]:
        """'Always tell me' rules are subentries."""
        return {SUBENTRY_ALWAYS_RULE: AlwaysRuleFlow}


class HouseWatchOptionsFlow(OptionsFlow):
    """Change the main settings, the house layout, the household's standing guidance, or strike notes from the notebook."""

    _layout_text: str = ""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose what to change."""
        return self.async_show_menu(step_id="init", menu_options=["settings", "layout", "guidance", "notebook"])

    async def async_step_settings(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the settings form."""
        if user_input is not None:
            # The layout has its own form; saving this one must not drop it.
            layout = self.config_entry.options.get(CONF_LAYOUT)
            return self.async_create_entry(data=user_input | ({CONF_LAYOUT: layout} if layout else {}))
        return self.async_show_form(
            step_id="settings", data_schema=_settings_schema(self.hass, dict(self.config_entry.options))
        )

    async def async_step_layout(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Write the house layout: one block per place, one exit per line."""
        if user_input is not None:
            self._layout_text = str(user_input.get(CONF_LAYOUT, "")).strip()
            return await self.async_step_layout_check()
        current = self.config_entry.options.get(CONF_LAYOUT)
        return self.async_show_form(
            step_id="layout",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_LAYOUT, description={"suggested_value": current}): selector.TextSelector(
                        selector.TextSelectorConfig(multiline=True)
                    )
                }
            ),
        )

    async def async_step_layout_check(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Read the layout back before saving it, so a slip shows up here and not in a judgement."""
        if user_input is not None:
            options = {k: v for k, v in self.config_entry.options.items() if k != CONF_LAYOUT}
            return self.async_create_entry(
                data=options | ({CONF_LAYOUT: self._layout_text} if self._layout_text else {})
            )
        things = [(st.entity_id, st.name) for st in self.hass.states.async_all(("binary_sensor", "cover"))]
        plan = make_plan(read_layout(self._layout_text), things)
        layout = plan.layout

        def some(items: list[str]) -> str:
            return "; ".join(items) if items else "none"

        listening = [
            f"{camera} ({len(glass_at(layout, layout.seen_by(camera)))})"
            for camera in dict.fromkeys(layout.hears.values())
        ]

        return self.async_show_form(
            step_id="layout_check",
            data_schema=vol.Schema({}),
            description_placeholders={
                "places": str(len(layout.ways)),
                "outside": some(sorted(layout.outside)),
                "doors": str(len(layout.doors())),
                "matched": str(len(plan.entity_of)),
                "missing": some(plan.missing),
                "shared": some(plan.shared),
                "unread": some(layout.unread),
                "alone": some([place for place, exits in layout.ways.items() if not exits]),
                "listening": some(listening),
            },
        )

    async def async_step_guidance(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Edit standing guidance, one instruction per line.

        Guidance lives in House Watch's own storage (it also changes by chat),
        so saving here leaves the options untouched and needs no reload.
        """
        watcher = getattr(self.config_entry, "runtime_data", None)
        if watcher is None:
            return self.async_abort(reason="not_loaded")
        if user_input is not None:
            watcher.set_guidance(str(user_input.get("guidance", "")).splitlines())
            return self.async_create_entry(data=dict(self.config_entry.options))
        current = "\n".join(g["text"] for g in watcher.guidance)
        return self.async_show_form(
            step_id="guidance",
            data_schema=vol.Schema(
                {
                    vol.Optional("guidance", description={"suggested_value": current}): selector.TextSelector(
                        selector.TextSelectorConfig(multiline=True)
                    )
                }
            ),
        )

    async def async_step_notebook(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Read the notebook and strike notes from it: delete a line to strike that note.

        Each line starts with the note's number. A note whose number is no
        longer there is struck, and the model is told not to write it again. The
        wording can't be changed here: the notes are the model's own. Like guidance,
        the notebook lives in House Watch's own storage, so saving leaves
        the options untouched.
        """
        watcher = getattr(self.config_entry, "runtime_data", None)
        if watcher is None:
            return self.async_abort(reason="not_loaded")
        if user_input is not None:
            kept = set(re.findall(r"^\s*(n\d+)\b", str(user_input.get("notebook", "")), re.MULTILINE))
            watcher.keep_only_notes(kept)
            return self.async_create_entry(data=dict(self.config_entry.options))
        current = "\n".join(
            f"{note.id}: {note.text} [{'; '.join(note.subjects)}] (held on {note.held} days"
            + (f", went wrong on {note.against})" if note.against else ")")
            for note in watcher.notebook
        )
        return self.async_show_form(
            step_id="notebook",
            data_schema=vol.Schema(
                {
                    vol.Optional("notebook", description={"suggested_value": current}): selector.TextSelector(
                        selector.TextSelectorConfig(multiline=True)
                    )
                }
            ),
            description_placeholders={"count": str(len(watcher.notebook))},
        )


def _rule_schema(current: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required("name", default=current.get("name", "")): selector.TextSelector(),
            vol.Required(RULE_ENTITIES, default=current.get(RULE_ENTITIES, [])): selector.EntitySelector(
                selector.EntitySelectorConfig(multiple=True)
            ),
            vol.Required(RULE_STATES, default=current.get(RULE_STATES, "on")): selector.TextSelector(),
            vol.Required(RULE_FOR_MINUTES, default=current.get(RULE_FOR_MINUTES, 0)): selector.NumberSelector(
                selector.NumberSelectorConfig(min=0, max=1440, step=1, unit_of_measurement="min", mode="box")
            ),
            vol.Required(RULE_ONLY_DARK, default=current.get(RULE_ONLY_DARK, False)): selector.BooleanSelector(),
            vol.Required(RULE_PROFILES, default=current.get(RULE_PROFILES, list(PROFILES))): selector.SelectSelector(
                selector.SelectSelectorConfig(options=list(PROFILES), multiple=True, translation_key="profile")
            ),
            vol.Required(RULE_SEVERITY, default=current.get(RULE_SEVERITY, SEVERITY_ALERT)): selector.SelectSelector(
                selector.SelectSelectorConfig(options=[SEVERITY_ADVISE, SEVERITY_ALERT], translation_key="severity")
            ),
            vol.Required(RULE_REPEAT_MINUTES, default=current.get(RULE_REPEAT_MINUTES, 0)): selector.NumberSelector(
                selector.NumberSelectorConfig(min=0, max=1440, step=1, unit_of_measurement="min", mode="box")
            ),
            vol.Optional(
                RULE_MESSAGE, description={"suggested_value": current.get(RULE_MESSAGE)}
            ): selector.TextSelector(),
        }
    )


class AlwaysRuleFlow(ConfigSubentryFlow):
    """Add or edit an 'always tell me' rule."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Add a rule."""
        if user_input is not None:
            name = user_input.pop("name")
            return self.async_create_entry(title=name, data=user_input)
        return self.async_show_form(step_id="user", data_schema=_rule_schema({}))

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Edit a rule."""
        subentry = self._get_reconfigure_subentry()
        if user_input is not None:
            name = user_input.pop("name")
            return self.async_update_and_abort(self._get_entry(), subentry, title=name, data=user_input)
        current = dict(subentry.data) | {"name": subentry.title}
        return self.async_show_form(step_id="reconfigure", data_schema=_rule_schema(current))
