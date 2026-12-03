from functools import partial
from unittest.mock import Mock

import httpx
import pytest

from echo_backend.tools import browser, weather


@pytest.mark.parametrize(
    ("url", "window", "args"),
    [
        ("", False, ["chrome://newtab/"]),
        ("example.org", True, ["--new-window", "https://example.org"]),
        ("https://arxiv.org/abs/2401.00001v2", False, ["https://arxiv.org/abs/2401.00001v2"]),
    ],
)
def test_chrome_launch(monkeypatch, url, window, args):
    launch = Mock()
    monkeypatch.setattr(browser.sys, "platform", "linux")
    monkeypatch.setattr(browser, "chrome_executable", lambda: "/fake/chrome")
    monkeypatch.setattr(browser.subprocess, "Popen", launch)
    browser.open_chrome(url, window)
    launch.assert_called_once_with(["/fake/chrome", *args])


@pytest.mark.parametrize(
    "url", ["file:///secret", "chrome://settings", "https://user:pass@example.org", "--incognito"]
)
def test_reject_non_web_targets(url):
    with pytest.raises(ValueError):
        browser.open_chrome(url)


@pytest.fixture
def requests(monkeypatch):
    from datetime import date

    seen = []
    place = {
        "name": "Québec",
        "admin1": "Quebec",
        "country_code": "CA",
        "latitude": 46.81228,
        "longitude": -71.21454,
        "timezone": "America/Toronto",
    }

    def fake(request):
        seen.append(request)
        params = request.url.params
        assert "Authorization" not in request.headers and "apikey" not in params
        if request.url.host == "ipwho.is":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "city": "Québec",
                    "country_code": "CA",
                    "latitude": place["latitude"],
                    "longitude": place["longitude"],
                    "timezone": {"id": place["timezone"]},
                },
            )
        if request.url.host == "geocoding-api.open-meteo.com":
            assert request.url.path == "/v1/search"
            if params["name"] == "Missing":
                return httpx.Response(200, json={})
            assert params["name"] == "Quebec" and params["countryCode"] == "CA"
            return httpx.Response(200, json={"results": [place]})
        assert request.url.host == "api.open-meteo.com" and request.url.path == "/v1/forecast"
        assert params["latitude"] == "46.81228" and params["longitude"] == "-71.21454"
        data = {"timezone": place["timezone"]}
        values = {
            "temperature_2m": 2,
            "weather_code": 3,
            "wind_speed_10m": 22,
            "wind_direction_10m": 315,
            "wind_gusts_10m": 29,
            "precipitation_probability": 40,
            "temperature_2m_min": 1,
            "temperature_2m_max": 5,
            "wind_speed_10m_max": 27,
            "wind_direction_10m_dominant": 270,
            "wind_gusts_10m_max": 32,
            "precipitation_probability_max": 48,
        }
        for kind in ("current", "hourly", "daily"):
            if kind not in params:
                continue
            fields = params[kind].split(",")
            metric = params["temperature_unit"] == "celsius"
            assert params["wind_speed_unit"] == ("kmh" if metric else "mph")
            units = {}
            for field in fields:
                if field.startswith("wind_direction"):
                    units[field] = "°"
                elif field.startswith("wind_"):
                    units[field] = "km/h" if metric else "mp/h"
                elif field.startswith("temperature"):
                    units[field] = "°C" if metric else "°F"
                else:
                    units[field] = "%"
            data[kind + "_units"] = units
            if kind == "current":
                data[kind] = {"time": "2026-12-02T12:15", **{f: values[f] for f in fields}}
                continue
            day = date.fromisoformat(params["start_date"])
            times = (
                [day.isoformat()]
                if kind == "daily"
                else [f"{day}T{hour:02d}:00" for hour in range(24)]
            )
            data[kind] = {"time": times, **{f: [values[f]] * len(times) for f in fields}}
        return httpx.Response(200, json=data)

    monkeypatch.setattr(
        httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(fake))
    )
    return seen


