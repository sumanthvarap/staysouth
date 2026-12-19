"""Daily forecast for a stay, from Open-Meteo.

Open-Meteo is free and needs no API key. Forecasts only exist about 16 days
ahead, so a stay further out returns a friendly "not yet" instead of an
error, and any network problem does the same.
"""
import json
import urllib.parse
import urllib.request
from datetime import date, timedelta

from . import cache

API_URL = "https://api.open-meteo.com/v1/forecast"
FORECAST_DAYS = 16
CACHE_TTL = 30 * 60

# WMO weather codes, grouped into something a traveller can read.
WEATHER_CODES = {
    0: ("Clear", "clear"),
    1: ("Mostly clear", "clear"),
    2: ("Partly cloudy", "cloud"),
    3: ("Overcast", "cloud"),
    45: ("Fog", "fog"),
    48: ("Freezing fog", "fog"),
    51: ("Light drizzle", "rain"),
    53: ("Drizzle", "rain"),
    55: ("Heavy drizzle", "rain"),
    56: ("Freezing drizzle", "rain"),
    57: ("Freezing drizzle", "rain"),
    61: ("Light rain", "rain"),
    63: ("Rain", "rain"),
    65: ("Heavy rain", "rain"),
    66: ("Freezing rain", "rain"),
    67: ("Freezing rain", "rain"),
    71: ("Light snow", "snow"),
    73: ("Snow", "snow"),
    75: ("Heavy snow", "snow"),
    77: ("Snow grains", "snow"),
    80: ("Rain showers", "rain"),
    81: ("Rain showers", "rain"),
    82: ("Heavy showers", "rain"),
    85: ("Snow showers", "snow"),
    86: ("Snow showers", "snow"),
    95: ("Thunderstorm", "storm"),
    96: ("Thunderstorm with hail", "storm"),
    99: ("Thunderstorm with hail", "storm"),
}


def describe(code):
    label, icon = WEATHER_CODES.get(code, ("Mixed", "cloud"))
    return {"label": label, "icon": icon}


def for_stay(db, lat, lon, check_in, check_out):
    """Forecast for the nights of a stay, or a reason it is not available."""
    if lat is None or lon is None:
        return {"available": False, "reason": "This stay has no map coordinates yet."}

    today = date.today()
    last_day = today + timedelta(days=FORECAST_DAYS - 1)
    if check_in > last_day:
        return {
            "available": False,
            "reason": "The forecast opens {} days before a date. Check back closer to the stay.".format(
                FORECAST_DAYS
            ),
        }

    start = max(check_in, today)
    end = min(check_out - timedelta(days=1), last_day)
    if end < start:
        return {"available": False, "reason": "No forecast days in this range."}

    key = "weather:{:.3f}:{:.3f}:{}:{}".format(lat, lon, start, end)
    cached = cache.get(db, key, CACHE_TTL)
    if cached is not None:
        return cached

    params = {
        "latitude": lat,
        "longitude": lon,
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum",
        "timezone": "Asia/Kolkata",
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
    }
    url = API_URL + "?" + urllib.parse.urlencode(params)
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "StaySouth/1.0"})
        payload = json.load(urllib.request.urlopen(request, timeout=8))
        daily = payload["daily"]
        days = []
        for i, day in enumerate(daily["time"]):
            days.append({
                "date": day,
                "max": round(daily["temperature_2m_max"][i]),
                "min": round(daily["temperature_2m_min"][i]),
                "rain_mm": daily["precipitation_sum"][i],
                **describe(daily["weather_code"][i]),
            })
        result = {"available": True, "days": days, "source": "Open-Meteo"}
    except Exception:
        # Never break the page because a third-party service is down.
        return {"available": False, "reason": "Weather service could not be reached."}

    cache.put(db, key, result)
    return result
