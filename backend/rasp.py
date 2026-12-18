import hashlib
import json
from datetime import datetime
import ssl
from functools import lru_cache
from urllib.parse import urlencode
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener

from backend.gigachat_client import setting


API = "https://api.rasp.yandex-net.ru/v3.0"


def configured():
    return bool(setting("YANDEX_RASP_API_KEY"))


def request_json(path, parameters):
    url = f"{API}/{path}/?{urlencode(parameters)}"
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context()))
    request = Request(url, headers={"Accept": "application/json", "Authorization": setting("YANDEX_RASP_API_KEY")})
    with opener.open(request, timeout=8) as response:
        return json.load(response)


def city_code(place):
    result = request_json("nearest_settlement", {"lat": place["latitude"], "lng": place["longitude"], "distance": 20, "lang": "ru_RU", "format": "json"})
    if result.get("type") != "settlement" or not result.get("code"):
        return None
    return result["code"]


@lru_cache(maxsize=2048)
def has_airport(latitude, longitude):
    result = request_json("nearest_stations", {"lat": latitude, "lng": longitude, "distance": 30, "station_types": "airport", "transport_types": "plane", "limit": 1, "lang": "ru_RU", "format": "json"})
    return bool(result.get("stations"))


@lru_cache(maxsize=256)
def airport_coordinates(title, latitude, longitude):
    result = request_json("nearest_stations", {"lat": latitude, "lng": longitude, "distance": 50, "station_types": "airport", "transport_types": "plane", "limit": 100, "lang": "ru_RU", "format": "json"})
    for station in result.get("stations", []):
        if station.get("title", "").casefold().strip() == title.casefold().strip():
            lat, lon = station.get("lat"), station.get("lng")
            if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
                return {"latitude": lat, "longitude": lon}
    return None


def _segments(origin, destination, departure_date, transfers):
    origin_code, destination_code = city_code(origin), city_code(destination)
    if not origin_code or not destination_code:
        return []
    result = request_json("search", {"from": origin_code, "to": destination_code, "date": departure_date.isoformat(),
                                     "transport_types": "plane", "transfers": "true" if transfers else "false",
                                     "limit": 100, "format": "json", "lang": "ru_RU"})
    segments = result.get("segments")
    if not isinstance(segments, list):
        raise ValueError("Invalid schedule response")
    return segments


def _title(value):
    title = value.get("title") if isinstance(value, dict) else None
    return title if isinstance(title, str) else ""


def _flight(item):
    thread = item.get("thread") if isinstance(item.get("thread"), dict) else {}
    return {"number": thread.get("number"), "departure": item.get("departure"), "arrival": item.get("arrival"),
            "carrier": _title(thread.get("carrier")),
            "origin_airport": _title(item.get("from")),
            "destination_airport": _title(item.get("to"))}


def _direct(segments):
    return [_flight(s) for s in segments if isinstance(s, dict) and not s.get("has_transfers")
            and isinstance(s.get("thread"), dict) and isinstance(s["thread"].get("number"), str)
            and s["thread"]["number"] and s.get("departure")]


def _connection(segment, day):
    if not segment.get("has_transfers"):
        return None
    legs, waits = [], []
    previous_end = None
    for detail in segment.get("details") or []:
        if not isinstance(detail, dict):
            return None
        thread = detail.get("thread") or {}
        if not isinstance(thread, dict):
            return None
        # A transfer/wait record has no scheduled vehicle; never discard an actual non-air leg.
        if not thread and (detail.get("is_transfer") or detail.get("transfer")):
            continue
        if thread.get("transport_type") != "plane":
            return None
        leg = _flight(detail)
        if not all(leg[k] and isinstance(leg[k], str) for k in ("number","origin_airport","destination_airport","departure","arrival")):
            return None
        try:
            start, end = datetime.fromisoformat(leg["departure"]), datetime.fromisoformat(leg["arrival"])
            if start.utcoffset() is None or end.utcoffset() is None or start >= end:
                return None
            leg["departure"], leg["arrival"] = start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds")
            if previous_end is None and start.date() != day:
                return None
            if previous_end is not None:
                if start <= previous_end:
                    return None
                waits.append(int((start - previous_end).total_seconds() // 60))
        except (ValueError, TypeError, OverflowError):
            return None
        previous_end = end
        legs.append(leg)
    if len(legs) < 2:
        return None
    key = [(leg["number"], leg["origin_airport"], leg["destination_airport"], leg["departure"], leg["arrival"]) for leg in legs]
    return {"connection_id": hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest(),
            "departure": legs[0]["departure"], "arrival": legs[-1]["arrival"], "legs": legs,
            "transfers": [leg["destination_airport"] for leg in legs[:-1]], "layovers_minutes": waits}


def _connections(segments, day):
    routes = {}
    for segment in segments:
        connection = _connection(segment, day) if isinstance(segment, dict) else None
        if connection:
            routes.setdefault(connection["connection_id"], connection)
    return list(routes.values())


def search(origin, destination, departure_date):
    return _direct(_segments(origin, destination, departure_date, False))


def search_connections(origin, destination, departure_date):
    return _connections(_segments(origin, destination, departure_date, True), departure_date)


def search_itineraries(origin, destination, departure_date):
    # A single mixed search, not a second request per displayed direct flight.
    try:
        segments = _segments(origin, destination, departure_date, True)
    except (OSError, ValueError, KeyError):
        return search(origin, destination, departure_date), [], False
    return _direct(segments), _connections(segments, departure_date), True
