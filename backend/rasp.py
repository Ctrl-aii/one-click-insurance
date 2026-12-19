import hashlib
import json
import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.error import HTTPError
from backend.provider_retry import RequestBudget
from datetime import datetime
import ssl
from functools import lru_cache
from urllib.parse import urlencode
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener

from backend.gigachat_client import setting


API = "https://api.rasp.yandex-net.ru/v3.0"
FLIGHT_NUMBER = re.compile(r"^[A-Z0-9А-ЯЁ-]{2,12}$")


_search_budget = ContextVar("schedule_search_budget", default=None)


@contextmanager
def search_window():
    # All settlement lookups and direct schedule reads share one retry/deadline budget.
    token = _search_budget.set(RequestBudget(18))
    try:
        yield
    finally:
        _search_budget.reset(token)


def read_schedule_source(operation):
    budget = _search_budget.get()
    return budget.send(operation, timeout=6) if budget is not None else operation(8)


def configured():
    return bool(setting("YANDEX_RASP_API_KEY"))


def request_json(path, parameters):
    url = f"{API}/{path}/?{urlencode(parameters)}"
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context()))
    request = Request(url, headers={"Accept": "application/json", "Authorization": setting("YANDEX_RASP_API_KEY")})
    def read(timeout):
        with opener.open(request, timeout=timeout) as response:
            result = json.load(response)
        if not isinstance(result, dict):
            raise ValueError("Invalid schedule document")
        return result
    try:
        return read_schedule_source(read)
    except (OSError, ValueError) as error:
        logging.getLogger(__name__).warning("Schedule source failed: stage=%s class=%s status=%s",
            path, type(error).__name__, error.code if isinstance(error, HTTPError) else "-")
        raise


class SettlementNotFound(ValueError):
    pass


class SettlementUnavailable(OSError):
    pass


@lru_cache(maxsize=2048)
def _settlement(latitude, longitude):
    # Cache stable geography only; schedule rows are fetched again on selection.
    result = request_json("nearest_settlement", {"lat": latitude, "lng": longitude, "distance": 20, "lang": "ru_RU", "format": "json"})
    if not isinstance(result, dict) or result.get("type") != "settlement" or not re.fullmatch(r"c[0-9]+", str(result.get("code", ""))):
        raise ValueError("Invalid settlement document")
    return result["code"]


def city_code(place):
    try:
        return _settlement(place["latitude"], place["longitude"])
    except HTTPError as error:
        if error.code == 404:
            raise SettlementNotFound("Schedule place not found") from error
        raise SettlementUnavailable("Could not resolve schedule location") from error
    except (OSError, ValueError, KeyError) as error:
        raise SettlementUnavailable("Could not resolve schedule location") from error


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


def _segments(origin, destination, departure_date):
    origin_code, destination_code = city_code(origin), city_code(destination)
    if not origin_code or not destination_code:
        return []
    result = request_json("search", {"from": origin_code, "to": destination_code, "date": departure_date.isoformat(),
                                     "transport_types": "plane", "transfers": "false",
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


# Explicit non-direct metadata takes precedence over a missing or false flag.
_ROUTE_FIELDS = ("has_transfers", "transfer", "is_transfer", "transfers", "connection_id",
                 "itinerary", "details", "segments", "legs", "connections", "transfer_count", "transfers_count")


def has_route_parts(row):
    return any(row.get(key) for key in _ROUTE_FIELDS)


def valid_direct_option(row, day):
    """App-level proof of one direct flight, checked again before selection."""
    if not isinstance(row, dict) or has_route_parts(row):
        return False
    if row.get("transport_type") not in (None, "plane"):
        return False
    if not all(isinstance(row.get(key), str) and row[key].strip() for key in
               ("number", "origin_airport", "destination_airport", "departure", "arrival")):
        return False
    number = "".join(row["number"].split()).upper()
    if not FLIGHT_NUMBER.fullmatch(number) or row["origin_airport"] == row["destination_airport"]:
        return False
    try:
        start, end = datetime.fromisoformat(row["departure"]), datetime.fromisoformat(row["arrival"])
        return start.utcoffset() is not None and end.utcoffset() is not None and start.date() == day and start < end
    except (ValueError, TypeError, OverflowError):
        return False


def direct_options(rows, day):
    return [row for row in rows if valid_direct_option(row, day)]


def _direct(segments, day):
    options = []
    for row in segments:
        if not isinstance(row, dict) or has_route_parts(row):
            continue
        thread = row.get("thread")
        if (not isinstance(thread, dict) or has_route_parts(thread)
                or thread.get("transport_type") not in (None, "plane")
                or row.get("transport_type") not in (None, "plane")):
            continue
        if any(isinstance(row.get(end), dict) and row[end].get("station_type") not in (None, "airport")
               for end in ("from", "to")):
            continue
        option = _flight(row)
        if valid_direct_option(option, day):
            options.append(option)
    return options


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
    return _direct(_segments(origin, destination, departure_date), departure_date)