@pytest.mark.parametrize(
    "location", ["Quebec City", "Québec City, QC, Canada", "Ville de Québec", "Québec, Québec, CA"]
)
async def test_quebec_forecast(location, requests):
    result = await weather.weather_forecast(location, "tomorrow")
    assert "Québec" in result and "America/Toronto" in result
    assert "1 °C to 5 °C" in result and "max wind 27 km/h, prevailing from W (270°)" in result
    assert "gusts 32 km/h" in result and "48%" in result
    assert "12:00: Overcast" in result and "21:00: Overcast" in result
    assert len(requests) == 2


async def test_current_location_default(requests):
    result = await weather.weather_forecast()
    assert "approximate IP location" in result and "wind 22 km/h from NW (315°)" in result
    assert len(requests) == 2


async def test_quebec_hourly_period(requests):
    result = await weather.weather_forecast("Quebec City", "tomorrowT01:00", "tomorrowT03:00")
    assert result.count("wind 22 km/h from NW (315°)") == 3
    assert "04:00" not in result and "02:00" in result and "40%" in result


async def test_coordinate_forecast_uses_destination_timezone_and_imperial_units(requests):
    result = await weather.weather_forecast("46.81228,-71.21454", "tomorrow", units="fahrenheit")
    assert all(r.url.host == "api.open-meteo.com" for r in requests)
    assert "America/Toronto" in result and "1 °F to 5 °F" in result and "32 mph" in result


async def test_forecast_horizon(requests):
    with pytest.raises(ValueError, match="16 days"):
        await weather.weather_forecast("Quebec City", "2099-01-01")
    assert len(requests) == 1


async def test_unknown_city(requests):
    with pytest.raises(ValueError, match="No matching location"):
        await weather.weather_forecast("Missing")
    assert len(requests) == 1


def test_null_wind_and_calm_are_distinct():
    units = {"temperature_2m": "°C", "wind_speed_10m": "km/h", "wind_gusts_10m": "km/h"}
    row = {
        "weather_code": 0,
        "temperature_2m": 0,
        "wind_speed_10m": 0,
        "wind_direction_10m": None,
        "wind_gusts_10m": None,
    }
    result = weather.describe(row, units)
    assert "0 °C" in result and "wind 0 km/h" in result and "gusts unavailable" in result
    assert "from N " not in result


async def test_forecast_limit_uses_cached_backup_and_respects_retry_after(monkeypatch):
    from datetime import UTC, datetime

    seen = []

    def respond(request):
        seen.append(request.url.host)
        if str(request.url).startswith(weather.FORECAST):
            return httpx.Response(429, headers={"Retry-After": "3600"})
        assert str(request.url).startswith(weather.MET_FORECAST)
        assert "EchoHUD" in request.headers["User-Agent"]
        sample = {
            "time": datetime.now(UTC).isoformat(),
            "data": {
                "instant": {
                    "details": {"air_temperature": 4, "wind_speed": 10, "wind_from_direction": 270}
                },
                "next_1_hours": {"summary": {"symbol_code": "cloudy"}},
            },
        }
        return httpx.Response(200, json={"properties": {"timeseries": [sample]}})

    monkeypatch.setattr(weather, "_forecast_retry_at", 0)
    monkeypatch.setattr(weather, "_met_cache", {})
    monkeypatch.setattr(
        httpx, "AsyncClient", partial(httpx.AsyncClient, transport=httpx.MockTransport(respond))
    )
    first = await weather.weather_forecast("46.81,-71.21")
    second = await weather.weather_forecast("46.81,-71.21", units="fahrenheit")
    assert "MET Norway" in first and "36.0 km/h from W" in first
    assert "22.4 mph from W" in second and "39.2 °F" in second
    assert seen == ["api.open-meteo.com", "api.met.no"]
