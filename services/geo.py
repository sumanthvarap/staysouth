"""Place lookup through Nominatim (OpenStreetMap).

Used by the search box to suggest real towns, and to turn a typed place into
a map position. Nominatim is free and keyless but asks for a contact
User-Agent and at most one request a second, so every answer is cached and
failures are swallowed: the search box simply shows no suggestions.
"""
import json
import urllib.parse
import urllib.request

from . import cache

API_URL = "https://nominatim.openstreetmap.org/search"
CACHE_TTL = 7 * 24 * 60 * 60
USER_AGENT = "StaySouth/1.0 (student portfolio project)"


def search(db, query, limit=5):
    query = (query or "").strip()
    if len(query) < 3:
        return []

    key = "geo:{}:{}".format(query.lower(), limit)
    cached = cache.get(db, key, CACHE_TTL)
    if cached is not None:
        return cached

    params = {
        "q": query + ", India",
        "format": "jsonv2",
        "limit": limit,
        "addressdetails": 1,
    }
    url = API_URL + "?" + urllib.parse.urlencode(params)
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        raw = json.load(urllib.request.urlopen(request, timeout=8))
    except Exception:
        return []

    results = []
    for item in raw:
        address = item.get("address", {})
        name = item.get("name") or address.get("village") or address.get("town") or item.get("display_name", "")
        state = address.get("state", "")
        results.append({
            "name": name,
            "state": state,
            "label": item.get("display_name", ""),
            "lat": float(item["lat"]),
            "lon": float(item["lon"]),
        })
    cache.put(db, key, results)
    return results
