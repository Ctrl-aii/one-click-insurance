"""Small, server-owned projections shared by the public assistant entry points."""
import re
from datetime import date
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field
from typing_extensions import TypedDict

from backend.ticket_prices import CITY_COORDINATES


class HistoryTurn(TypedDict):
    role: Literal["user", "assistant"]
    # Preserve ordinary conversations with a long answer; keep each local retrieval turn bounded.
    content: Annotated[str, BeforeValidator(lambda value: value[:1600] if isinstance(value, str) else value)]


History = Annotated[list[HistoryTurn], Field(max_length=20)]

# Match the entire field. Unknown free-form names stay in the local UI:
# do not pass through arbitrary strings just because they occupy a travel field.
_CITIES = {k: k.title() for k in CITY_COORDINATES}
_CITIES.update({"санкт петербург": "Санкт-Петербург", "петербург": "Санкт-Петербург",
                "питер": "Санкт-Петербург", "ростов на дону": "Ростов-на-Дону",
                "петропавловск камчатский": "Петропавловск-Камчатский",
                "апатиты": "Апатиты", "минск": "Минск", "красноярск": "Красноярск"})
_AIRPORTS = {k.casefold(): k for k in (
    "Шереметьево", "Домодедово", "Внуково", "Жуковский", "Пулково", "Кольцово", "Толмачёво",
    "Хибины", "Сочи", "Адлер", "Якутск", "Казань", "Баландино", "Стригино", "Курумоч",
    "SVO", "DME", "VKO", "ZIA", "LED", "SVX", "OVB", "KVK", "AER", "YKS", "KZN", "CEK",
)}
_FLIGHT = re.compile(r"(?:[A-Z]{2}|[A-Z][0-9]|[0-9][A-Z])[- ]?[0-9]{1,4}[A-Z]?")


def public_city(value):
    key = str(value or "").casefold().strip().replace("-", " ")
    return _CITIES.get(" ".join(key.split()))


def public_airport(value):
    key = str(value or "").strip().casefold()
    return _AIRPORTS.get(key) or public_city(value)


def public_trip(trip):
    trip = trip or {}
    raw_date = str(trip.get("departure_date") or "")
    try:
        departure = date.fromisoformat(raw_date).isoformat()
    except ValueError:
        departure = None
    flight = str(trip.get("flight_number") or "").upper().strip()
    source = trip.get("flight_source")
    return {"origin": public_city(trip.get("origin")), "destination": public_city(trip.get("destination")),
            "departure_date": departure, "flight_number": flight if _FLIGHT.fullmatch(flight) else None,
            "flight_source": source if source in {"YANDEX_RASP", "SIMULATED", "MANUAL", "USER_SELECTED"} else None}


def trip_fact(trip, preview=False):
    selected = public_trip(trip)
    origin, destination = selected["origin"], selected["destination"]
    number, departure = selected["flight_number"], selected["departure_date"]
    source_note = "Номер найден в расписании." if selected["flight_source"] == "YANDEX_RASP" else "Данные выбора не подтверждают фактический статус рейса."
    return {"rule_id": "SELECTED-TRIP-CONTEXT", "source_document": "current_selection" if preview else "user_trip",
            "source_version": "preview" if preview else "v2",
            "trip_origin": origin or "", "trip_destination": destination or "", "trip_flight_number": number or "",
            "text": f"Выбранная поездка: {origin or 'город не указан'} — {destination or 'город не указан'}, дата {departure or 'не указана'}, рейс {number or 'не указан'}. {source_note} Фактический статус рейса не проверен."}
