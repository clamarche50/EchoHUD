"""Worldwide current conditions and forecasts from Open-Meteo."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

import httpx
from babel import Locale

GEOCODING = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST = "https://api.open-meteo.com/v1/forecast"
CONDITIONS = "weather_code,temperature_2m,wind_speed_10m,wind_direction_10m,wind_gusts_10m"
HOURLY = CONDITIONS + ",precipitation_probability"
DAILY = (
    "weather_code,temperature_2m_min,temperature_2m_max,precipitation_probability_max,"
    "wind_speed_10m_max,wind_direction_10m_dominant,wind_gusts_10m_max"
)
COMPASS = [
    "N",
    "NNE",
    "NE",
    "ENE",
    "E",
    "ESE",
    "SE",
    "SSE",
    "S",
    "SSW",
    "SW",
    "WSW",
    "W",
    "WNW",
    "NW",
    "NNW",
]
WMO = {
    0: "Clear",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    56: "Light freezing drizzle",
    57: "Dense freezing drizzle",
    61: "Light rain",
    63: "Moderate rain",
    65: "Heavy rain",
    66: "Light freezing rain",
    67: "Heavy freezing rain",
    71: "Light snow",
    73: "Moderate snow",
    75: "Heavy snow",
    77: "Snow grains",
    80: "Light rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    85: "Light snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with light hail",
    99: "Thunderstorm with heavy hail",
}


@dataclass(frozen=True)
class Place:
    label: str
    latitude: float
    longitude: float
    timezone: str | None = None


def folded(name: str) -> str:
    return "".join(
        c
        for c in unicodedata.normalize("NFD", name.strip().casefold())
        if not unicodedata.combining(c)
    )


async def get(client: httpx.AsyncClient, url: str, **params: str) -> dict[str, Any]:
    response = await client.get(url, params=params)
    response.raise_for_status()
    payload: dict[str, Any] = response.json()
    return payload


async def locate(client: httpx.AsyncClient, location: str) -> Place:
    if not location.strip():
        geo = await get(client, "https://ipwho.is/")
        if geo.get("success") is not True:
            raise ValueError("Current location unavailable. Please specify a city.")
        return Place(
            f"{geo['city']}, {geo['country_code']} (approximate IP location)",
            geo["latitude"],
            geo["longitude"],
            geo.get("timezone", {}).get("id"),
        )
    parts = [part.strip() for part in location.split(",") if part.strip()]
    if len(parts) == 2:
        try:
            lat, lon = map(float, parts)
        except ValueError:
            pass
        else:
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError("Invalid latitude or longitude.")
            return Place(f"{lat:g}, {lon:g}", lat, lon)
    if not parts or len(parts) > 3:
        raise ValueError(
            "Provide a city, optionally followed by region and country, or coordinates."
        )

    city, *qualifiers = parts
    params = {"count": "1", "language": "en"}
    if folded(city) in {"quebec city", "ville de quebec", "quebec ville", "quebec"} and all(
        folded(q) in {"ca", "canada", "qc", "quebec"} for q in qualifiers
    ):
        city, qualifiers = "Quebec", []
        params["countryCode"] = "CA"
    elif len(qualifiers) == 2:
        country = folded(qualifiers.pop())
        for code, name in Locale("en").territories.items():
            if len(code) == 2 and country in (folded(name), code.lower()):
                params["countryCode"] = code
                break
        else:
            raise ValueError(f"Unknown country in {location}. Try its two-letter code.")
    matches = await get(client, GEOCODING, name=", ".join([city, *qualifiers]), **params)
    if not matches.get("results"):
        raise ValueError(
            f"No matching location for {location}. Try a city and country or coordinates."
        )
    place = matches["results"][0]
    labels = [place["name"]]
    region = place.get("admin1")
    if region and folded(region) != folded(place["name"]):
        labels.append(region)
    if country_name := place.get("country") or place.get("country_code"):
        labels.append(country_name)
    label = ", ".join(labels)
    return Place(label, place["latitude"], place["longitude"], place.get("timezone"))


def boundary(value: str, now: datetime, *, end: bool) -> datetime:
    if value == "now":
        return now
    if match := re.fullmatch(r"\+(\d{1,3})([hd])", value):
        count = int(match[1])
        return now + (timedelta(hours=count) if match[2] == "h" else timedelta(days=count))
    day, _, clock = value.partition("T")
    if day in ("today", "tomorrow"):
        day = (now.date() + timedelta(days=day == "tomorrow")).isoformat()
    stamp = datetime.fromisoformat(day + ("T" + clock if clock else ""))
    if stamp.tzinfo is not None:
        raise ValueError("Use local times at the requested location.")
    if not clock and end:
        return datetime.combine(stamp.date(), time(23, 59))
    return stamp


def reading(value: float | None, unit: str) -> str:
    if value is None:
        return "unavailable"
    if unit == "%":
        return f"{value:g}%"
    return f"{value:g} {'mph' if unit == 'mp/h' else unit}"


def direction(degrees: float | None) -> str:
    if degrees is None:
        return "unavailable"
    point = COMPASS[int((degrees + 11.25) // 22.5) % 16]
    return f"{point} ({degrees:g}°)"


def describe(row: dict[str, Any], units: dict[str, str], *, daily: bool = False) -> str:
    conditions = WMO.get(row["weather_code"], "Conditions unavailable")
    if daily:
        low = reading(row["temperature_2m_min"], units["temperature_2m_min"])
        high = reading(row["temperature_2m_max"], units["temperature_2m_max"])
        temp = f"{low} to {high}"
        speed, bearing, gust = (
            "wind_speed_10m_max",
            "wind_direction_10m_dominant",
            "wind_gusts_10m_max",
        )
        wind = (
            f"max wind {reading(row[speed], units[speed])}, "
            f"prevailing from {direction(row[bearing])}"
        )
        chance = "precipitation_probability_max"
    else:
        temp = reading(row["temperature_2m"], units["temperature_2m"])
        speed, gust = "wind_speed_10m", "wind_gusts_10m"
        wind = (
            f"wind {reading(row[speed], units[speed])} from {direction(row['wind_direction_10m'])}"
        )
        chance = "precipitation_probability"
    parts = [conditions, temp, wind, f"gusts {reading(row[gust], units[gust])}"]
    if chance in row:
        parts.append(f"precipitation chance {reading(row[chance], '%')}")
    return ", ".join(parts)


def series(data: dict[str, Any], fields: str) -> dict[str, dict[str, Any]]:
    names = fields.split(",")
    return {
        stamp: dict(zip(names, values, strict=True))
        for stamp, *values in zip(data["time"], *(data[name] for name in names), strict=True)
    }


async def weather_forecast(
    location: str = "",
    start: str = "",
    end: str = "",
    units: Literal["celsius", "fahrenheit"] = "celsius",
) -> str:
    """Get current or forecast conditions, temperature, wind speed/direction, gusts and rain chance.
    Specify city, city and region/country, or latitude,longitude. Omit location for IP location.
    Omit times for current conditions. Use inclusive destination-local ISO dates or date-times,
    today/tomorrow (optional THH:MM), now, or offsets like +6h. A date alone selects that day.
    Forecasts cover up to 16 days including today.
    """
    try:
        async with httpx.AsyncClient(timeout=12) as client:
            place = await locate(client, location)
            params = {
                "latitude": str(place.latitude),
                "longitude": str(place.longitude),
                "timezone": place.timezone or "auto",
                "temperature_unit": units,
                "wind_speed_unit": "kmh" if units == "celsius" else "mph",
            }
            if start in ("", "now") and end in ("", "now"):
                data = await get(client, FORECAST, current=CONDITIONS, **params)
                obs = data["current"]
                return (
                    f"{place.label} ({data['timezone']}, Open-Meteo) at {obs['time']}: "
                    + describe(obs, data["current_units"])
                )
            zone = place.timezone
            if not zone:
                metadata = await get(
                    client, FORECAST, forecast_days="1", current="temperature_2m", **params
                )
                zone = metadata["timezone"]
            now = datetime.now(ZoneInfo(str(zone))).replace(tzinfo=None)
            first = boundary(start or "now", now, end=False)
            last = boundary(end or start, now, end=True)
            if last < first or first.date() < now.date():
                raise ValueError("Choose a period beginning today or later, with end after start.")
            if (last.date() - now.date()).days >= 16:
                raise ValueError("Open-Meteo forecasts cover 16 days including today.")
            daily = all(
                re.fullmatch(r"today|tomorrow|\d{4}-\d{2}-\d{2}", s) for s in (start, end or start)
            )
            if daily:
                params["daily"] = DAILY
            data = await get(
                client,
                FORECAST,
                hourly=HOURLY,
                start_date=first.date().isoformat(),
                end_date=last.date().isoformat(),
                **params,
            )
            rows = [f"{place.label} ({data['timezone']}, Open-Meteo)"]
            hours = series(data["hourly"], HOURLY)
            if daily:
                days = series(data["daily"], DAILY)
                for offset in range((last.date() - first.date()).days + 1):
                    day = (first.date() + timedelta(days=offset)).isoformat()
                    rows.append(f"{day}: " + describe(days[day], data["daily_units"], daily=True))
                    for clock in ("12:00", "21:00"):
                        stamp = f"{day}T{clock}"
                        if stamp in hours:
                            rows.append(
                                f"  {clock}: " + describe(hours[stamp], data["hourly_units"])
                            )
            else:
                begin = first.replace(minute=0, second=0, microsecond=0)
                for stamp, hour in hours.items():
                    if begin <= datetime.fromisoformat(stamp) <= last:
                        rows.append(f"{stamp}: " + describe(hour, data["hourly_units"]))
            if len(rows) == 1:
                raise ValueError("No forecast available for the requested hours.")
            return "\n".join(rows)
    except httpx.HTTPStatusError as exc:
        raise ValueError(f"Weather service returned HTTP {exc.response.status_code}.") from exc
    except (httpx.RequestError, KeyError, IndexError, TypeError) as exc:
        raise ValueError(
            "Weather or location data unavailable. Try again or specify coordinates."
        ) from exc
