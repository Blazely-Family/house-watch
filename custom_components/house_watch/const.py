"""Constants for House Watch."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "house_watch"
NAME: Final = "House Watch"

# Config entry options
CONF_IGNORE_LABEL: Final = "ignore_label"
CONF_DARK_ENTITY: Final = "dark_entity"
CONF_PERSONS: Final = "persons"
CONF_ALARM_PANEL: Final = "alarm_panel"
CONF_WEATHER: Final = "weather"
CONF_RAIN_SENSOR: Final = "rain_sensor"
CONF_GUST_SENSOR: Final = "gust_sensor"
CONF_AI_TASK_ENTITY: Final = "ai_task_entity"
CONF_TTS_ENTITY: Final = "tts_entity"
CONF_SPEAKERS: Final = "speakers"
CONF_ANNOUNCE_SCRIPT: Final = "announce_script"
CONF_NOTIFY_SERVICES: Final = "notify_services"
CONF_HOUSE_NOTES: Final = "house_notes"
CONF_PERSONA: Final = "persona"
CONF_KNOWN_PLATES: Final = "known_plates"
CONF_QUIET_AREAS: Final = "quiet_areas"
CONF_CAMERAS: Final = "cameras"
CONF_TALKBACK_MESSAGE: Final = "talkback_message"
CONF_LOAD_SENSORS: Final = "load_sensors"
CONF_SUPPLY_SENSORS: Final = "supply_sensors"
CONF_VOLTAGE_SENSORS: Final = "voltage_sensors"
CONF_PLUG_SENSORS: Final = "plug_sensors"
CONF_SECOND_OPINION: Final = "second_opinion_entity"
CONF_LAYOUT: Final = "layout"

# What a meter picked in Configure is for (power/roles.py)
ROLE_LOAD: Final = "load"
ROLE_SUPPLY: Final = "supply"
ROLE_VOLTAGE: Final = "voltage"

DEFAULT_IGNORE_LABEL: Final = "house_watch_ignore"
DEFAULT_PERSONA: Final = (
    "A dry, good-humoured house assistant. Brief, plain English, a little "
    "wit for minor things, completely straight for anything that could be "
    "a security or safety problem. Family friendly."
)

# Subentry types
SUBENTRY_ALWAYS_RULE: Final = "always_rule"

# Always-tell-me rule fields
RULE_ENTITIES: Final = "entities"
RULE_STATES: Final = "states"
RULE_FOR_MINUTES: Final = "for_minutes"
RULE_ONLY_DARK: Final = "only_when_dark"
RULE_PROFILES: Final = "profiles"
RULE_SEVERITY: Final = "severity"
RULE_REPEAT_MINUTES: Final = "repeat_minutes"
RULE_MESSAGE: Final = "message"

# Profiles
PROFILE_AUTO: Final = "auto"
PROFILE_HOME: Final = "home"
PROFILE_NIGHT: Final = "night"
PROFILE_AWAY: Final = "away"
PROFILES: Final = [PROFILE_HOME, PROFILE_NIGHT, PROFILE_AWAY]

# Severities, lowest to highest
SEVERITY_IGNORE: Final = "ignore"
SEVERITY_LOG: Final = "log"
SEVERITY_ADVISE: Final = "advise"
SEVERITY_ALERT: Final = "alert"
SEVERITIES: Final = [SEVERITY_IGNORE, SEVERITY_LOG, SEVERITY_ADVISE, SEVERITY_ALERT]

# Tunables (number entities): key -> (default, min, max, step, unit)
TUNABLES: Final[dict[str, tuple[float, float, float, float, str | None]]] = {
    "evidence_window": (60, 5, 600, 5, "s"),
    "route_window": (300, 30, 1800, 30, "s"),
    "rarity_threshold": (0.05, 0.0, 1.0, 0.01, None),
    "review_interval": (5, 1, 60, 1, "min"),
    "cooldown": (30, 1, 720, 1, "min"),
    "speak_budget": (3, 0, 50, 1, None),
    "stale_after": (15, 5, 120, 5, "s"),
    "long_running_minutes": (10, 1, 240, 1, "min"),
    "relatives_disagree_minutes": (5, 1, 240, 1, "min"),
    "escalate_after": (3, 1, 30, 1, "min"),
    "windy_gust": (60, 20, 150, 5, "km/h"),
    "load_running_watts": (100, 5, 5000, 5, "W"),
    "unexplained_load_watts": (1500, 100, 20000, 100, "W"),
    "unexplained_load_minutes": (5, 1, 120, 1, "min"),
    "voltage_low": (216, 150, 240, 1, "V"),
    "voltage_high": (253, 230, 290, 1, "V"),
    "plug_rating_watts": (2400, 500, 5000, 100, "W"),
    "plug_near_rating_percent": (10, 1, 50, 1, "%"),
    "unusual_power_minutes": (3, 0, 60, 1, "min"),
    "second_opinion_seconds": (30, 5, 300, 5, "s"),
    "warm_up_seconds": (180, 30, 600, 10, "s"),
    "patrol_interval": (5, 1, 60, 1, "min"),
}

# Switches: key -> default
SWITCHES: Final[dict[str, bool]] = {
    "speak": False,
    "shadow_mode": True,
    "llm_triage": True,
    "situation_review": True,
    "vision": True,
    "talk_back": False,
    "second_opinion": True,
    "patrol": False,
}

# Storage
STORAGE_VERSION: Final = 1
MAX_RECORDS: Final = 300
MAX_PATROLS: Final = 200
BASELINE_DAYS: Final = 28
TIMELINE_SECONDS: Final = 2 * 60 * 60

# Mobile notification actions
ACTION_PREFIX: Final = "HOUSE_WATCH"

OPENING_DEVICE_CLASSES: Final = {"door", "garage_door", "window", "opening", "gate", "garage"}
PRESENCE_DEVICE_CLASSES: Final = {"motion", "occupancy", "presence"}

# Everything in these domains is watched; the baseline decides what is routine.
WATCHED_DOMAINS: Final = {
    "alarm_control_panel",
    "binary_sensor",
    "climate",
    "cover",
    "event",
    "fan",
    "light",
    "lock",
    "media_player",
    "person",
    "sensor",
    "siren",
    "switch",
    "valve",
    "water_heater",
}
# Domains never watched: our own entities, housekeeping, internals.
IGNORED_DOMAINS: Final = {
    "automation",
    "button",
    "conversation",
    "image",
    "number",
    "scene",
    "script",
    "select",
    "stt",
    "sun",
    "text",
    "time",
    "tts",
    "update",
    "wake_word",
    "zone",
}
# Numeric sensors judged by value against their hourly normal, not per tick.
NUMERIC_DEVICE_CLASSES: Final = {
    "temperature",
    "humidity",
    "power",
    "carbon_dioxide",
    "carbon_monoxide",
    "pm25",
    "pm10",
    "volatile_organic_compounds",
    "moisture",
    "water",
    "gas",
}

SIGNAL_UPDATE: Final = f"{DOMAIN}_update"
