import json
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


def search(origin, destination, departure_date):
    origin_code = city_code(origin)
    destination_code = city_code(destination)
    if not origin_code or not destination_code:
        return []
    result = request_json("search", {"from": origin_code, "to": destination_code, "date": departure_date.isoformat(), "transport_types": "plane", "transfers": "false", "limit": 100, "format": "json", "lang": "ru_RU"})
    flights = []
    for segment in result.get("segments", []):
        thread = segment.get("thread") or {}
        number = thread.get("number")
        if not number or not segment.get("departure"):
            continue
        flights.append({"number": number, "departure": segment["departure"], "arrival": segment.get("arrival"), "carrier": (thread.get("carrier") or {}).get("title", ""), "origin_airport": (segment.get("from") or {}).get("title", ""), "destination_airport": (segment.get("to") or {}).get("title", "")})
    return flights


def search_connections(origin, destination, departure_date):
    origin_code = city_code(origin)
    destination_code = city_code(destination)
    if not origin_code or not destination_code:
        return []
    result = request_json("search", {"from": origin_code, "to": destination_code, "date": departure_date.isoformat(), "transport_types": "plane", "transfers": "true", "limit": 100, "format": "json", "lang": "ru_RU"})
    connections = []
    for segment in result.get("segments", []):
        if not segment.get("has_transfers"):
            continue
        legs = []
        for detail in segment.get("details", []):
            thread = detail.get("thread") or {}
            if thread.get("transport_type") != "plane" or not thread.get("number"):
                continue
            legs.append({"number": thread["number"], "departure": detail.get("departure"), "arrival": detail.get("arrival"), "carrier": (thread.get("carrier") or {}).get("title", ""), "origin_airport": (detail.get("from") or {}).get("title", ""), "destination_airport": (detail.get("to") or {}).get("title", "")})
        if len(legs) >= 2:
            connections.append({"departure": segment.get("departure"), "arrival": segment.get("arrival"), "transfers": [place.get("title", "") for place in segment.get("transfers", [])], "legs": legs})
    return connections
