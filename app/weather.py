"""Current weather for a city, from the free Open-Meteo API (no key). Optional: on any problem
it returns None and suggestions simply skip the weather. Only fixed city centres are sent."""
import time

import httpx2

from . import rules

URL = "https://api.open-meteo.com/v1/forecast"
TIMEOUT_SECONDS = 2
CACHE_SECONDS = 30 * 60
CITY_POINTS = {"Bengaluru": (12.97, 77.59), "Chennai": (13.08, 80.27), "Delhi": (28.61, 77.21),
               "Hyderabad": (17.39, 78.49), "Mumbai": (19.08, 72.88), "Pune": (18.52, 73.86)}
_cache: dict[str, tuple[float, str | None]] = {}  # city -> (when fetched, "rain"/"cold"/"hot"/None)


async def _fetch(city: str) -> str | None:
    """Ask Open-Meteo. Raises on any network or format problem."""
    lat, lng = CITY_POINTS[city]
    params = {"latitude": lat, "longitude": lng, "current": "temperature_2m,precipitation,weather_code"}
    async with httpx2.AsyncClient(timeout=TIMEOUT_SECONDS) as http:
        response = await http.get(URL, params=params)
        response.raise_for_status()
        now = response.json()["current"]
    return rules.weather_kind(now["temperature_2m"], now["precipitation"], now["weather_code"])


async def condition(city: str) -> str | None:
    """"rain", "cold", "hot" or None. Kept for 30 minutes, failures too, so a slow or broken
    service costs at most one 2-second wait per city every half hour."""
    if city not in CITY_POINTS:
        return None
    hit = _cache.get(city)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    try:
        found = await _fetch(city)
    except Exception:  # weather is optional: skip it silently, whatever went wrong
        found = None
    _cache[city] = (time.time(), found)
    return found
