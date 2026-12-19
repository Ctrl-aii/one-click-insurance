import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import lru_cache
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from urllib.error import HTTPError
from urllib.parse import urlencode
from threading import Lock
from typing import Literal
from urllib.request import HTTPSHandler, ProxyHandler, Request as UrlRequest, build_opener

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator

from backend.assistant_contract import History, public_airport, public_city, public_trip, trip_fact
from backend.assistant_answers import PAYOUT, PICK_PRICE, SAME_CONDITIONS, grounded_policy_reply, other_conditions_met, payout_followup, prior_catalog, recent_user_questions, reports_used_limit, newer_duration_phrase, changed_evidence, claim_turn, positive_choice_text, catalogue_payout_clarification, explicitly_missing_carrier_proof
from backend.assistant_scope import CONNECTIONS_DISABLED, PRIVATE, SCOPE, classified_local_reply, local_packet, public_brief, ui_subject
from backend.assistant_authorship import audited_turn, author_fact, record
from backend.assistant_render import author_public, CALCULATION, POLICY, WEATHER, render_public_answer
from backend.mvp_rules import delay_minutes_from_hours, evaluate_claim
from backend.mvp_knowledge import previous_weather_widget, weather_followup_kind, displayed_rating_status_question, widget_reference, airspace_refund_answer, asks_about_recommendation, asks_for_trip_specific_context, contextualize_question, conversational_answer, project_scope_reply, local_trip_answer, mentioned_plan, retrieve_clauses, retrieve_current_help_clauses
from backend.gigachat_client import _current_calculator_result, carrier_confirmation_reported, GigaChatError, asks_for_exact_payout, known_delay_minutes, stated_delay_duration_minutes, configured as gigachat_configured, explain as gigachat_explain, explain_general as gigachat_explain_general, explain_calculation as gigachat_explain_calculation, explain_weather as gigachat_explain_weather, explain_with_tools as gigachat_explain_with_tools
from backend.ai_budget import model_budget
from backend.ticket_pdf import ticket_pdf
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from backend import product_rules, rasp
from backend.product_rules import PRODUCTS, asks_for_insurance_benefit, asks_for_product_catalog, current_product_context_facts, evaluate_policy_product, evaluate_product_claim, get_product, local_product_answer, local_trip_benefit_answer, mentioned_product_ids, product_facts, public_product, product_question, asks_product_price
from backend.ticket_prices import estimate_ticket_price_rub, known_city_coordinates
from backend.official_web import search_official
from backend.local_storage import migrate_legacy_database, product_database_path
from backend.flight_weather import flight_weather_advice


DATABASE = product_database_path()
router = APIRouter(prefix="/api/v2")
LOGIN_PATTERN = re.compile(r"^[a-z0-9._-]{3,30}$")
FLIGHT_PATTERN = rasp.FLIGHT_NUMBER
PLANS = {"basic": 390, "extended": 790}
SESSION_AGE = 7 * 24 * 3600
TERMS_VERSION = "2026-12-14-v1"
ATTEMPTS = {}


