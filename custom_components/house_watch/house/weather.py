"""Read the weather from the configured weather entity and sensors.

In:  the House view (options and states).
Out: short phrases, or None.

* rain_now:      "raining 2.1 mm/h" (rain-rate sensor) or the forecast word when it's wet.
* gust_kmh:      the current wind gust in km/h, whatever unit the source uses.
* wet_or_windy:  the weather, only when it's the kind that makes an open door matter.
* summary:       the weather in a few words, for every prompt.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN

from ..const import CONF_GUST_SENSOR, CONF_RAIN_SENSOR, CONF_WEATHER

if TYPE_CHECKING:
    from .view import House

WET_CONDITIONS = {"rainy", "pouring", "lightning-rainy", "hail", "snowy", "snowy-rainy"}
KMH_PER = {"km/h": 1.0, "mph": 1.609, "m/s": 3.6, "kn": 1.852, "ft/s": 1.097}


def rain_now(house: House) -> str | None:
    """'raining 2.1 mm/h' when it is raining now, else None."""
    if house.options.get(CONF_RAIN_SENSOR):
        rate = house.number(house.options.get(CONF_RAIN_SENSOR))
        return f"raining {rate[0]:g} {rate[1]}".strip() if rate and rate[0] > 0 else None
    st = house.hass.states.get(house.options.get(CONF_WEATHER) or "")
    return st.state.replace("-", " ") if st is not None and st.state in WET_CONDITIONS else None


def gust_kmh(house: House) -> float | None:
    """Current gust in km/h, from the gust sensor or else the weather entity."""
    gust = house.number(house.options.get(CONF_GUST_SENSOR))
    if gust is None:
        st = house.hass.states.get(house.options.get(CONF_WEATHER) or "")
        value = st.attributes.get("wind_gust_speed") if st is not None else None
        if not isinstance(value, (int, float)):
            return None
        gust = (float(value), str(st.attributes.get("wind_speed_unit") or ""))
    return gust[0] * KMH_PER.get(gust[1], 1.0)


def wet_or_windy(house: House) -> str | None:
    """The weather, when it's raining or gusting past the Windy gust setting."""
    parts = []
    rain = rain_now(house)
    if rain:
        parts.append(rain)
    gust = gust_kmh(house)
    if gust is not None and gust >= house.settings.tunables["windy_gust"]:
        parts.append(f"gusts {gust:.0f} km/h")
    return ", ".join(parts) or None


def summary(house: House) -> str | None:
    """Current weather in a few words, for prompts."""
    parts = []
    st = house.hass.states.get(house.options.get(CONF_WEATHER) or "")
    if st is not None and st.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        parts.append(f"forecast {st.state.replace('-', ' ')}")
        if st.attributes.get("temperature") is not None:
            parts.append(f"{st.attributes['temperature']}{st.attributes.get('temperature_unit', '')}")
    if house.options.get(CONF_RAIN_SENSOR):
        parts.append(rain_now(house) or "not raining now")
    gust = gust_kmh(house)
    if gust is not None:
        parts.append(f"gusts {gust:.0f} km/h")
    return ", ".join(parts) or None
