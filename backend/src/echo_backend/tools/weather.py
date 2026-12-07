"""Worldwide forecasts from Open-Meteo, with MET Norway coverage during rate limits."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from email.utils import parsedate_to_datetime
from time import monotonic
from typing import Any, Literal
from zoneinfo import ZoneInfo

import httpx
from babel import Locale

GEOCODING = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST = "https://api.open-meteo.com/v1/forecast"
MET_FORECAST = "https://api.met.no/weatherapi/locationforecast/2.0/complete"
_forecast_retry_at = 0.0


def header_delay(value: str, default: float) -> float:
    try:
        expires = parsedate_to_datetime(value)
        return max(0.0, (expires - datetime.now(UTC)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return default


def retry_delay(response: httpx.Response) -> float:
    value = response.headers.get("retry-after", "")
    if value.isascii() and value.isdecimal() and len(value) < 12:
        return int(value)
    return header_delay(value, 300)


@dataclass(frozen=True)
class CachedForecast:
    until: float
    modified: str
    series: list[dict[str, Any]]


_met_cache: dict[tuple[str, str], CachedForecast] = {}


async def met_series(client: httpx.AsyncClient, place: "Place") -> list[dict[str, Any]]:
    key = (f"{place.latitude:.4f}", f"{place.longitude:.4f}")
    cached = _met_cache.get(key)
    if cached and cached.until > monotonic():
        return cached.series
    headers = {"User-Agent": "EchoHUD/0.1 (https://github.com/clamarche50/EchoHUD)"}
    if cached and cached.modified:
        headers["If-Modified-Since"] = cached.modified
    response = await client.get(
        MET_FORECAST, params={"lat": key[0], "lon": key[1]}, headers=headers, follow_redirects=True
    )
    if response.status_code == 304 and cached:
        points = cached.series
    else:
        response.raise_for_status()
        points = response.json()["properties"]["timeseries"]
    until = monotonic() + header_delay(response.headers.get("expires", ""), 900)
    if len(_met_cache) >= 32 and key not in _met_cache:
        del _met_cache[min(_met_cache, key=lambda k: _met_cache[k].until)]
    modified = response.headers.get("last-modified", cached.modified if cached else "")
    _met_cache[key] = CachedForecast(until, modified, points)
    return points


async def met_forecast(
    client: httpx.AsyncClient, place: "Place", start: str, end: str, units: str
) -> str:
    current = start in ("", "now") and end in ("", "now")
    if not place.timezone and not current:
        raise ValueError("Please specify a city so the backup forecast can use local times.")
    zone = ZoneInfo(place.timezone or "UTC")
    now = datetime.now(zone).replace(tzinfo=None)
    first = boundary(start or "now", now, end=False)
    last = boundary(end or start or "now", now, end=True)
    if last < first or first.date() < now.date():
        raise ValueError("Choose a period beginning today or later, with end after start.")
    points = await met_series(client, place)
    timed = [
        (datetime.fromisoformat(p["time"]).astimezone(zone).replace(tzinfo=None), p["data"])
        for p in points
    ]
    if not timed:
        raise ValueError("MET Norway has no forecast for this location.")
    if current:
        chosen = [min(timed, key=lambda item: abs(item[0] - now))]
    else:
        if last.date() > timed[-1][0].date():
            raise ValueError(f"The backup forecast is available through {timed[-1][0]:%Y-%m-%d}.")
        chosen = [
            (t, d)
            for t, d in timed
            if first.replace(minute=0, second=0, microsecond=0) <= t <= last
        ]
    if not chosen:
        raise ValueError("No forecast samples are available for the requested hours.")
    rows = [f"{place.label} ({zone}, MET Norway forecast)"]
    metric = units == "celsius"
    for stamp, data in chosen:
        details = data["instant"]["details"]
        period = data.get("next_1_hours") or data.get("next_6_hours") or {}
        condition = period.get("summary", {}).get("symbol_code", "").split("_")[0]
        temp = details["air_temperature"]
        speed = details["wind_speed"] * (3.6 if metric else 2.23694)
        wind_unit = "km/h" if metric else "mph"
        parts = [
            condition or "conditions unavailable",
            f"{temp if metric else temp * 1.8 + 32:.1f} °{'C' if metric else 'F'}",
            f"wind {speed:.1f} {wind_unit} from {direction(details.get('wind_from_direction'))}",
        ]
        if (gust := details.get("wind_speed_of_gust")) is not None:
            parts.append(f"gusts {gust * (3.6 if metric else 2.23694):.1f} {wind_unit}")
        if (chance := period.get("details", {}).get("probability_of_precipitation")) is not None:
            parts.append(f"precipitation chance {chance:g}%")
        rows.append(f"{stamp:%Y-%m-%d %H:%M}: " + ", ".join(parts))
    return "\n".join(rows)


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
    country_code: str = ""
    region: str = ""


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
            geo["country_code"],
            geo.get("region") or "",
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
    return Place(
        label,
        place["latitude"],
        place["longitude"],
        place.get("timezone"),
        place.get("country_code") or "",
        region or "",
    )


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
            global _forecast_retry_at
            if monotonic() >= _forecast_retry_at:
                try:
                    return await primary_forecast(client, place, start, end, units)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code != 429:
                        raise
                    _forecast_retry_at = monotonic() + retry_delay(exc.response)
            return await met_forecast(client, place, start, end, units)
    except httpx.HTTPStatusError as exc:
        host = exc.request.url.host
        if exc.response.status_code == 429:
            if host == "ipwho.is":
                raise ValueError(
                    "Automatic location is rate-limited. Please specify a city."
                ) from exc
            if host == "geocoding-api.open-meteo.com":
                raise ValueError("City lookup is rate-limited. Try latitude,longitude.") from exc
            raise ValueError("Both forecast providers are rate-limited. Try again later.") from exc
        raise ValueError(f"{host} returned HTTP {exc.response.status_code}.") from exc
    except (httpx.RequestError, KeyError, IndexError, TypeError) as exc:
        raise ValueError(
            "Weather or location data unavailable. Try again or specify coordinates."
        ) from exc


async def primary_forecast(
    client: httpx.AsyncClient, place: Place, start: str, end: str, units: str
) -> str:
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
        return f"{place.label} ({data['timezone']}, Open-Meteo) at {obs['time']}: " + describe(
            obs, data["current_units"]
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
    daily = all(re.fullmatch(r"today|tomorrow|\d{4}-\d{2}-\d{2}", s) for s in (start, end or start))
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
                    rows.append(f"  {clock}: " + describe(hours[stamp], data["hourly_units"]))
    else:
        begin = first.replace(minute=0, second=0, microsecond=0)
        for stamp, hour in hours.items():
            if begin <= datetime.fromisoformat(stamp) <= last:
                rows.append(f"{stamp}: " + describe(hour, data["hourly_units"]))
    if len(rows) == 1:
        raise ValueError("No forecast available for the requested hours.")
    return "\n".join(rows)