@contextmanager
def database():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize_database():
    if not os.getenv("PRODUCT_DATABASE_PATH") and DATABASE == product_database_path():
        migrate_legacy_database(DATABASE)
    with database() as connection:
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY, login TEXT NOT NULL UNIQUE,
                salt TEXT NOT NULL, password_hash TEXT NOT NULL, created_at TEXT NOT NULL,
                terms_accepted_at TEXT, terms_version TEXT
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL,
                expires_at INTEGER NOT NULL, FOREIGN KEY (user_id) REFERENCES users(id)
            );
            CREATE TABLE IF NOT EXISTS trips (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
                origin TEXT NOT NULL, destination TEXT NOT NULL,
                destination_lat REAL NOT NULL, destination_lon REAL NOT NULL,
                departure_date TEXT NOT NULL, flight_number TEXT NOT NULL,
                created_at TEXT NOT NULL, FOREIGN KEY (user_id) REFERENCES users(id)
            );
            CREATE TABLE IF NOT EXISTS trip_operations (
                user_id TEXT NOT NULL, operation_id TEXT NOT NULL,
                request_hash TEXT NOT NULL, trip_id TEXT NOT NULL UNIQUE,
                PRIMARY KEY (user_id, operation_id),
                FOREIGN KEY (trip_id) REFERENCES trips(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS product_policies (
                id TEXT PRIMARY KEY, trip_id TEXT NOT NULL UNIQUE,
                user_id TEXT NOT NULL, plan_id TEXT NOT NULL,
                price_rub INTEGER NOT NULL, created_at TEXT NOT NULL,
                product_id TEXT, model_id TEXT, rules_version TEXT,
                demo_only INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (trip_id) REFERENCES trips(id),
                FOREIGN KEY (user_id) REFERENCES users(id)
            );
            CREATE TABLE IF NOT EXISTS product_claims (
                id TEXT PRIMARY KEY, policy_id TEXT NOT NULL,
                user_id TEXT NOT NULL, event_type TEXT NOT NULL,
                delay_hours REAL NOT NULL, delay_minutes INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL,
                amount_rub INTEGER NOT NULL, created_at TEXT NOT NULL,
                submission_id TEXT UNIQUE, request_hash TEXT,
                FOREIGN KEY (policy_id) REFERENCES product_policies(id),
                FOREIGN KEY (user_id) REFERENCES users(id)
            );
        """)
        user_columns = {row["name"] for row in connection.execute("PRAGMA table_info(users)")}
        if "terms_accepted_at" not in user_columns:
            connection.execute("ALTER TABLE users ADD COLUMN terms_accepted_at TEXT")
        if "terms_version" not in user_columns:
            connection.execute("ALTER TABLE users ADD COLUMN terms_version TEXT")
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(product_claims)")}
        if "submission_id" not in columns:
            connection.execute("ALTER TABLE product_claims ADD COLUMN submission_id TEXT")
            connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS product_claims_submission_id ON product_claims(submission_id)")
        if "request_hash" not in columns:
            connection.execute("ALTER TABLE product_claims ADD COLUMN request_hash TEXT")
        if "delay_minutes" not in columns:
            connection.execute("ALTER TABLE product_claims ADD COLUMN delay_minutes INTEGER NOT NULL DEFAULT 0")
            connection.execute("UPDATE product_claims SET delay_minutes = CAST(delay_hours * 60 AS INTEGER)")
        trip_columns = {row["name"] for row in connection.execute("PRAGMA table_info(trips)")}
        if "flight_source" not in trip_columns:
            connection.execute("ALTER TABLE trips ADD COLUMN flight_source TEXT NOT NULL DEFAULT 'MANUAL'")
        if "checkout_completed" not in trip_columns:
            connection.execute("ALTER TABLE trips ADD COLUMN checkout_completed INTEGER NOT NULL DEFAULT 0")
        trip_fields = {
            "origin_lat": "REAL",
            "origin_lon": "REAL",
            "carrier": "TEXT",
            "departure_at": "TEXT",
            "arrival_at": "TEXT",
            "origin_airport": "TEXT",
            "destination_airport": "TEXT",
            "ticket_price_estimate_rub": "INTEGER",
            "passenger_count": "INTEGER NOT NULL DEFAULT 1",
            "flight_class": "TEXT NOT NULL DEFAULT 'Эконом'",
            "itinerary_json": "TEXT",
        }
        for column, definition in trip_fields.items():
            if column not in trip_columns:
                connection.execute(f"ALTER TABLE trips ADD COLUMN {column} {definition}")
        policy_columns = {row["name"] for row in connection.execute("PRAGMA table_info(product_policies)")}
        if "product_id" not in policy_columns:
            connection.execute("ALTER TABLE product_policies ADD COLUMN product_id TEXT")
        if "model_id" not in policy_columns:
            connection.execute("ALTER TABLE product_policies ADD COLUMN model_id TEXT")
        if "rules_version" not in policy_columns:
            connection.execute("ALTER TABLE product_policies ADD COLUMN rules_version TEXT")
        if "demo_only" not in policy_columns:
            connection.execute("ALTER TABLE product_policies ADD COLUMN demo_only INTEGER NOT NULL DEFAULT 0")


def password_hash(password: str, salt: str) -> str:
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()


def user_id(request: Request) -> str:
    token = request.cookies.get("product_session", "")
    if not token:
        raise HTTPException(401, "Войдите в аккаунт.")
    with database() as connection:
        row = connection.execute(
            "SELECT user_id FROM sessions WHERE token_hash=? AND expires_at>?",
            (hashlib.sha256(token.encode()).hexdigest(), int(time.time())),
        ).fetchone()
    if not row:
        raise HTTPException(401, "Сессия истекла. Войдите снова.")
    return row["user_id"]


def require_browser_request(x_requested_with: str | None = Header(default=None)):
    if x_requested_with != "XMLHttpRequest":
        raise HTTPException(403, "Запрос не подтверждён приложением.")


def start_session(response: Response, request: Request, account_id: str):
    token = secrets.token_urlsafe(32)
    with database() as connection:
        connection.execute(
            "INSERT INTO sessions VALUES (?,?,?)",
            (hashlib.sha256(token.encode()).hexdigest(), account_id, int(time.time()) + SESSION_AGE),
        )
    response.set_cookie(
        "product_session", token, max_age=SESSION_AGE, httponly=True,
        samesite="strict", secure=os.getenv("PRODUCT_COOKIE_SECURE", "false").lower() == "true" or request.url.scheme == "https", path="/",
    )


class Credentials(BaseModel):
    login: str = Field(min_length=3, max_length=30)
    password: str = Field(min_length=12, max_length=128)


class RegistrationCredentials(Credentials):
    agreement_accepted: bool = False


@router.post("/auth/register", dependencies=[Depends(require_browser_request)])
def register(body: RegistrationCredentials, request: Request, response: Response):
    if not body.agreement_accepted:
        raise HTTPException(422, "Для регистрации нужно принять пользовательское соглашение.")
    login = body.login.strip().lower()
    if not LOGIN_PATTERN.fullmatch(login):
        raise HTTPException(422, "Логин: 3–30 латинских букв, цифр, точек, дефисов или подчёркиваний.")
    salt = secrets.token_hex(16)
    account_id = secrets.token_hex(16)
    created_at = datetime.now(timezone.utc).isoformat()
    try:
        with database() as connection:
            connection.execute(
                "INSERT INTO users (id,login,salt,password_hash,created_at,terms_accepted_at,terms_version) VALUES (?,?,?,?,?,?,?)",
                (account_id, login, salt, password_hash(body.password, salt), created_at, created_at, TERMS_VERSION),
            )
    except sqlite3.IntegrityError as error:
        raise HTTPException(409, "Этот логин уже занят.") from error
    start_session(response, request, account_id)
    return {"login": login}


@router.post("/auth/login", dependencies=[Depends(require_browser_request)])
def login(body: Credentials, request: Request, response: Response):
    name = body.login.strip().lower()
    key = (name, request.client.host if request.client else "local")
    now = time.time()
    attempts = [value for value in ATTEMPTS.get(key, []) if now - value < 900]
    if len(attempts) >= 5:
        raise HTTPException(429, "Слишком много попыток. Попробуйте через 15 минут.")
    with database() as connection:
        account = connection.execute("SELECT * FROM users WHERE login=?", (name,)).fetchone()
    dummy_salt = "0" * 32
    digest = password_hash(body.password, account["salt"] if account else dummy_salt)
    if not account or not hmac.compare_digest(digest, account["password_hash"]):
        ATTEMPTS[key] = attempts + [now]
        raise HTTPException(401, "Неверный логин или пароль.")
    ATTEMPTS.pop(key, None)
    start_session(response, request, account["id"])
    return {"login": name}


@router.get("/auth/me")
def me(account_id: str = Depends(user_id)):
    with database() as connection:
        account = connection.execute("SELECT login FROM users WHERE id=?", (account_id,)).fetchone()
    return {"login": account["login"]}


@router.post("/auth/logout", dependencies=[Depends(require_browser_request)])
def logout(request: Request, response: Response):
    token = request.cookies.get("product_session", "")
    with database() as connection:
        connection.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))
    response.delete_cookie("product_session", path="/")
    return {"ok": True}


def fetch_json(url: str) -> dict:
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context()))
    def read(timeout):
        with opener.open(UrlRequest(url, headers={"Accept": "application/json"}), timeout=timeout) as response:
            return json.load(response)
    return rasp.read_schedule_source(read)


@router.get("/places")
def places(q: str = ""):
    if len(q.strip()) < 2 or len(q) > 80:
        return {"places": []}
    url = "https://geocoding-api.open-meteo.com/v1/search?" + urlencode({"name": q.strip(), "count": 8, "language": "ru", "countryCode": "RU"})
    try:
        items = fetch_json(url).get("results", [])
    except (OSError, ValueError, KeyError):
        raise HTTPException(503, "Поиск городов временно недоступен.")
    candidates = [item for item in items if item.get("country_code") == "RU" and all(key in item for key in ("id", "name", "latitude", "longitude"))]
    if candidates and not rasp.configured():
        raise HTTPException(503, "Проверка аэропортов временно недоступна.")
    try:
        if candidates:
            with ThreadPoolExecutor(max_workers=min(8, len(candidates))) as executor:
                airport_flags = list(executor.map(lambda item: rasp.has_airport(round(item["latitude"], 4), round(item["longitude"], 4)), candidates))
        else:
            airport_flags = []
    except (OSError, ValueError, KeyError):
        raise HTTPException(503, "Проверка аэропортов временно недоступна.")
    return {"places": [{"id": item["id"], "name": item["name"], "region": format_region(item.get("admin1", ""))} for item, has_airport in zip(candidates, airport_flags) if has_airport]}


def format_region(value: str) -> str:
    region = value.strip()
    names = {
        "Еврейская": "Еврейская автономная область",
        "Ханты-Мансийский": "Ханты-Мансийский автономный округ",
        "Ямало-Ненецкий": "Ямало-Ненецкий автономный округ",
        "Ненецкий": "Ненецкий автономный округ",
        "Чукотский": "Чукотский автономный округ",
        "Алтайский": "Алтайский край",
        "Забайкальский": "Забайкальский край",
        "Камчатский": "Камчатский край",
        "Краснодарский": "Краснодарский край",
        "Красноярский": "Красноярский край",
        "Пермский": "Пермский край",
        "Приморский": "Приморский край",
        "Ставропольский": "Ставропольский край",
        "Хабаровский": "Хабаровский край",
    }
    if region in names:
        return names[region]
    if region.endswith(("ская", "цкая")):
        return region + " область"
    return region


@lru_cache(maxsize=1024)
def resolve_place(place_id: int) -> dict:
    url = "https://geocoding-api.open-meteo.com/v1/get?" + urlencode({"id": place_id, "language": "ru"})
    try:
        place = fetch_json(url)
    except HTTPError as error:
        if error.code in (400, 404):
            raise HTTPException(422, "Выберите город из найденных вариантов.") from error
        raise HTTPException(503, "Сервис поиска городов временно недоступен. Повторите поиск позже.") from error
    except (OSError, ValueError, KeyError) as error:
        raise HTTPException(503, "Сервис поиска городов временно недоступен. Повторите поиск позже.") from error
    if not isinstance(place, dict):
        raise HTTPException(503, "Сервис поиска городов временно недоступен. Повторите поиск позже.")
    if place.get("id") != place_id or place.get("country_code") != "RU":
        raise HTTPException(422, "Выберите город из найденных вариантов.")
    if not all(place.get(key) is not None for key in ("name", "latitude", "longitude")):
        raise HTTPException(503, "Сервис поиска городов временно недоступен. Повторите поиск позже.")
    return place


def calendar_today(zone):
    if not zone:
        return datetime.now(timezone.utc).date()
    try:
        return datetime.now(ZoneInfo(zone)).date()
    except (ValueError, ZoneInfoNotFoundError):
        raise HTTPException(422, "Неизвестный часовой пояс календаря.")


def check_calendar_date(day, zone):
    today = calendar_today(zone)
    if not today <= day <= today + timedelta(days=365):
        raise HTTPException(422, "Укажите дату в пределах ближайшего года.")


class TripInput(BaseModel):
    calendar_zone: str | None = Field(default=None, max_length=80)
    operation_id: str | None = Field(default=None, pattern="^[a-zA-Z0-9_-]{8,80}$")
    origin_id: int
    destination_id: int
    departure_date: date
    flight_number: str | None = Field(default=None, min_length=2, max_length=12)
    connection_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    direct_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    schedule_selected: bool = False
    passenger_count: int = Field(default=1, ge=1, le=9)
    flight_class: str = Field(default="Эконом", pattern="^(Эконом|Бизнес|Первый)$")

    @model_validator(mode="before")
    @classmethod
    def reject_multi_leg_fields(cls, value):
        if isinstance(value, dict) and rasp.has_route_parts(value):
            raise HTTPException(409, CONNECTIONS_DISABLED)
        return value


def direct_option_id(option, origin_id, destination_id):
    """Fingerprint a provider row, never use client-supplied times to create a trip."""
    number = "".join(option["number"].split()).upper()
    identity = [origin_id, destination_id, number, *(option.get(field) or "" for field in
                ("origin_airport", "destination_airport", "departure", "arrival", "carrier"))]
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def match_direct_option(options, body, flight_number):
    matches = {direct_option_id(option, body.origin_id, body.destination_id): option for option in options
               if "".join(option["number"].split()).upper() == flight_number}
    if body.direct_id:
        if body.direct_id not in matches:
            raise HTTPException(409, "Выбранный вылет изменился или больше недоступен. Обновите поиск.")
        return matches[body.direct_id]
    # Old clients knew only the number. Preserve unambiguous choices, never pick arbitrarily.
    if len(matches) > 1:
        raise HTTPException(409, "Несколько вариантов с этим номером рейса. Обновите поиск и выберите нужный вылет.")
    return next(iter(matches.values()), None)


NO_DIRECT_FLIGHTS = "Прямых рейсов на эту дату не найдено. Измените дату или маршрут. Поиск перелётов с пересадками недоступен."
SCHEDULE_UNAVAILABLE = "Расписание временно недоступно. Попробуйте позже."


def search_direct_flights(origin, destination, day):
    # Recheck the normalized boundary before exposing or selecting any rows.
    return rasp.direct_options(rasp.search(origin, destination, day), day)


@router.get("/flights")
def flights(origin_id: int, destination_id: int, departure_date: date, calendar_zone: str | None = None):
    if origin_id == destination_id:
        raise HTTPException(422, "Город вылета и прилёта должны различаться.")
    check_calendar_date(departure_date, calendar_zone)
    unavailable = {"status": "UNAVAILABLE", "flights": [], "connections": [],
                   "message": SCHEDULE_UNAVAILABLE}
    if not rasp.configured():
        return unavailable
    try:
        with rasp.search_window():
            origin = resolve_place(origin_id)
            destination = resolve_place(destination_id)
            options = search_direct_flights(origin, destination, departure_date)
    except rasp.SettlementNotFound as error:
        raise HTTPException(422, "Не удалось сопоставить город с расписанием. Выберите другой город.") from error
    except HTTPException as error:
        if error.status_code != 503:
            raise
        return JSONResponse({**unavailable, "message": error.detail, "detail": error.detail}, status_code=503)
    except (OSError, ValueError, KeyError, TypeError):
        return JSONResponse({**unavailable, "detail": SCHEDULE_UNAVAILABLE}, status_code=503)
    ticket_price = estimate_ticket_price_rub(origin, destination)
    return {
        "status": "LIVE",
        "outcome": "DIRECT_FLIGHTS" if options else "EMPTY",
        "flights": [dict(row, price_estimate_rub=ticket_price,
                         direct_id=direct_option_id(row, origin_id, destination_id)) for row in options],
        "connections": [],
        "price_estimate": {
            "amount_rub": ticket_price,
            "kind": "DEMO_ESTIMATE",
            "per_passenger": True,
            "message": "Ориентир рассчитан по расстоянию между городами и не является ценой авиакомпании.",
        },
        "message": ("Расписание предоставлено сервисом Яндекс.Расписания. Цены билетов сервис не передаёт; "
                    "показан ориентир для демо.") if options else NO_DIRECT_FLIGHTS,
    }


CONNECTION_INSURANCE_NOTICE = "Для маршрута с пересадкой в этом демо нельзя оформить страховку или рассчитать выплату."
CONNECTION_WEATHER_NOTICE = "Комплексный прогноз по участкам и аэропортам пересадки пока не рассчитывается."


def historical_connection(row):
    row = dict(row)
    return bool(row.get("itinerary_json") or row.get("itinerary") or row.get("flight_source") == "YANDEX_RASP_CONNECTION")


def unpack_itinerary(row):
    trip = dict(row)
    data = trip.pop("itinerary_json", None)
    if data:
        trip["itinerary"] = json.loads(data)
    return trip


def previous_trip(connection, account_id, operation_id, request_hash):
    row = connection.execute(
        """SELECT o.request_hash,t.id,t.origin,t.destination,t.departure_date,t.flight_number,
                  t.flight_source,t.checkout_completed,t.origin_lat,t.origin_lon,t.carrier,
                  t.departure_at,t.arrival_at,t.origin_airport,t.destination_airport,
                  t.ticket_price_estimate_rub,t.passenger_count,t.flight_class,t.itinerary_json
           FROM trip_operations o JOIN trips t ON t.id=o.trip_id AND t.user_id=o.user_id
           WHERE o.user_id=? AND o.operation_id=?""", (account_id, operation_id),
    ).fetchone()
    if not row:
        return None
    if historical_connection(row):
        raise HTTPException(409, CONNECTIONS_DISABLED)
    trip = unpack_itinerary(row)
    if trip.pop("request_hash") != request_hash:
        raise HTTPException(409, "Для изменённого рейса начните новый выбор.")
    trip["checkout_completed"] = bool(trip["checkout_completed"])
    return trip


@router.post("/trips", dependencies=[Depends(require_browser_request)])
def create_trip(body: TripInput, account_id: str = Depends(user_id)):
    if body.connection_id is not None:
        raise HTTPException(409, CONNECTIONS_DISABLED)
    if body.direct_id and not body.schedule_selected:
        raise HTTPException(422, "Выберите прямой рейс из расписания.")
    if body.operation_id:
        excluded = {"operation_id"}
        if not body.direct_id:
            excluded.add("direct_id")  # preserve hashes recorded before exact direct selection
        if not body.connection_id:
            excluded.add("connection_id")
        request_hash = hashlib.sha256(body.model_dump_json(exclude=excluded).encode()).hexdigest()
        with database() as connection:
            replay = previous_trip(connection, account_id, body.operation_id, request_hash)
            if replay:
                return replay
    if body.origin_id == body.destination_id:
        raise HTTPException(422, "Город вылета и прилёта должны различаться.")
    check_calendar_date(body.departure_date, body.calendar_zone)
    flight_number = re.sub(r"\s+", "", body.flight_number or "").upper()
    if not FLIGHT_PATTERN.fullmatch(flight_number):
        raise HTTPException(422, "Проверьте номер рейса и выберите прямой рейс из расписания.")
    # Even old clients supplying just a flight number must match a fresh,
    # unambiguous direct schedule row. A client flag is never proof.
    if not rasp.configured():
        raise HTTPException(503, SCHEDULE_UNAVAILABLE)
    try:
        with rasp.search_window():
            origin = resolve_place(body.origin_id)
            destination = resolve_place(body.destination_id)
            options = search_direct_flights(origin, destination, body.departure_date)
    except rasp.SettlementNotFound as error:
        raise HTTPException(422, "Не удалось сопоставить город с расписанием. Выберите другой город.") from error
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise HTTPException(503, "Не удалось проверить выбранный рейс. Попробуйте позже.") from error
    selected_flight = match_direct_option(options, body, flight_number)
    if not selected_flight:
        raise HTTPException(422, "Выбранного прямого рейса нет в расписании. Обновите поиск.")
    trip_id = secrets.token_hex(16)
    ticket_price = estimate_ticket_price_rub(origin, destination)
    trip = {
        "id": trip_id, "origin": origin["name"], "destination": destination["name"],
        "departure_date": body.departure_date.isoformat(), "flight_number": flight_number,
        "flight_source": "YANDEX_RASP", "checkout_completed": False,
        "origin_lat": origin["latitude"], "origin_lon": origin["longitude"],
        "carrier": selected_flight.get("carrier", "") if selected_flight else "",
        "departure_at": selected_flight.get("departure", "") if selected_flight else "",
        "arrival_at": selected_flight.get("arrival", "") if selected_flight else "",
        "origin_airport": selected_flight.get("origin_airport", "") if selected_flight else "",
        "destination_airport": selected_flight.get("destination_airport", "") if selected_flight else "",
        "ticket_price_estimate_rub": ticket_price,
        "passenger_count": body.passenger_count,
        "flight_class": body.flight_class,
    }
    with database() as connection:
        if body.operation_id:
            # Recheck under the write lock; never hold it while the schedule service runs.
            connection.execute("BEGIN IMMEDIATE")
            replay = previous_trip(connection, account_id, body.operation_id, request_hash)
            if replay:
                return replay
        connection.execute(
            "INSERT INTO trips (id,user_id,origin,destination,destination_lat,destination_lon,departure_date,flight_number,created_at,flight_source,origin_lat,origin_lon,carrier,departure_at,arrival_at,origin_airport,destination_airport,ticket_price_estimate_rub,passenger_count,flight_class,itinerary_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (trip_id, account_id, trip["origin"], trip["destination"], destination["latitude"], destination["longitude"], trip["departure_date"], flight_number, datetime.now(timezone.utc).isoformat(), trip["flight_source"], trip["origin_lat"], trip["origin_lon"], trip["carrier"], trip["departure_at"], trip["arrival_at"], trip["origin_airport"], trip["destination_airport"], ticket_price, body.passenger_count, body.flight_class, None),
        )
        if body.operation_id:
            connection.execute("INSERT INTO trip_operations VALUES (?,?,?,?)", (account_id, body.operation_id, request_hash, trip_id))
    return trip


@router.get("/trips")
def list_trips(account_id: str = Depends(user_id)):
    with database() as connection:
        rows = connection.execute(
            "SELECT t.id,t.origin,t.destination,t.origin_lat,t.origin_lon,t.destination_lat,t.destination_lon,t.departure_date,t.flight_number,t.flight_source,t.checkout_completed,t.carrier,t.departure_at,t.arrival_at,t.origin_airport,t.destination_airport,t.ticket_price_estimate_rub,t.passenger_count,t.flight_class,t.itinerary_json,p.id AS policy_id,p.plan_id,p.product_id,p.model_id,p.rules_version,p.price_rub,p.demo_only FROM trips t LEFT JOIN product_policies p ON p.trip_id=t.id WHERE t.user_id=? ORDER BY t.created_at DESC",
            (account_id,),
        ).fetchall()
    trips = [unpack_itinerary(row) for row in rows]
    for trip in trips:
        if trip['ticket_price_estimate_rub']:
            continue
        origin = known_city_coordinates(trip['origin'])
        destination = known_city_coordinates(trip['destination'])
        if origin and destination:
            trip['ticket_price_estimate_rub'] = estimate_ticket_price_rub(origin, destination)
    return {"trips": trips}


@router.get("/trips/{trip_id}/ticket.pdf")
def download_ticket(trip_id: str, account_id: str = Depends(user_id)):
    with database() as connection:
        row = connection.execute(
            "SELECT t.*,p.product_id,p.plan_id,p.price_rub FROM trips t LEFT JOIN product_policies p "
            "ON p.trip_id=t.id AND p.user_id=t.user_id WHERE t.id=? AND t.user_id=? AND t.checkout_completed=1",
            (trip_id, account_id),
        ).fetchone()
    if not row:
        raise HTTPException(404, "Оформленный билет не найден.")
    return Response(content=ticket_pdf(unpack_itinerary(row)), media_type="application/pdf", headers={
        "Content-Disposition": 'attachment; filename="demo-ticket.pdf"', "Cache-Control": "private, no-store"})


@router.post("/trips/{trip_id}/complete", dependencies=[Depends(require_browser_request)])
def complete_trip(trip_id: str, account_id: str = Depends(user_id)):
    with database() as connection:
        trip = connection.execute("SELECT id,checkout_completed,itinerary_json,flight_source FROM trips WHERE id=? AND user_id=?", (trip_id, account_id)).fetchone()
        if not trip:
            raise HTTPException(404, "Поездка не найдена.")
        if historical_connection(trip) and not trip["checkout_completed"]:
            raise HTTPException(409, CONNECTIONS_DISABLED)
        if not trip["checkout_completed"]:
            connection.execute("UPDATE trips SET checkout_completed=1 WHERE id=? AND user_id=?", (trip_id, account_id))
    return {"id": trip_id, "checkout_completed": True}


WEATHER_SNAPSHOTS = {}
WEATHER_LOCK = Lock()


def selected_flight_weather(account_id, trip, scenario=None, refresh=False, snapshot_id=None):
    if not trip.get("id"):
        return flight_weather_advice(trip, fetch_json, rasp.airport_coordinates, scenario)
    signature = tuple(trip.get(field) for field in ("departure_at", "arrival_at", "origin_airport", "destination_airport", "origin_lat", "origin_lon", "destination_lat", "destination_lon"))
    # Each rendered panel owns a snapshot. Older clients without a token may
    # reuse a recent result, but never silently substitute another demo scenario.
    with WEATHER_LOCK:
        for (owner, trip_id, token), (saved, created, mode, cached) in reversed(WEATHER_SNAPSHOTS.items()):
            if (owner, trip_id, saved) != (account_id, trip["id"], signature) or time.monotonic() - created >= 300:
                continue
            if not refresh and (token == snapshot_id if snapshot_id else mode == scenario):
                return cached
    if snapshot_id:
        # A stale or foreign token must not silently pick a new forecast.
        return None
    token = secrets.token_urlsafe(18)
    forecast = {**flight_weather_advice(trip, fetch_json, rasp.airport_coordinates, scenario),
                "snapshot_id": token, "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    with WEATHER_LOCK:
        if len(WEATHER_SNAPSHOTS) >= 128:
            WEATHER_SNAPSHOTS.pop(next(iter(WEATHER_SNAPSHOTS)))
        WEATHER_SNAPSHOTS[account_id, trip["id"], token] = (signature, time.monotonic(), scenario, forecast)
    return forecast


def _public_forecast(forecast):
    """Project the exact displayed data; a cache/snapshot handle never leaves the server."""
    public = {key: forecast[key] for key in ("status", "source", "title", "recommendation", "notice", "risk_level", "complete", "checked_at", "demo") if key in forecast}
    airports = []
    summaries = []
    for endpoint in forecast.get("airports", [])[:2]:
        item = {key: endpoint[key] for key in ("role", "window_start", "window_end", "summary", "risk_level", "available", "reason") if key in endpoint}
        item["city"] = public_city(endpoint.get("city"))
        item["airport"] = public_airport(endpoint.get("airport")) or item.get("role") or "аэропорт"
        airports.append(item)
        detail = ", ".join(f["text"] for f in endpoint.get("risk_factors", []) if f.get("key") in {"wind","snow","visibility"})
        summaries.append(f"{item['airport']}: {detail or item.get('summary') or endpoint.get('reason') or 'нет подробной оценки'}")
    public["airports"] = airports
    # The widget's combined message embeds its original display labels; rebuild it from projected rows.
    public["message"] = "; ".join(summaries)
    return public


def selected_weather_fact(forecast):
    public = _public_forecast(forecast)
    factors, rows = [], []
    for index, airport in enumerate(forecast.get("airports", [])[:2]):
        label = public["airports"][index]["airport"]
        role = airport.get("role") or "Аэропорт"
        descriptions = []
        for factor in airport.get("risk_factors", []):
            if factor.get("key") not in {"wind","snow","visibility"}:
                continue
            visibility = airport.get("metrics", {}).get("visibility")
            description = f"низкая видимость {visibility:g} м" if factor["key"] == "visibility" and visibility is not None else factor["text"]
            descriptions.append(description)
            factors.append({"airport": label, "description": description, "key":factor["key"], "level":factor.get("level"),
                            "window_start":airport.get("window_start"), "window_end":airport.get("window_end"),
                            "value": visibility if factor["key"] == "visibility" else None})
        bounds = []
        for field in ("window_start", "window_end"):
            try:
                stamp = datetime.fromisoformat(airport.get(field, ""))
                if stamp.utcoffset() is not None:
                    offset = stamp.isoformat()[-6:]
                    bounds.append(stamp.strftime("%d.%m %H:%M") + " UTC" + offset)
            except (TypeError, ValueError):
                pass
        window = " (" + " — ".join(bounds) + ")" if len(bounds) == 2 else ""
        reason = "; ".join(descriptions)
        if airport.get("available") is False:
            reason += ("; " if reason else "") + (airport.get("reason") or "данные неполные")
        if not reason:
            reason = "существенных факторов не выявлено" if airport.get("risk_level") == "LOW" else "нет подробной оценки"
        rows.append(f"{role} · {label}: {reason}{window}.")
    source = forecast.get("source") or "источник не указан"
    title = forecast.get("title") or forecast.get("risk_level") or "Данных недостаточно"
    checked = forecast.get("checked_at")
    evidence = " ".join([title + ".", *rows, f"Источник: {source}.",
                        *([f"Снимок получен: {checked}."] if checked else [])])
    if forecast.get("demo") and "демо" not in evidence.lower():
        evidence = "Демо-сценарий. " + evidence
    return {"rule_id": "SELECTED-FLIGHT-WEATHER", "source_document": source, "source_version": "flight-window-v3",
            "weather_level": public.get("risk_level"),
            "airport_windows": [{**{key: a.get(key) for key in ("airport","role","risk_level","window_start","window_end")},
                                 "visibility": (forecast["airports"][i].get("metrics") or {}).get("visibility")}
                                for i, a in enumerate(public["airports"])],
            "weather_factors": factors, "demo": forecast.get("demo", False), "weather_summary": title + ". " + forecast.get("recommendation", ""),
            "weather_evidence": evidence, "window_labels": [a.get("window_start","")[11:16] for a in public["airports"] if a.get("window_start")] + [a.get("window_end","")[11:16] for a in public["airports"] if a.get("window_end")],
            "text": "Снимок показанной погодной оценки: " + evidence + " " + forecast.get("recommendation","") +
            " Погодные факторы не подтверждают задержку или отмену и не гарантируют выплату."}


@router.get("/trips/{trip_id}/weather")
def trip_weather(trip_id: str, account_id: str = Depends(user_id), scenario: Literal["low", "medium", "high", "unavailable"] | None = None):
    with database() as connection:
        trip = connection.execute("SELECT * FROM trips WHERE id=? AND user_id=?", (trip_id, account_id)).fetchone()
    if not trip:
        raise HTTPException(404, "Поездка не найдена.")
    if historical_connection(trip):
        return {"status": "UNAVAILABLE", "title": "Погода по маршруту", "message": CONNECTION_WEATHER_NOTICE, "recommendation": "Проверьте прогноз для каждого участка отдельно.", "airports": [], "complete": False}
    return selected_flight_weather(account_id, dict(trip), scenario, refresh=True)


class PolicyInput(BaseModel):
    plan_id: str | None = Field(default=None, pattern="^(basic|extended)$")
    product_id: str | None = Field(default=None, pattern="^(ALFA-SR|EVRO-SR)$")

    @model_validator(mode="after")
    def require_one_product(self):
        if bool(self.plan_id) == bool(self.product_id):
            raise ValueError("Укажите один тариф или один страховой продукт.")
        return self


class CheckoutInput(BaseModel):
    product_id: Literal["ALFA-SR", "EVRO-SR"] | None = None


@router.post("/trips/{trip_id}/checkout", dependencies=[Depends(require_browser_request)])
def checkout_trip(trip_id: str, body: CheckoutInput, account_id: str = Depends(user_id)):
    with database() as connection:
        connection.execute("BEGIN IMMEDIATE")
        trip = connection.execute("SELECT id,checkout_completed,itinerary_json,flight_source FROM trips WHERE id=? AND user_id=?", (trip_id, account_id)).fetchone()
        if not trip:
            raise HTTPException(404, "Поездка не найдена.")
        policy = connection.execute("SELECT * FROM product_policies WHERE trip_id=? AND user_id=?", (trip_id, account_id)).fetchone()
        current_product = (policy["product_id"] or policy["plan_id"]) if policy else None
        if historical_connection(trip):
            if trip["checkout_completed"] and current_product == body.product_id:
                return {"id": trip_id, "checkout_completed": True, "policy": dict(policy) if policy else None}
            raise HTTPException(409, CONNECTIONS_DISABLED)
        if trip["checkout_completed"] and current_product != body.product_id:
            raise HTTPException(409, "Оформление уже завершено. Изменить страховку нельзя.")
        if current_product != body.product_id and policy:
            if connection.execute("SELECT 1 FROM product_claims WHERE policy_id=?", (policy["id"],)).fetchone():
                raise HTTPException(409, "По страховке уже есть обращение. Изменить её нельзя.")
            connection.execute("DELETE FROM product_policies WHERE id=?", (policy["id"],))
            policy = None
        if body.product_id and not policy:
            product = get_product(body.product_id)
            connection.execute(
                "INSERT INTO product_policies (id,trip_id,user_id,plan_id,price_rub,created_at,product_id,model_id,rules_version,demo_only) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (secrets.token_hex(16), trip_id, account_id, body.product_id, float(product["price_rub"]), datetime.now(timezone.utc).isoformat(), body.product_id, product["model_id"], product["rules_version"], 1),
            )
            policy = connection.execute("SELECT * FROM product_policies WHERE trip_id=?", (trip_id,)).fetchone()
        connection.execute("UPDATE trips SET checkout_completed=1 WHERE id=? AND user_id=?", (trip_id, account_id))
        return {"id": trip_id, "checkout_completed": True, "policy": dict(policy) if policy else None}


@router.post("/trips/{trip_id}/policy", dependencies=[Depends(require_browser_request)])
def create_policy(trip_id: str, body: PolicyInput, account_id: str = Depends(user_id)):
    product = get_product(body.product_id)
    selected_plan = body.product_id or body.plan_id
    price = float(product["price_rub"]) if product else PLANS[body.plan_id]
    with database() as connection:
        trip = connection.execute("SELECT id,checkout_completed,itinerary_json,flight_source FROM trips WHERE id=? AND user_id=?", (trip_id, account_id)).fetchone()
        if not trip:
            raise HTTPException(404, "Поездка не найдена.")
        if historical_connection(trip):
            raise HTTPException(409, CONNECTION_INSURANCE_NOTICE)
        if trip["checkout_completed"] and not connection.execute("SELECT 1 FROM product_policies WHERE trip_id=? AND plan_id=?", (trip_id, selected_plan)).fetchone():
            raise HTTPException(409, "Страховку можно добавить только при оформлении поездки.")
        policy_id = secrets.token_hex(16)
        connection.execute(
            "INSERT OR IGNORE INTO product_policies (id,trip_id,user_id,plan_id,price_rub,created_at,product_id,model_id,rules_version,demo_only) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (policy_id, trip_id, account_id, selected_plan, price, datetime.now(timezone.utc).isoformat(), product["product_id"] if product else None, product["model_id"] if product else None, product["rules_version"] if product else None, int(bool(product))),
        )
        created = connection.total_changes == 1
        policy = connection.execute("SELECT * FROM product_policies WHERE trip_id=?", (trip_id,)).fetchone()
        if policy["plan_id"] != selected_plan:
            raise HTTPException(409, "Для поездки уже выбран другой тариф.")
    result = dict(policy)
    if product:
        result["product"] = public_product(product["product_id"])
    return {**result, "created": created}


class ClaimInput(BaseModel):
    event_type: str = Field(pattern="^(delay|cancel|baggage)$")
    delay_hours: float = Field(default=0, ge=0, le=72)
    delay_minutes: int | None = Field(default=None, ge=0, le=4320)
    expenses_rub: int = Field(default=0, ge=0, le=1000000)
    carrier_confirmed: bool = False
    expense_documents: bool = False
    mode: str = Field(default="DEMO", pattern="^(DEMO|REAL)$")
    policy_active: bool | None = None
    version_confirmed: bool | None = None
    flight_type: str | None = None
    flight_regular: bool | None = None
    cause: str | None = None
    cause_covered: bool | None = None
    carrier_proof: bool | None = None
    carrier_confirmation: bool | None = None
    original_ticket: bool | None = None
    boarding_pass: bool | None = None
    registration: bool | None = None
    registered: bool | None = None
    passenger_late: bool | None = None
    arrival_only: bool | None = None
    document_fraud_confirmed: bool | None = None
    risk_included: bool | None = None
    period_ok: bool | None = None
    period_eligible: bool | None = None
    territory_ok: bool | None = None
    territory_eligible: bool | None = None
    previous_payout_paid: bool | None = None
    purchase_location_ok: bool | None = None
    exclusion_present: bool | None = None


class ClaimSubmitInput(ClaimInput):
    submission_id: str = Field(min_length=8, max_length=80)


def owned_policy(policy_id: str, account_id: str):
    with database() as connection:
        policy = connection.execute("SELECT * FROM product_policies WHERE id=? AND user_id=?", (policy_id, account_id)).fetchone()
    if not policy:
        raise HTTPException(404, "Полис не найден.")
    return policy


@router.post("/policies/{policy_id}/claim-preview", dependencies=[Depends(require_browser_request)])
def claim_preview(policy_id: str, body: ClaimInput, account_id: str = Depends(user_id)):
    policy = owned_policy(policy_id, account_id)
    if policy["product_id"]:
        try:
            return evaluate_policy_product(policy, body.model_dump(exclude_none=True))
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
    return evaluate_claim(policy["plan_id"], body.event_type, body.delay_hours, body.expenses_rub, body.carrier_confirmed, body.expense_documents, delay_minutes=body.delay_minutes)


@router.post("/policies/{policy_id}/claims", dependencies=[Depends(require_browser_request)])
def create_claim(policy_id: str, body: ClaimSubmitInput, account_id: str = Depends(user_id)):
    policy = owned_policy(policy_id, account_id)
    if policy["demo_only"]:
        raise HTTPException(409, "Демо-калькулятор не принимает реальные страховые заявления.")
    result = claim_preview(policy_id, body, account_id)
    if result["status"] != "ELIGIBLE":
        raise HTTPException(422, result["explanation"])
    claim_id = secrets.token_hex(16)
    request_hash = hashlib.sha256(json.dumps({"policy_id": policy_id, "user_id": account_id, **body.model_dump()}, sort_keys=True).encode()).hexdigest()
    reported_delay_minutes = body.delay_minutes if body.delay_minutes is not None else delay_minutes_from_hours(body.delay_hours)
    stored_delay_hours = reported_delay_minutes / 60 if body.delay_minutes is not None else body.delay_hours
    with database() as connection:
        connection.execute(
            """INSERT OR IGNORE INTO product_claims (
                id, policy_id, user_id, event_type, delay_hours, delay_minutes,
                status, amount_rub, created_at, submission_id, request_hash
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (claim_id, policy_id, account_id, body.event_type, stored_delay_hours, reported_delay_minutes, "RECEIVED", result["amount_rub"], datetime.now(timezone.utc).isoformat(), body.submission_id, request_hash),
        )
        created = connection.total_changes == 1
        stored = connection.execute("SELECT * FROM product_claims WHERE submission_id=?", (body.submission_id,)).fetchone()
        if not stored or stored["request_hash"] != request_hash:
            raise HTTPException(409, "Этот номер отправки уже использован для другого заявления.")
    return {"id": stored["id"], "status": stored["status"], "amount_rub": stored["amount_rub"], "citations": result["citations"], "created": created}


class AssistantInput(BaseModel):
    external_ai_consent: bool = False
    trip_id: str
    weather_snapshot_id: str | None = Field(default=None, max_length=64)
    weather_visible: bool | None = None
    entry_point: Literal["chat", "widget_benefit"] = "chat"
    question: str = Field(min_length=2, max_length=500)
    history: History = Field(default_factory=list)
    product_id: str | None = Field(default=None, pattern="^(ALFA-SR|EVRO-SR)$")
    claim_request: ClaimInput | None = None


class FlightAdviceInput(BaseModel):
    history: History = Field(default_factory=list)
    external_ai_consent: bool = False
    question: str = Field(min_length=2, max_length=500)
    origin_id: int | None = None
    destination_id: int | None = None
    departure_date: date | None = None


MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4,
    "мая": 5, "июня": 6, "июля": 7, "августа": 8,
    "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}

CITY_ALIASES = {
    "питер": "Санкт-Петербург",
    "питере": "Санкт-Петербург",
    "петербург": "Санкт-Петербург",
    "спб": "Санкт-Петербург",
    "екат": "Екатеринбург",
    "екате": "Екатеринбург",
    "еката": "Екатеринбург",
    "питера": "Санкт-Петербург",
    "москвы": "Москва",
}


def question_destination(question: str) -> str | None:
    match = re.search(r"\b(?:в|во|до)\s+(?:городе?\s+)?([а-яё]+(?:-[а-яё]+)?)\b", question, re.IGNORECASE)
    if not match:
        match = re.search(r"\b(?:погода|погоду|погоде|прогноз(?:\s+погоды)?)\s+([а-яё]+(?:-[а-яё]+)?)\b", question, re.IGNORECASE)
    if not match:
        return None
    city = match.group(1)
    if city.lower() in {"аэропорту", "рейсе", "полете", "декабре", "январе", "феврале", "сегодня", "завтра", "послезавтра", "сейчас", "ожидается", "будет", "на", "для"}:
        return None
    return city

def question_origin(question: str) -> str | None:
    match = re.search(r"\bиз\s+(?:города\s+)?([а-яё]+(?:-[а-яё]+)?)\b", question, re.IGNORECASE)
    return match.group(1) if match else None


def question_date(question: str) -> date | None:
    normalized = question.lower().replace("ё", "е")
    iso = re.search(r"\b20\d{2}-\d{2}-\d{2}\b", normalized)
    if iso:
        try:
            return date.fromisoformat(iso.group())
        except ValueError:
            return None
    months = "|".join(MONTHS)
    match = re.search(rf"\b(\d{{1,2}})\s+({months})(?:\s+(20\d{{2}}))?\b", normalized)
    if not match:
        day_match = re.search(r"\b(\d{1,2})(?:\s*[-‑]\s*(?:е|го))?\s+числа\b", normalized)
        if day_match:
            today = date.today()
            requested_day = int(day_match.group(1))
            for offset in range(13):
                month_index = today.month - 1 + offset
                year = today.year + month_index // 12
                month = month_index % 12 + 1
                try:
                    candidate = date(year, month, requested_day)
                except ValueError:
                    continue
                if candidate >= today:
                    return candidate
            return None
        if "послезавтра" in normalized:
            return date.today() + timedelta(days=2)
        if "завтра" in normalized:
            return date.today() + timedelta(days=1)
        if "сегодня" in normalized:
            return date.today()
        return None
    today = date.today()
    year = int(match.group(3)) if match.group(3) else today.year
    month = MONTHS[match.group(2)]
    if not match.group(3) and (month, int(match.group(1))) < (today.month, today.day):
        year += 1
    try:
        return date(year, month, int(match.group(1)))
    except ValueError:
        return None

def resolve_question_city(name: str) -> dict | None:
    # Fixed endpoint, place names only. Do not send arbitrary free text to the geocoder.
    if not re.fullmatch(r"[а-яёa-z]{2,36}(?:[- ][а-яёa-z]{1,30}){0,3}", name.strip(), re.IGNORECASE):
        return None
    candidates = [CITY_ALIASES.get(name.casefold(), name)]
    if name.endswith("е"):
        candidates.extend((name[:-1], name[:-1] + "а"))
    elif name.endswith("и"):
        candidates.extend((name[:-1] + "ь", name[:-1]))
    elif name.endswith("у"):
        candidates.extend((name[:-1] + "а", name[:-1]))
    elif name.endswith("а"):
        candidates.append(name[:-1])
    for candidate in dict.fromkeys(candidates):
        url = "https://geocoding-api.open-meteo.com/v1/search?" + urlencode({"name": candidate, "count": 8, "language": "ru", "countryCode": "RU"})
        try:
            results = fetch_json(url).get("results", [])
        except (OSError, ValueError, KeyError):
            return None
        russian = [item for item in results if item.get("country_code") == "RU" and all(key in item for key in ("name", "latitude", "longitude"))]
        match = next((item for item in russian if item["name"].casefold() == candidate.casefold()), None)
        if match:
            return match
    return None


def contextual_payout(question, history, selected=None):
    """Return a local calculator result for a clearly anchored payout follow-up."""
    text = question.casefold().replace("ё", "е")
    if asks_product_price(positive_choice_text(product_question(question,history))) or asks_for_product_catalog(question):
        return None
    current = claim_turn(question, history, stated_delay_duration_minutes)
    missing_carrier = explicitly_missing_carrier_proof(question)
    if current and not reports_used_limit(text) and (not changed_evidence(text) or missing_carrier):
        ids,minutes,assume=current
        # The scoped anchor can carry time to a newly named card. A current
        # explicit absence of proof must override every earlier assumption.
        assume = assume and not missing_carrier
        if not ids and selected in PRODUCTS:
            ids=[selected]
        if ids:
            prompt="Учебная выплата за задержку. " + ("Все остальные условия выполнены." if assume else "")
            handlers=build_assistant_tools("",None,None,prompt,product_context_id=ids[0] if len(ids)==1 else None)
            args={"event_type":"delay","delay_minutes":minutes}
            if missing_carrier:
                args["carrier_proof"]=False
            if len(ids)==1:
                result=handlers["calculate_demo_claim"](args)
            else:
                result=handlers["compare_demo_claims"](args)
            packet = calculation_packet(result,question,history)
            if packet:
                return {**packet,"mode_reason":"contextual_calculation"}
    if reports_used_limit(text) and payout_followup(question, history)[0] == "EVRO-SR":
        # Only reuse a known delay for this same Euroins discussion. Prior payment
        # is a premise reported by the user, not a lookup of payment/account history.
        answer = grounded_policy_reply(question, history, selected)
        minutes = known_delay_minutes(question, history)
        if answer and minutes is not None and 0 <= minutes <= 4320:
            calc = evaluate_product_claim("EVRO-SR", {"event_type":"delay", "delay_minutes":minutes, "previous_payout_paid":True})
            if calc["amount"] == 0:
                return {**local_packet(answer), "mode_reason":"contextual_calculation", "calculation":calc,
                        "citations":calc.get("citations", []), "source_status":"SIMULATED"}
    explicit = mentioned_product_ids(question)
    prior, old_assumption = payout_followup(question, history)
    match_price = PICK_PRICE.search(text)
    latest_duration = newer_duration_phrase(text)
    direct_comparison = re.search(r"\bпо (?:каждой|обеим) (?:карточк|страховк)\w*|\bпо (?:каждому|обоим) (?:полис|продукт|тариф)\w*", text)
    comparing = not explicit and (
        bool(direct_comparison) or bool(re.search(r"\b(?:по ним|по обеим|по обоим|по каждой|по каждому)\b", text)
        and prior_catalog(history))
    )
    if len(explicit) > 1 or (asks_product_price(text) and not (match_price or comparing)) or re.search(
        r"возврат|отмен|билет|багаж|пересад|гарант|удво|гостиниц|отел|расход", text
    ):
        return None
    if len(explicit) == 1 and prior and latest_duration:
        ids = explicit
    elif explicit:
        return None
    elif match_price and prior_catalog(history) and PAYOUT.search(text):
        pick = min if match_price.group(1).startswith("дешев") else max
        ids = [pick(PRODUCTS, key=lambda pid: PRODUCTS[pid]["price_rub"])]
    elif comparing and (PAYOUT.search(text) or re.search(r"сколько|какая сумма", text)):
        ids = list(PRODUCTS)
    elif prior and latest_duration:
        ids = [prior]
    elif selected in PRODUCTS and not list(recent_user_questions(history)) and latest_duration and PAYOUT.search(text):
        ids = [selected]
    else:
        return None
    # Do not recycle a duration or draft calculation from any earlier message.
    minutes = stated_delay_duration_minutes(latest_duration or question)
    if minutes is None or not 0 <= minutes <= 4320:
        return None
    new_evidence = changed_evidence(text)
    same_card = prior and ids == [prior]
    assume = not new_evidence and (other_conditions_met(text) or bool(
        same_card and old_assumption and (SAME_CONDITIONS.search(text) or latest_duration)
    ))
    calculation_prompt = "Учебная выплата за задержку."
    if assume:
        calculation_prompt += " Все остальные условия выполнены."
    handlers = build_assistant_tools("", None, None, calculation_prompt, product_context_id=ids[0] if len(ids) == 1 else None)
    arguments = {"event_type": "delay", "delay_minutes": minutes}
    if len(ids) == 1:
        result = handlers["calculate_demo_claim"]({**arguments,"product_id": ids[0]})
    else:
        result = handlers["compare_demo_claims"](arguments)
    calc = result.get("calculation")
    if not calc:
        return None
    text = chat_calculation_text(calc)
    if len(ids) == 1:
        text = PRODUCTS[ids[0]]["name"] + ": " + text
    return {**local_packet(text), "mode_reason":"contextual_calculation", "calculation":calc,
            "citations":result.get("citations", []), "source_status":"SIMULATED"}


def chat_payout(question, history, handlers, selected=None, *, use_history=True):
    topic = product_question(question, history)
    # A new price/catalog request must not inherit the duration from an older claim.
    if asks_product_price(topic) or asks_for_product_catalog(question):
        return None
    names = mentioned_product_ids(positive_choice_text(topic))
    # An independent new question must not inherit an old flight duration.
    minutes = stated_delay_duration_minutes(question)
    if minutes is None and use_history:
        prior, _ = payout_followup(question, history)
        if prior and (not names or names == [prior]):
            minutes = known_delay_minutes(question, history)
    if minutes is None:
        return None
    short_amount = re.search(r"скольк[оа]|скок|сумм|денег|дадут|начисл|выпл[ао]т|компенсац|итог|результат|расч[её]т", question.lower())
    demo_result = re.search(r"\b(?:како(?:й|в)\s+)?(?:учебн|предварительн|демо[- ]?модел)\w*[ -]+(?:результат|сумм)\w*", question.casefold())
    if not (asks_for_exact_payout(question) or names and (short_amount or demo_result or len(question.split()) <= 8)):
        return None
    pid = names[0] if len(names) == 1 else selected
    args = {"event_type": "delay", "delay_minutes": minutes}
    if carrier_confirmation_reported(question,history if use_history else None):
        args["carrier_proof"]=True
    if pid in PRODUCTS and len(names) < 2:
        args["product_id"] = pid
        return handlers["calculate_demo_claim"](args)
    return handlers["compare_demo_claims"](args)


def bind_calculator_output(result,product_id,inputs,*,policy=None):
    """Compare a calculator packet to this invocation's actual normalized inputs.

    The canonical implementation is pure: it is re-evaluated in process, without
    I/O, from the current payload (not from fields returned by a tool). This also
    catches otherwise valid old amounts when a user changes proof/conditions.
    """
    if not isinstance(result,dict):
        return None
    expected=(product_rules.evaluate_policy_product(policy,dict(inputs)) if policy else
              product_rules.evaluate_product_claim(product_id,dict(inputs)))
    keys=("product_id","model_id","rules_version","source_status","demo_only","delay_minutes",
          "status","amount","currency","limit","limit_currency","assessment","missing_fields")
    if any(key not in result or result[key]!=expected[key] for key in keys):
        return None
    # Return the reconstructed facts, not an arbitrary extra field from a tool.
    return expected


def calculation_packet(result,question,history):
    result=result or {}
    calc=_current_calculator_result(result.get("calculation"),question,history)
    if not calc:
        return None
    text=chat_calculation_text(calc)
    if calc.get("status")=="COMPARISON" and re.search(r"порог|почему.{0,65}(?:различ|отлич)",question.casefold()):
        comparisons=[]
        for item in calc.get("calculations",[]):
            product=PRODUCTS.get(item["product_id"])
            if not product:
                continue
            relation="от" if product["threshold_inclusive"] else "строго больше"
            inclusive=" включительно" if product["threshold_inclusive"] else ""
            comparisons.append(f"{product['name']} — {relation} {product['threshold_minutes']} минут{inclusive}")
        if comparisons:
            text="Пороги в демо: "+"; ".join(comparisons)+". Достижение порога само по себе не подтверждает выплату.\n"+text
    return {**local_packet(text),"calculation":calc,
            "citations":result.get("citations",[]),"source_status":"SIMULATED"}


def chat_calculation_text(result):
    if result.get("calculations"):
        return "\n".join(f"{PRODUCTS[c['product_id']]['name']}: {chat_calculation_text(c)}" for c in result["calculations"])
    text = result.get("explanation", "")
    if result.get("status") in {"NEED_INFO","MANUAL_REVIEW"} and result.get("product_id") in PRODUCTS:
        from backend.gigachat_client import unresolved_fallback
        return unresolved_fallback(result)
    return text


def build_assistant_tools(account_id: str, trip: dict | None, policy: dict | None, question: str, claim_request: dict | None = None, existing_calculation: dict | None = None, product_context_id: str | None = None, history: list[dict[str, str]] | None = None, displayed_weather: dict | None = None):
    trip_data = dict(trip) if trip and asks_for_trip_specific_context(question, history) else None
    policy_data = dict(policy) if policy else None
    selected_product_id = (policy_data or {}).get("product_id") if policy_data else product_context_id
    named_products = mentioned_product_ids(positive_choice_text(question))
    condition_text = question.lower().replace("ё", "е")
    assume_conditions = other_conditions_met(condition_text)

    def claim_payload(arguments):
        payload = dict(arguments)
        payload["mode"] = "DEMO"
        payload.pop("all_other_conditions_met", False)
        hypothetical = assume_conditions
        if hypothetical:
            for field, value in (("carrier_proof", True), ("territory_ok", True), ("previous_payout_paid", False), ("risk_included", True), ("period_ok", True), ("purchase_location_ok", True)):
                payload.setdefault(field, value)
        return payload, hypothetical

    def describe_assumptions(result, hypothetical):
        if not isinstance(result,dict) or not isinstance(result.get("explanation"),str) or not result["explanation"].strip():
            return None
        if hypothetical:
            result["hypothetical"] = True
            result["assumptions"] = ["Остальные условия считаются выполненными по условию вопроса; документы и остаток лимита не проверены."]
            result["explanation"] = "При допущении, что остальные условия выполнены: " + result["explanation"]
        return result

    def search_knowledge(arguments):
        query = str(arguments.get("query", "")).strip()[:180]
        # A model-generated query may narrow details but cannot replace the user's card.
        topic = product_question(question, history)
        if mentioned_product_ids(topic) or asks_product_price(topic) or asks_for_product_catalog(topic):
            query = topic
        selected = selected_product_id
        stored_legacy_plan = (policy_data or {}).get("plan_id") if not selected and not asks_for_product_catalog(query) else None
        legacy_plan = stored_legacy_plan if stored_legacy_plan in {"basic", "extended"} else None
        if legacy_plan:
            retrieved = retrieve_clauses(query, legacy_plan)
        else:
            retrieved = current_product_context_facts(query, selected)
            retrieved.extend(retrieve_current_help_clauses(query))
        unique = []
        seen = set()
        for item in retrieved:
            key = (item.get("rule_id"), item.get("source_document"))
            if key not in seen:
                seen.add(key)
                unique.append(item)
        return {"status": "FOUND" if unique else "NOT_FOUND", "source_status": "SIMULATED", "citations": unique[:12]}

    def trip_context(_arguments):
        if not trip_data:
            return {"status": "NOT_FOUND", "message": "В текущем обращении нет выбранной поездки."}
        result = public_trip(trip_data)
        if policy_data:
            product = get_product(policy_data.get("product_id"))
            result["selected_policy"] = {
                "product_id": policy_data.get("product_id"),
                "plan_id": policy_data.get("plan_id"),
                "price_rub": policy_data.get("price_rub"),
                "rules_version": policy_data.get("rules_version"),
                "product_name": product.get("name") if product else None,
                "demo_only": bool(policy_data.get("demo_only", 0)),
            }
        elif selected_product_id in PRODUCTS:
            product = get_product(selected_product_id)
            result["selected_product"] = {
                "product_id": selected_product_id,
                "product_name": product.get("name"),
                "price_rub": float(product["price_rub"]),
                "status": "Выбрана карточка для поездки; полис ещё не оформлен.",
            }
        result["flight_status"] = "Фактический статус рейса не проверен."
        return {"status": "FOUND", "source_status": "SIMULATED", "trip": result}

    def get_weather(arguments):
        city = str(arguments.get("city", "")).strip()[:80]
        raw_date = str(arguments.get("date", "")).strip()
        if displayed_weather is not None or trip_data and trip_data.get("departure_at") and (not city or city in {trip_data.get("origin"), trip_data.get("destination")}) and (not raw_date or raw_date in {str(trip_data.get("departure_at", ""))[:10], str(trip_data.get("arrival_at", ""))[:10]}):
            forecast = displayed_weather or selected_flight_weather(account_id, trip_data)
            public = _public_forecast(forecast)
            text = public["title"] + ". " + public["message"] + " " + public["recommendation"] + " " + public["notice"]
            for endpoint in forecast["airports"]:
                if endpoint.get("window_start"):
                    text += f" {endpoint['role']}: интервал {endpoint['window_start']} — {endpoint['window_end']}."
            return {**public, "source_status": forecast["status"], "citations": [{"rule_id": "WEATHER-FORECAST", "text": text, "source_document": forecast.get("source","Open-Meteo"), "source_version": "flight-window-v3"}]}
        target = None
        if raw_date:
            try:
                target = date.fromisoformat(raw_date)
            except ValueError:
                target = question_date(raw_date)
        if not target and trip_data:
            try:
                target = date.fromisoformat(str(trip_data.get("departure_date", "")))
            except ValueError:
                target = None
        if not city and trip_data:
            city = public_trip(trip_data)["destination"] or ""
        if not city or not target:
            return {"status": "NEED_INFO", "source_status": "NEED_INFO", "message": "Для прогноза нужны город и дата рейса."}
        place = resolve_question_city(city)
        if not place:
            return {"status": "CITY_UNAVAILABLE", "source_status": "UNAVAILABLE", "message": "Не удалось найти город в справочнике."}
        if target < date.today():
            return {"status": "PAST_DATE", "source_status": "UNAVAILABLE", "message": "Дата прогноза уже прошла."}
        if (target - date.today()).days > 15:
            return {"status": "NOT_YET_AVAILABLE", "source_status": "NOT_YET_AVAILABLE", "message": f"Прогноз для города {place['name']} на {target.isoformat()} ещё не опубликован."}
        url = "https://api.open-meteo.com/v1/forecast?" + urlencode({
            "latitude": place["latitude"], "longitude": place["longitude"],
            "daily": "temperature_2m_min,wind_gusts_10m_max,snowfall_sum",
            "forecast_days": 16, "timezone": "auto",
        })
        try:
            daily = fetch_json(url)["daily"]
            index = daily["time"].index(target.isoformat())
            temperature = daily["temperature_2m_min"][index]
            wind = daily["wind_gusts_10m_max"][index]
            snow = daily["snowfall_sum"][index]
            if any(value is None for value in (temperature, wind, snow)):
                raise ValueError("missing weather")
        except (OSError, KeyError, ValueError, IndexError, TypeError):
            return {"status": "UNAVAILABLE", "source_status": "UNAVAILABLE", "message": "Не удалось получить прогноз погоды."}
        text = f"{place['name']}, {target.isoformat()}: минимум {temperature:g} °C, порывы до {wind:g} км/ч, снег {snow:g} см. Прогноз не подтверждает задержку конкретного рейса."
        citation = {"rule_id": "WEATHER-FORECAST", "text": text, "source_document": "Open-Meteo", "source_version": target.isoformat()}
        return {"status": "LIVE", "source_status": "LIVE", "source": "Open-Meteo", "city": place["name"], "date": target.isoformat(), "temperature_min": temperature, "wind_gusts_max": wind, "snowfall": snow, "message": text, "citations": [citation]}

    def search_flights(arguments):
        origin_name = str(arguments.get("origin", "")).strip()[:80]
        destination_name = str(arguments.get("destination", "")).strip()[:80]
        try:
            target = date.fromisoformat(str(arguments.get("date", "")))
        except ValueError:
            target = question_date(str(arguments.get("date", "")))
        if not origin_name or not destination_name or not target:
            return {"status": "NEED_INFO", "source_status": "NEED_INFO", "message": "Для поиска расписания нужны города отправления и прибытия и дата."}
        if origin_name.casefold() == destination_name.casefold():
            return {"status": "INVALID_ROUTE", "source_status": "INVALID", "message": "Города отправления и прибытия должны различаться."}
        if target < date.today() or target > date.today() + timedelta(days=365):
            return {"status": "INVALID_DATE", "source_status": "INVALID", "message": "Укажите дату в пределах ближайшего года."}
        if not rasp.configured():
            return {"status": "UNAVAILABLE", "source_status": "UNAVAILABLE", "message": "Яндекс.Расписания не настроены, расписание сейчас получить нельзя."}
        origin = resolve_question_city(origin_name)
        destination = resolve_question_city(destination_name)
        if not origin or not destination:
            return {"status": "CITY_UNAVAILABLE", "source_status": "UNAVAILABLE", "message": "Один из городов не найден в справочнике."}
        try:
            airports = (rasp.has_airport(round(origin["latitude"], 4), round(origin["longitude"], 4)), rasp.has_airport(round(destination["latitude"], 4), round(destination["longitude"], 4)))
            if not all(airports):
                return {"status": "NO_AIRPORT", "source_status": "UNAVAILABLE", "message": "Для одного из городов не найден аэропорт."}
            with rasp.search_window():
                options = search_direct_flights(origin, destination, target)
        except (OSError, ValueError, KeyError, TypeError):
            return {"status": "UNAVAILABLE", "source_status": "UNAVAILABLE", "message": "Не удалось получить расписание."}
        citation = {"rule_id": "FLIGHT-SCHEDULE", "text": f"Расписание получено из Яндекс.Расписаний на {target.isoformat()}. Это не фактический статус рейса и не наличие билетов.", "source_document": "Яндекс.Расписания", "source_version": target.isoformat()}
        return {"status": "LIVE" if options else "EMPTY", "source_status": "LIVE", "source": "Яндекс.Расписания",
                "origin": origin["name"], "destination": destination["name"], "date": target.isoformat(),
                "flights": options[:5], "connections": [], "ticket_availability": "UNKNOWN",
                "message": CONNECTIONS_DISABLED if options else NO_DIRECT_FLIGHTS, "citations": [citation]}

    def search_official_sources(_arguments):
        # The model cannot make the external search provider see unrestricted text.
        sources = search_official(public_brief(question), limit=3)
        return {"status": "LIVE" if sources else "UNAVAILABLE", "source_status": "LIVE" if sources else "UNAVAILABLE", "sources": sources, "citations": sources, "message": "" if sources else "Подходящие официальные страницы не найдены."}

    def calculate_claim(arguments):
        requested_product = named_products[0] if len(named_products) == 1 else arguments.get("product_id") or selected_product_id
        if len(named_products) > 1:
            return {"status": "NEED_COMPARISON", "source_status": "NEED_INFO", "message": "В вопросе названы несколько карточек. Используй compare_demo_claims."}
        if arguments.get("product_id") and arguments["product_id"] not in PRODUCTS:
            return {"status": "INVALID_ARGUMENTS", "source_status": "INVALID", "message": "Неизвестная учебная карточка."}
        payload, hypothetical = claim_payload(arguments)
        reuse_calculation = (
            existing_calculation and claim_request and not hypothetical
            and requested_product == existing_calculation.get("product_id")
            and all(payload[key] == claim_request.get(key) for key in payload if key not in {"mode", "product_id"})
        )
        if reuse_calculation:
            return {"status": existing_calculation.get("status", "CALCULATED"), "source_status": "SIMULATED", "calculation": existing_calculation, "citations": [{"rule_id": "PROGRAM-CALCULATION", "text": json.dumps(existing_calculation, ensure_ascii=False, default=str), "source_document": existing_calculation.get("source_document", "server_calculator"), "source_version": existing_calculation.get("rules_version", "")}]}
        if not policy_data and requested_product not in PRODUCTS:
            return {"status": "NEED_INFO", "source_status": "NEED_INFO", "message": "Для расчёта сначала нужно выбрать учебный продукт для поездки."}
        event_type = str(arguments.get("event_type", "delay"))
        try:
            if requested_product in PRODUCTS and (not policy_data or requested_product != policy_data.get("product_id") or named_products or hypothetical):
                result = bind_calculator_output(evaluate_product_claim(requested_product,payload),requested_product,payload)
            elif policy_data.get("product_id"):
                result = bind_calculator_output(evaluate_policy_product(policy_data,payload),
                                                policy_data["product_id"],payload,policy=policy_data)
            else:
                minutes = payload.get("delay_minutes")
                delay_hours = minutes / 60 if isinstance(minutes, int) else 0
                result = evaluate_claim(
                    policy_data["plan_id"], event_type, delay_hours,
                    payload.get("expenses_rub", 0), payload.get("carrier_proof") is True,
                    payload.get("expense_documents") is True, delay_minutes=minutes,
                )
        except (ValueError, KeyError, TypeError) as error:
            return {"status": "INVALID_ARGUMENTS", "source_status": "INVALID", "message": str(error)}
        result = describe_assumptions(result, hypothetical)
        if result is None:
            return {"status":"INVALID_RESULT","source_status":"INVALID","message":"Учебный калькулятор не вернул подтверждённый результат."}
        citation = {"rule_id": "PROGRAM-CALCULATION", "text": json.dumps(result, ensure_ascii=False, default=str), "source_document": result.get("source_document", "server_calculator"), "source_version": result.get("rules_version", "")}
        return {"status": result.get("status", "CALCULATED"), "source_status": "SIMULATED", "calculation": result, "citations": [citation]}

    def compare_claims(arguments):
        if policy_data and len(named_products) < 2 and not re.search(r"сравн|обе|обоим|по каждой", condition_text):
            return {"status": "SELECTED_POLICY_ONLY", "source_status": "SIMULATED", "message": "Для выбранного полиса используй расчёт только по его карточке."}
        payload, hypothetical = claim_payload(arguments)
        payload["policy_active"] = True
        payload["version_confirmed"] = True
        calculations = []
        citations = []
        for product_id in PRODUCTS:
            evaluated=bind_calculator_output(evaluate_product_claim(product_id,payload),product_id,payload)
            result=describe_assumptions(evaluated,hypothetical)
            if result is None:
                return {"status":"INVALID_RESULT","source_status":"INVALID","message":"Учебный калькулятор не вернул результат для обеих карточек."}
            calculations.append(result)
            citations.append({
                "rule_id": f"{product_id}-PROGRAM-CALCULATION",
                "text": json.dumps(result, ensure_ascii=False, default=str),
                "source_document": result.get("source_document", "server_calculator"),
                "source_version": result.get("rules_version", ""),
            })
        comparison = {"status": "COMPARISON", "calculations": calculations, "demo_only": True}
        return {"status": "COMPARISON", "source_status": "SIMULATED", "calculation": comparison, "citations": citations}

    return {
        "search_project_knowledge": search_knowledge,
        "get_trip_context": trip_context,
        "get_weather_forecast": get_weather,
        "search_flight_schedule": search_flights,
        "search_official_information": search_official_sources,
        "calculate_demo_claim": calculate_claim,
        "compare_demo_claims": compare_claims,
    }


@router.post("/assistant/flight-advice", dependencies=[Depends(require_browser_request)])
@audited_turn
def flight_advice(body: FlightAdviceInput, request: Request = None):
    early, kind = classified_local_reply(body.question,body.history)
    if early:
        packet = author_public(local_packet(early),kind,question=body.question,history=body.history,
            consent=body.external_ai_consent,configured=gigachat_configured,admit=model_budget.admit,
            caller="ip:" + (request.client.host if request and request.client else "local"),
            handlers=lambda:build_assistant_tools("",None,None,body.question,history=body.history),
            facts=[],provider=gigachat_explain_with_tools)
        return {**packet, "source": "", "city": None, "date": None}
    # Preview is the same demo calculator surface, not a meteorology fallback
    # for financial questions. Independent of a guest's consent and provider.
    asks_duration=catalogue_payout_clarification(body.question,body.history)
    if asks_duration:
        packet=author_public(local_packet(asks_duration),"payout_missing_duration",question=body.question,history=body.history,
                consent=body.external_ai_consent,configured=gigachat_configured,admit=model_budget.admit,
                caller="ip:"+(request.client.host if request and request.client else "local"),handlers=lambda:{},
                facts=current_product_context_facts(product_question(body.question,body.history)),provider=gigachat_explain_with_tools)
        return {**packet,"source":"","city":None,"date":None}
    selected=None
    resolved=contextual_payout(body.question,body.history,selected)
    handlers_for_claim=lambda:build_assistant_tools("",None,None,body.question,history=body.history)
    if not resolved:
        estimated=chat_payout(body.question,body.history,handlers_for_claim(),selected)
        resolved=calculation_packet(estimated,body.question,body.history)
    if resolved:
        facts=current_product_context_facts(product_question(body.question,body.history))
        packet=author_public(resolved,CALCULATION,question=body.question,history=body.history,
                consent=body.external_ai_consent,configured=gigachat_configured,admit=model_budget.admit,
                caller="ip:"+(request.client.host if request and request.client else "local"),
                handlers=handlers_for_claim,facts=facts,provider=gigachat_explain_with_tools)
        return {**packet,"source":"","city":None,"date":None}
    if claim_turn(body.question,body.history,stated_delay_duration_minutes):
        packet=author_public(local_packet("Не могу подтвердить сумму по учебному калькулятору. Уточните карточку, длительность задержки и какие условия выполнены."),
                POLICY,question=body.question,history=body.history,consent=body.external_ai_consent,
                configured=gigachat_configured,admit=model_budget.admit,
                caller="ip:"+(request.client.host if request and request.client else "local"),
                handlers=lambda:{},facts=current_product_context_facts(product_question(body.question,body.history)),
                provider=gigachat_explain_with_tools)
        return {**packet,"source":"","city":None,"date":None}
    catalogue=product_question(body.question,body.history)
    cards=mentioned_product_ids(positive_choice_text(catalogue))
    catalogue_intent=asks_for_product_catalog(catalogue)
    verified_policy=grounded_policy_reply(body.question,body.history)
    if verified_policy or catalogue_intent or cards and asks_product_price(catalogue):
        answer=verified_policy or local_product_answer(list(PRODUCTS) if catalogue_intent else cards,catalogue)
        packet=author_public(local_packet(answer),POLICY,question=body.question,history=body.history,
                consent=body.external_ai_consent,configured=gigachat_configured,admit=model_budget.admit,
                caller="ip:"+(request.client.host if request and request.client else "local"),
                handlers=handlers_for_claim,facts=current_product_context_facts(catalogue),
                provider=gigachat_explain_with_tools)
        return {**packet,"source":"","city":None,"date":None}
    city_name = question_destination(body.question)
    place = resolve_question_city(city_name) if city_name else resolve_place(body.destination_id) if body.destination_id else None
    origin_name = question_origin(body.question)
    origin = resolve_question_city(origin_name) if origin_name else resolve_place(body.origin_id) if body.origin_id else None
    target = question_date(body.question) or body.departure_date
    trip = {
        "origin": origin.get("name") if origin else None,
        "destination": place.get("name") if place else None,
        "departure_date": target.isoformat() if target else None,
        "flight_number": None,
        "flight_source": "USER_SELECTED" if place else None,
    }
    handlers = build_assistant_tools("", trip, None, body.question,history=body.history)
    selected_handlers = {name: handlers[name] for name in ("search_project_knowledge", "get_trip_context", "get_weather_forecast", "search_flight_schedule", "search_official_information")}
    context = []
    if (trip.get("destination") or trip.get("departure_date")) and asks_for_trip_specific_context(body.question,body.history):
        context.append(trip_fact(trip, preview=True))
    elif place or origin or target:
        # Use the geocoder's canonical place names and validated date, not the
        # raw question. This also handles cities not in the small public lexicon.
        terms = [v for v in (origin.get("name") if origin else None,
                             place.get("name") if place else None,
                             target.isoformat() if target else None) if v]
        context.append({"rule_id": "PUBLIC-ROUTE-REQUEST", "text": "Маршрут/дата из запроса: " + " · ".join(terms),
                        "source_document": "справочник городов", "source_version": "v1"})
    if body.external_ai_consent and gigachat_configured():
        try:
            if not model_budget.admit("ip:" + (request.client.host if request and request.client else "local")):
                raise GigaChatError("Достигнут лимит внешних ответов.",reason="budget_limit")
            result = gigachat_explain_with_tools(
                body.question, selected_handlers, facts=context,history=body.history,
                function_names=list(selected_handlers),
            )
            sources = result.get("citations", [])
            weather = next((item for item in sources if item.get("rule_id") == "WEATHER-FORECAST"), None)
            schedule = next((item for item in sources if item.get("rule_id") == "FLIGHT-SCHEDULE"), None)
            tool_statuses = result.get("tool_statuses", [])
            source_status = "LIVE" if any(item.get("source_status") == "LIVE" for item in tool_statuses) else "UNAVAILABLE" if any(item.get("source_status") in {"UNAVAILABLE", "NOT_YET_AVAILABLE", "NEED_INFO"} for item in tool_statuses) else "SIMULATED"
            return {"answer": result["answer"], "mode": result.get("mode", "GIGACHAT"), "source_status": source_status, "source": "Open-Meteo" if weather else "Яндекс.Расписания" if schedule else "", "city": trip.get("destination"), "date": trip.get("departure_date"), "citations": sources, "tool_calls": result.get("tool_calls", []), "tool_statuses": tool_statuses}
        except GigaChatError as error:
            record(failure=error.reason)
    mode = "FALLBACK" if body.external_ai_consent and gigachat_configured() else "LOCAL"
    if re.search(r"расписани|найти рейс|найди рейс|какие (?:есть )?рейсы", body.question.lower()) and not re.search(r"прогноз|погод", body.question.lower()):
        schedule = handlers["search_flight_schedule"]({"origin": trip.get("origin") or "", "destination": trip.get("destination") or "", "date": trip.get("departure_date") or ""})
        flights = [f for f in schedule.get("flights", []) if f.get("number")]
        if flights:
            answer = "Прямые рейсы в расписании: " + "; ".join(f"{f['number']} · {f.get('departure', '')}" for f in flights[:5]) + ". Это не проверка фактического статуса или наличия билетов."
        else:
            answer = schedule.get("message") or "На указанный маршрут и дату в расписании не найдено вариантов."
        return {"answer": answer, "mode": mode, "source_status": schedule["source_status"], "source": schedule.get("source",""), "city": trip.get("destination"), "date": trip.get("departure_date"), "citations": schedule.get("citations", [])}
    weather_result = handlers["get_weather_forecast"]({"city": trip.get("destination") or "", "date": trip.get("departure_date") or ""})
    if weather_result.get("status") == "LIVE":
        answer = f"{weather_result['message']} Ближе к вылету проверьте расписание и фактический статус у перевозчика."
    else:
        answer = weather_result.get("message", "Не удалось получить прогноз. Уточните город и дату рейса.")
    return {"answer": answer, "mode": "FALLBACK" if body.external_ai_consent and gigachat_configured() else "LOCAL", "source_status": weather_result.get("source_status", "UNKNOWN"), "source": weather_result.get("source", ""), "city": weather_result.get("city", trip.get("destination")), "date": weather_result.get("date", trip.get("departure_date")), "citations": weather_result.get("citations", [])}


@router.post("/assistant", dependencies=[Depends(require_browser_request)])
@audited_turn
def assistant(body: AssistantInput, account_id: str = Depends(user_id)):
    with database() as connection:
        trip = connection.execute("""SELECT id,origin,destination,departure_date,flight_number,flight_source,itinerary_json,origin_airport,destination_airport,origin_lat,origin_lon,destination_lat,destination_lon,departure_at,arrival_at,checkout_completed FROM trips WHERE id=? AND user_id=?""", (body.trip_id, account_id)).fetchone()
        policy = connection.execute("SELECT plan_id,product_id,price_rub,rules_version,model_id,demo_only FROM product_policies WHERE trip_id=? AND user_id=?", (body.trip_id, account_id)).fetchone()
    if not trip:
        raise HTTPException(404, "Поездка не найдена.")
    question = body.question.strip()
    # Narrow UI action: never turn arbitrary input into a contextual query.
    if body.entry_point == "widget_benefit" and question in {"Почему мне это полезно?", "Почему страховка полезна для моей поездки?"}:
        question = "Почему страховка полезна для моей поездки?"
    def confirmed(packet, kind, extra=(), no_tools=False):
        selected = (dict(policy).get("product_id") if policy else body.product_id)
        facts = list(extra)
        if kind in {POLICY,CALCULATION}:
            facts += current_product_context_facts(product_question(question,body.history),selected)
        return author_public(packet,kind,question=question,history=body.history,consent=body.external_ai_consent,
            configured=gigachat_configured,admit=model_budget.admit,caller="user:"+account_id,
            handlers=lambda:{} if no_tools else build_assistant_tools(account_id,dict(trip),dict(policy) if policy else None,question,
                existing_calculation=packet.get("calculation"),product_context_id=selected,history=body.history),
            facts=facts,provider=gigachat_explain_with_tools)

    early, kind = classified_local_reply(question, body.history, bool(body.product_id or policy))
    if early == CONNECTIONS_DISABLED:
        return {**local_packet(early), "mode_reason": "direct_only"}
    visible_widget = body.weather_visible is True and bool(body.weather_snapshot_id)
    anchored_widget = widget_reference(question,body.history) or bool(visible_widget and
        (weather_followup_kind(question) or re.fullmatch(r"(?:а )?почему (?:рекомендуете|советуете|предлагаете)[?.! ]*",question.casefold())))
    # Generic guidance normally does not attach a trip or lookup. Only if the
    # user addresses the displayed rating/its implications and the UI has a
    # snapshot do we replace it with an owned, exact forecast explanation.
    if anchored_widget and (early==SCOPE or kind=="guidance" and visible_widget
                            and displayed_rating_status_question(question)):
        early,kind=None,None
    short_payout = re.fullmatch(r"(?:а )?сколько (?:я )?получу(?: рублей)?[ ,]+(?:если )?(?:будет )?\d{1,3} ?(?:час(?:а|ов)?|минут(?:у|ы)?)[?!. ]*", question, re.I)
    if trip["itinerary_json"] and (short_payout or not (early and kind is None) or (early != PRIVATE and re.search(r"стыков|пересад|между (?:рейсами|сегментами)",question,re.I))):
        # A connecting itinerary has no per-segment claims or selected policy. Do
        # not fall through to the direct-flight engine, even on a short follow-up.
        itinerary_record = json.loads(trip["itinerary_json"])
        legs = itinerary_record["legs"]
        def topic(text):
            weather = bool(re.search(r"погод|прогноз|ветер|туман|снег|метео|видимост|порыв|температур|осадк|гроз|облач",text,re.I))
            insurance = bool(re.search(r"страх|полис|покры|выплат|компенсац|альф|евро.?инс|положен|получу|получить.{0,15}руб|заплат|возмест|тариф|карт[оа]чк",text,re.I))
            if weather:
                return "both" if insurance else "weather"
            if insurance or re.search(r"риск|задерж|опозд",text,re.I):
                return "insurance"
            if re.search(r"пересад|стыков|участ|сегмент|маршрут|рейс|прил[её]т|вылет|аэропорт|сколько ждать",text,re.I):
                return "route"
            return None
        # Exact multi-leg timetables and unsupported cross-leg coverage/weather are
        # server readouts. Keep these out of model composition until every segment
        # and capability can be validated without losing itinerary information.
        def connected(answer):
            return {**local_packet(answer),"mode_reason":"connection_record"}
        current = topic(question)
        # «А если 6 часов?» needs the context of the latest user request, not
        # an inferred standalone Alfa calculation.
        if not current and len(question.split()) <= 12 and re.search(r"^(?:а |если |тогда |то есть )|час|минут|рубл|евро", question.strip(), re.I):
            current = next((topic(t["content"]) for t in reversed(body.history or []) if t.get("role")=="user" and topic(t.get("content",""))),None)
        if current == "both":
            return connected(CONNECTION_WEATHER_NOTICE + " " + CONNECTION_INSURANCE_NOTICE)
        if current == "insurance" or (body.claim_request or body.product_id) and current!="weather":
            return connected(CONNECTION_INSURANCE_NOTICE + " Расписание не подтверждает задержку или пропущенную пересадку.")
        if current == "weather":
            return connected(CONNECTION_WEATHER_NOTICE)
        if current == "route":
            labels = []
            for i, leg in enumerate(legs):
                labels.append(f"{leg['number']}: {leg['origin_airport']} ({leg['departure']}) → {leg['destination_airport']} ({leg['arrival']})")
                if i < len(legs)-1:
                    labels.append(f"пересадка: {itinerary_record['layovers_minutes'][i]} мин")
            return connected(f"Пересадок: {len(legs)-1}. " + "; ".join(labels) + ". Указано местное время по расписанию.")
        if early and kind in ("navigation","guidance"):
            return confirmed(local_packet(early),kind)
        return connected("Для этого маршрута могу показать рейсы, аэропорты и время пересадки. " + CONNECTION_INSURANCE_NOTICE)
    if early:
        return confirmed(local_packet(early), kind)
    if historical_connection(trip):
        return {**local_packet(CONNECTIONS_DISABLED), "mode_reason": "connection_record"}
    asks_duration=catalogue_payout_clarification(question,body.history)
    if asks_duration and not body.claim_request:
        return confirmed(local_packet(asks_duration),"payout_missing_duration",
                         current_product_context_facts(product_question(question,body.history)),no_tools=True)
    trip_data = dict(trip)
    policy_data = dict(policy) if policy else None
    selected_product_id = (policy_data or {}).get("product_id") if policy_data else body.product_id
    if re.search(r"какая (?:у меня |здесь |выбрана |оформлена )(?:выбрана |оформлена )?страховка|(?:выбра[нл]|оформлен).{0,18}(?:полис|страхов)|(?:полис|страховк).{0,20}(?:выбран|оформлен)|есть ли у меня страховка", question.casefold()) and not mentioned_product_ids(question):
        selected = get_product(selected_product_id) if selected_product_id in PRODUCTS else None
        if selected:
            prefix = "Для поездки оформлена учебная карточка" if policy_data else "Вы выбрали карточку, но ещё не оформили её:"
            return confirmed(local_packet(f"{prefix} «{selected['name']}»."),"selection",[{"rule_id":"SELECTION","source_document":"trip","state":{"product":selected_product_id,"issued":bool(policy_data)},"text":json.dumps({"product":selected["name"],"issued":bool(policy_data)},ensure_ascii=False)}],no_tools=True)
        if not policy_data:
            return confirmed(local_packet("Поездка оформлена без страховки." if trip_data["checkout_completed"] else "Страховка ещё не выбрана. Сравните условия двух карточек перед оформлением."),"selection",[{"rule_id":"SELECTION","source_document":"trip","state":{"product":None,"issued":False,"checkout_completed":bool(trip_data["checkout_completed"])},"text":json.dumps({"product":None,"checkout_completed":bool(trip_data["checkout_completed"])})}],no_tools=True)
    if not body.claim_request and (not policy_data or policy_data.get("product_id") in PRODUCTS):
        resolved = contextual_payout(question, body.history, selected_product_id)
        if resolved:
            return confirmed(resolved, CALCULATION)
        answer = grounded_policy_reply(question, body.history, selected_product_id)
        if answer:
            return confirmed(local_packet(answer), POLICY)
    # A visible snapshot can answer a question about this rating even if the caller
    # names "the card" rather than "my flight". Never attach a snapshot to general
    # meteorology, product questions, or unrelated navigation.
    weather_context = anchored_widget or bool(
        body.weather_visible and body.weather_snapshot_id
        and re.search(r"погод|виджет|прогноз|видимост|уровень риска",question.casefold())
        and not re.search(r"вообще|обычно|в целом|что такое|страх|полис|выплат",question.casefold()))
    context_facts = []
    context_facts.append({
        "rule_id": "WEATHER-INSURANCE-BOUNDARY",
        "text": "Погодная подсказка помогает сравнить страховки до выбора. Прогноз не подтверждает задержку и сам по себе не даёт права на выплату. Объясняя пользу, опирайся на условия доступных карточек и подтверждение события. Не обещай выплату из-за снега или ветра и не определяй её самостоятельно.",
        "source_document": "product_documentation", "source_version": "weather-advice-v1",
    })
    if weather_context or asks_for_trip_specific_context(question, body.history):
        context_facts.append(trip_fact(trip_data))
    weather_fact = displayed_weather = None
    if (weather_context or asks_for_trip_specific_context(question, body.history)) and (
        weather_context or asks_for_insurance_benefit(question) or asks_about_recommendation(question)
        or widget_reference(question, body.history) or re.search(r"погод|видимост|прогноз|рекомендац|риск", question.lower())
    ):
        if body.weather_visible is False and not body.weather_snapshot_id:
            return confirmed({**local_packet("Откройте погодную оценку нужного рейса, чтобы сверить рекомендацию."),"mode_reason":"no_displayed_weather"},"unavailable",[{"rule_id":"WIDGET-STATE","source_document":"widget","text":"weather_snapshot_available=false; provider_status=UNAVAILABLE"}],no_tools=True)
        displayed_weather = None if body.weather_visible and not body.weather_snapshot_id else selected_flight_weather(account_id, trip_data, snapshot_id=body.weather_snapshot_id)
        if displayed_weather is None or body.weather_visible and not body.weather_snapshot_id:
            question_is_widget=bool(anchored_widget or visible_widget and weather_context)
            answer="Не могу сверить показанную оценку. Обновите прогноз выбранного рейса."
            kind="weather_snapshot_unavailable" if question_is_widget else "unavailable"
            if question_is_widget and weather_followup_kind(question)=="status":
                answer += " Погодная оценка не гарантирует вылет или прилёт вовремя."
            return confirmed({**local_packet(answer),"mode_reason":"snapshot_unavailable"},kind,[{
                "rule_id":"WIDGET-STATE","source_document":"widget",
                "text":"weather_snapshot_available=false; provider_status=UNAVAILABLE. Предложи обновить виджет. Оценка не гарантирует расписание."
            }],no_tools=True)
        weather_fact = selected_weather_fact(displayed_weather)
        subject = weather_followup_kind(question)
        if subject and anchored_widget:
            bounds = "Прогноз не подтверждает задержку или отмену. Фактический статус проверьте на табло аэропорта или у авиакомпании."
            if subject == "status":
                if displayed_rating_status_question(question):
                    level=weather_fact.get("weather_level")
                    summary={"LOW":"В показанном прогнозе низкий погодный риск.",
                             "MEDIUM":"В показанном прогнозе средний погодный риск.",
                             "HIGH":"В показанном прогнозе высокий погодный риск."}
                    answer=summary.get(level,"По показанному прогнозу недостаточно данных об уровне риска.")+" "+bounds
                else:
                    answer=bounds
            elif subject == "airport_comparison" and re.search(r"видимост", question.casefold()):
                measures = [(public_airport(a.get("airport")) or a.get("role") or "аэропорт", a.get("metrics",{}).get("visibility"))
                            for a in displayed_weather.get("airports", [])[:2]]
                measures = [(label, value) for label,value in measures if isinstance(value, (int, float))]
                answer = ("Видимость по прогнозу: " + "; ".join(f"{label} — {value:g} м" for label,value in measures) + ". "
                          if measures else "Данных о видимости в аэропортах недостаточно. ")
                if len(measures) < 2 and measures:
                    answer += "Для второго аэропорта нет сопоставимого значения. "
                answer += bounds
            else:
                roles = list(dict.fromkeys(a.get("role") for a in displayed_weather.get("airports", []) if a.get("risk_factors") and a.get("role")))
                lead = ("Погодный фактор отмечен на этапе «" + roles[0].lower() + "». " if len(roles) == 1 else "")
                answer = lead + weather_fact["weather_evidence"] + " " + bounds
            return confirmed({**local_packet(answer), "mode_reason":"displayed_weather_followup", "citations":[weather_fact]}, WEATHER,[trip_fact(trip_data)],no_tools=True)
        weather_fact["include_benefit"] = bool(
            re.search(r"страх|полис|выплат|компенсац|рекомендуете|советуете|предлагаете", question.casefold())
            or re.fullmatch(r"(?:а )?(?:почему|зачем|чем) (?:мне )?это (?:полезно|нужно)[?!. ]*", question.casefold())
        )
        context_facts.append(weather_fact)
    contextual_question = product_question(question, body.history)
    if not mentioned_product_ids(contextual_question) and not asks_product_price(contextual_question):
        contextual_question = contextualize_question(question, body.history)
    if policy_data and not policy_data.get("product_id") and not asks_for_product_catalog(question):
        context_facts.extend(retrieve_clauses(contextual_question, policy_data.get("plan_id")))
    else:
        context_facts.extend(current_product_context_facts(contextual_question, selected_product_id))
        context_facts.extend(retrieve_current_help_clauses(contextual_question))
    if selected_product_id in PRODUCTS and not policy_data and asks_for_trip_specific_context(question, body.history):
        product = get_product(selected_product_id)
        context_facts.append({
            "rule_id": "SELECTED-PRODUCT-CONTEXT",
            "text": f"Пользователь выбрал карточку «{product['name']}» для этой поездки. Это выбор карточки, а не подтверждение оформления полиса.",
            "source_document": "user_selection", "source_version": product["rules_version"],
        })
    calculation = None
    if body.claim_request and not (asks_product_price(contextual_question) or asks_for_product_catalog(question)):
        if not policy:
            raise HTTPException(409, "Сначала выберите учебный тариф для этой поездки.")
        request_data = body.claim_request.model_dump(exclude_none=True)
        if policy["product_id"]:
            try:
                calculation=bind_calculator_output(evaluate_policy_product(policy,request_data),
                                                  policy["product_id"],request_data,policy=policy)
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
            if calculation:
                context_facts.append({"rule_id":"PROGRAM-CALCULATION","text":json.dumps(calculation,ensure_ascii=False),
                    "source_document":calculation["source_document"],"source_version":calculation["rules_version"]})
        else:
            calculation = evaluate_claim(policy["plan_id"], body.claim_request.event_type, body.claim_request.delay_hours, body.claim_request.expenses_rub, body.claim_request.carrier_confirmed, body.claim_request.expense_documents, delay_minutes=body.claim_request.delay_minutes)
    named_products = mentioned_product_ids(question)
    # A previous hypothetical duration must not replace the freshly submitted form.
    delay_minutes = known_delay_minutes(question, None if body.claim_request else body.history)
    if calculation and (
        len(named_products) == 1 and named_products[0] != calculation.get("product_id")
        or delay_minutes is not None and delay_minutes != calculation.get("delay_minutes")
    ):
        calculation = None
        context_facts = [fact for fact in context_facts if fact.get("rule_id") != "PROGRAM-CALCULATION"]
    handlers = build_assistant_tools(account_id, trip_data, policy_data, question, body.claim_request.model_dump(exclude_none=True) if body.claim_request else None, calculation, selected_product_id, body.history, displayed_weather)
    estimate = chat_payout(question, body.history, handlers, selected_product_id, use_history=not body.claim_request)
    estimated_packet=calculation_packet(estimate,question,body.history)
    question_calculation=estimated_packet.get("calculation") if estimated_packet else None
    if estimated_packet and not body.claim_request and not weather_fact:
        return confirmed(estimated_packet, CALCULATION)
    if not estimated_packet and not calculation and not body.claim_request and not weather_fact and claim_turn(
            question,body.history,stated_delay_duration_minutes):
        return confirmed(local_packet("Калькулятор не подтвердил сумму для текущего случая. Уточните страховую карточку, длительность задержки и выполненные условия."),POLICY,no_tools=True)
    if question_calculation and (question_calculation.get("hypothetical") or question_calculation.get("status") == "COMPARISON" and all(c.get("hypothetical") for c in question_calculation.get("calculations", []))):
        calculation = question_calculation
        context_facts = [f for f in context_facts if f.get("rule_id") != "PROGRAM-CALCULATION"] + estimate["citations"]
    configured = gigachat_configured() if body.external_ai_consent else False
    mode, reason = "LOCAL", ("not_configured" if body.external_ai_consent else "no_consent")
    if weather_fact:
        # Widget explanations need no independent city/day lookup, browsing or claims tool.
        if weather_fact["include_benefit"]:
            allowed = {"get_trip_context","get_weather_forecast","search_project_knowledge"}
        else:
            # A weather question isn't a sales prompt; don't send prices or the account's card.
            allowed = {"get_weather_forecast"}
            context_facts = [f for f in context_facts if f["rule_id"] in {"SELECTED-FLIGHT-WEATHER","SELECTED-TRIP-CONTEXT"}]
        handlers = {k:v for k,v in handlers.items() if k in allowed}
    if calculation:
        # A previously computed result is immutable during its explanation.
        handlers = {name: handler for name,handler in handlers.items()
                    if name not in {"calculate_demo_claim","compare_demo_claims"}}
    if body.external_ai_consent and configured:
        mode, reason = "FALLBACK", "provider_unavailable"
        try:
            if not model_budget.admit("user:" + account_id):
                reason = "budget_limit"
                raise GigaChatError("Достигнут лимит внешних ответов.",reason="budget_limit")
            result = gigachat_explain_with_tools(question, handlers, history=body.history, facts=context_facts, claim_result=calculation)
            return {"mode": result.get("mode", "GIGACHAT"), "mode_reason": result.get("mode_reason") or {"GIGACHAT":"provider_answer", "FALLBACK":"validation", "LOCAL":"local_rule"}.get(result.get("mode","GIGACHAT")), "answer": result["answer"], "citations": result.get("citations", []), "calculation": calculation or result.get("calculation"), "tool_calls": result.get("tool_calls", []), "tool_statuses": result.get("tool_statuses", [])}
        except GigaChatError as error:
            reason = error.reason
            record(failure=reason)
    calculation = question_calculation or calculation
    if calculation:
        answer = chat_calculation_text(calculation)
        return {"mode": mode, "mode_reason": reason, "answer": answer, "citations": context_facts, "calculation": calculation, "tool_calls": []}
    available = [pid for pid in PRODUCTS if any(fact["rule_id"] == f"{pid}-PRODUCT" for fact in context_facts)]
    answer = conversational_answer(question) or project_scope_reply(question, body.history, bool(available))
    if not answer:
        if available:
            answer = local_product_answer(available, contextual_question)
        else:
            legacy = policy_data and policy_data.get("plan_id") in {"basic", "extended"} and not policy_data.get("product_id")
            facts = retrieve_clauses(question, policy_data["plan_id"]) if legacy else retrieve_current_help_clauses(contextual_question)
            answer = " ".join(item["text"] for item in facts[:3] if item["rule_id"] != "HELP-SCOPE") or "Уточните, что нужно узнать: условия полиса, как оформить поездку или расчёт выплаты?"
    trip_answer = local_trip_answer(question, trip_data, body.history)
    if trip_answer:
        answer = trip_answer
    elif asks_for_insurance_benefit(question) and asks_for_trip_specific_context(question, body.history):
        answer = local_trip_benefit_answer(trip_data, selected_product_id)
    if weather_fact:
        # Facts, source and windows are rendered from the same immutable snapshot as the widget.
        answer = weather_fact["weather_evidence"]
        if weather_fact["include_benefit"]:
            answer += " " + local_trip_benefit_answer(trip_data, selected_product_id)
        answer += " Прогноз не подтверждает задержку или отмену рейса."
    return {"mode": mode, "mode_reason": reason, "answer": answer, "citations": context_facts, "calculation": None, "tool_calls": []}
