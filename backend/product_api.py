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
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import HTTPSHandler, ProxyHandler, Request as UrlRequest, build_opener

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field, model_validator

from backend.mvp_rules import delay_minutes_from_hours, evaluate_claim
from backend.mvp_knowledge import airspace_refund_answer, conversational_answer, mentioned_plan, retrieve_clauses
from backend.gigachat_client import GigaChatError, configured as gigachat_configured, explain as gigachat_explain, explain_general as gigachat_explain_general, explain_calculation as gigachat_explain_calculation, explain_weather as gigachat_explain_weather
from backend import rasp
from backend.product_rules import PRODUCTS, evaluate_policy_product, get_product, local_product_answer, product_facts, public_product
from backend.ticket_prices import estimate_ticket_price_rub, known_city_coordinates


DATABASE = Path(__file__).resolve().parent.parent / "data" / "product.sqlite3"
router = APIRouter(prefix="/api/v2")
LOGIN_PATTERN = re.compile(r"^[a-z0-9._-]{3,30}$")
FLIGHT_PATTERN = re.compile(r"^[A-Z0-9А-ЯЁ-]{2,12}$")
PLANS = {"basic": 390, "extended": 790}
SESSION_AGE = 7 * 24 * 3600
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
    with database() as connection:
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY, login TEXT NOT NULL UNIQUE,
                salt TEXT NOT NULL, password_hash TEXT NOT NULL, created_at TEXT NOT NULL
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


@router.post("/auth/register", dependencies=[Depends(require_browser_request)])
def register(body: Credentials, request: Request, response: Response):
    login = body.login.strip().lower()
    if not LOGIN_PATTERN.fullmatch(login):
        raise HTTPException(422, "Логин: 3–30 латинских букв, цифр, точек или дефисов.")
    salt = secrets.token_hex(16)
    account_id = secrets.token_hex(16)
    try:
        with database() as connection:
            connection.execute(
                "INSERT INTO users VALUES (?,?,?,?,?)",
                (account_id, login, salt, password_hash(body.password, salt), datetime.now(timezone.utc).isoformat()),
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
def logout(request: Request, response: Response, account_id: str = Depends(user_id)):
    token = request.cookies.get("product_session", "")
    with database() as connection:
        connection.execute("DELETE FROM sessions WHERE token_hash=? AND user_id=?", (hashlib.sha256(token.encode()).hexdigest(), account_id))
    response.delete_cookie("product_session", path="/")
    return {"ok": True}


def fetch_json(url: str) -> dict:
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context()))
    with opener.open(UrlRequest(url, headers={"Accept": "application/json"}), timeout=8) as response:
        return json.load(response)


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


def resolve_place(place_id: int) -> dict:
    url = "https://geocoding-api.open-meteo.com/v1/get?" + urlencode({"id": place_id, "language": "ru"})
    try:
        place = fetch_json(url)
        if place.get("id") != place_id or place.get("country_code") != "RU" or not all(key in place for key in ("name", "latitude", "longitude")):
            raise ValueError("missing location")
        return place
    except (OSError, ValueError, KeyError) as error:
        raise HTTPException(422, "Выберите город из найденных вариантов.") from error


class TripInput(BaseModel):
    origin_id: int
    destination_id: int
    departure_date: date
    flight_number: str = Field(min_length=2, max_length=12)
    schedule_selected: bool = False
    passenger_count: int = Field(default=1, ge=1, le=9)
    flight_class: str = Field(default="Эконом", pattern="^(Эконом|Бизнес|Первый)$")


@router.get("/flights")
def flights(origin_id: int, destination_id: int, departure_date: date):
    if origin_id == destination_id:
        raise HTTPException(422, "Город вылета и прилёта должны различаться.")
    if departure_date < date.today() or departure_date > date.today() + timedelta(days=365):
        raise HTTPException(422, "Укажите дату в пределах ближайшего года.")
    if not rasp.configured():
        return {"status": "UNAVAILABLE", "flights": [], "connections": [], "message": "Поиск рейсов пока недоступен. Попробуйте позже."}
    origin = resolve_place(origin_id)
    destination = resolve_place(destination_id)
    ticket_price = estimate_ticket_price_rub(origin, destination)
    try:
        options = rasp.search(origin, destination, departure_date)
        connections = [] if options else rasp.search_connections(origin, destination, departure_date)
    except (OSError, ValueError, KeyError) as error:
        raise HTTPException(503, "Расписание временно недоступно. Попробуйте позже.") from error
    for flight in options:
        flight["price_estimate_rub"] = ticket_price
    for connection in connections:
        connection["price_estimate_rub"] = ticket_price
    return {
        "status": "LIVE",
        "flights": options,
        "connections": connections,
        "price_estimate": {
            "amount_rub": ticket_price,
            "kind": "DEMO_ESTIMATE",
            "per_passenger": True,
            "message": "Ориентир рассчитан по расстоянию между городами и не является ценой авиакомпании.",
        },
        "message": "Расписание предоставлено сервисом Яндекс.Расписания. Цены билетов сервис не передаёт; показан ориентир для демо.",
    }


@router.post("/trips", dependencies=[Depends(require_browser_request)])
def create_trip(body: TripInput, account_id: str = Depends(user_id)):
    if body.origin_id == body.destination_id:
        raise HTTPException(422, "Город вылета и прилёта должны различаться.")
    if body.departure_date < date.today() or body.departure_date > date.today() + timedelta(days=365):
        raise HTTPException(422, "Укажите дату в пределах ближайшего года.")
    flight_number = re.sub(r"\s+", "", body.flight_number).upper()
    if not FLIGHT_PATTERN.fullmatch(flight_number):
        raise HTTPException(422, "Проверьте номер рейса.")
    origin = resolve_place(body.origin_id)
    destination = resolve_place(body.destination_id)
    flight_source = "MANUAL"
    selected_flight = None
    if body.schedule_selected:
        if not rasp.configured():
            raise HTTPException(503, "Расписание сейчас недоступно. Введите номер рейса из билета вручную.")
        try:
            options = rasp.search(origin, destination, body.departure_date)
        except (OSError, ValueError, KeyError) as error:
            raise HTTPException(503, "Не удалось проверить выбранный рейс. Попробуйте позже.") from error
        selected_flight = next((option for option in options if re.sub(r"\s+", "", option["number"]).upper() == flight_number), None)
        if not selected_flight:
            raise HTTPException(422, "Выбранного рейса нет в полученном расписании. Обновите поиск.")
        flight_source = "YANDEX_RASP"
    trip_id = secrets.token_hex(16)
    ticket_price = estimate_ticket_price_rub(origin, destination)
    trip = {
        "id": trip_id, "origin": origin["name"], "destination": destination["name"],
        "departure_date": body.departure_date.isoformat(), "flight_number": flight_number,
        "flight_source": flight_source, "checkout_completed": False,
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
        connection.execute(
            "INSERT INTO trips (id,user_id,origin,destination,destination_lat,destination_lon,departure_date,flight_number,created_at,flight_source,origin_lat,origin_lon,carrier,departure_at,arrival_at,origin_airport,destination_airport,ticket_price_estimate_rub,passenger_count,flight_class) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (trip_id, account_id, trip["origin"], trip["destination"], destination["latitude"], destination["longitude"], trip["departure_date"], flight_number, datetime.now(timezone.utc).isoformat(), flight_source, trip["origin_lat"], trip["origin_lon"], trip["carrier"], trip["departure_at"], trip["arrival_at"], trip["origin_airport"], trip["destination_airport"], ticket_price, body.passenger_count, body.flight_class),
        )
    return trip


@router.get("/trips")
def list_trips(account_id: str = Depends(user_id)):
    with database() as connection:
        rows = connection.execute(
            "SELECT t.id,t.origin,t.destination,t.origin_lat,t.origin_lon,t.destination_lat,t.destination_lon,t.departure_date,t.flight_number,t.flight_source,t.checkout_completed,t.carrier,t.departure_at,t.arrival_at,t.origin_airport,t.destination_airport,t.ticket_price_estimate_rub,t.passenger_count,t.flight_class,p.id AS policy_id,p.plan_id,p.product_id,p.model_id,p.rules_version,p.demo_only FROM trips t LEFT JOIN product_policies p ON p.trip_id=t.id WHERE t.user_id=? ORDER BY t.created_at DESC",
            (account_id,),
        ).fetchall()
    trips = [dict(row) for row in rows]
    legacy = next((trip for trip in trips if trip["checkout_completed"] and not trip["ticket_price_estimate_rub"]), None)
    if legacy:
        try:
            with ThreadPoolExecutor(max_workers=2) as executor:
                origin_future = executor.submit(resolve_question_city, legacy["origin"])
                destination_future = executor.submit(resolve_question_city, legacy["destination"])
                origin = origin_future.result()
                destination = destination_future.result()
            origin = origin or known_city_coordinates(legacy["origin"])
            destination = destination or known_city_coordinates(legacy["destination"]) or {"latitude": legacy["destination_lat"], "longitude": legacy["destination_lon"]}
            if origin and destination:
                estimate = estimate_ticket_price_rub(origin, destination)
                with database() as connection:
                    connection.execute(
                        "UPDATE trips SET origin_lat=?,origin_lon=?,ticket_price_estimate_rub=? WHERE id=? AND user_id=? AND ticket_price_estimate_rub IS NULL",
                        (origin["latitude"], origin["longitude"], estimate, legacy["id"], account_id),
                    )
                legacy["origin_lat"] = origin["latitude"]
                legacy["origin_lon"] = origin["longitude"]
                legacy["ticket_price_estimate_rub"] = estimate
        except (OSError, ValueError, KeyError, TypeError):
            pass
    legacy_schedule = next((trip for trip in trips if trip["checkout_completed"] and trip["flight_source"] == "YANDEX_RASP" and (not trip["departure_at"] or not trip["arrival_at"] or not trip["carrier"])), None)
    if legacy_schedule and rasp.configured():
        origin_coordinates = known_city_coordinates(legacy_schedule["origin"])
        destination_coordinates = {"latitude": legacy_schedule["destination_lat"], "longitude": legacy_schedule["destination_lon"]}
        if not origin_coordinates and legacy_schedule["origin_lat"] is not None and legacy_schedule["origin_lon"] is not None:
            origin_coordinates = {"latitude": legacy_schedule["origin_lat"], "longitude": legacy_schedule["origin_lon"]}
        if origin_coordinates and destination_coordinates["latitude"] is not None and destination_coordinates["longitude"] is not None:
            try:
                options = rasp.search(origin_coordinates, destination_coordinates, date.fromisoformat(legacy_schedule["departure_date"]))
                flight_number = re.sub(r"\s+", "", legacy_schedule["flight_number"]).upper()
                match = next((option for option in options if re.sub(r"\s+", "", option["number"]).upper() == flight_number), None)
                if match:
                    with database() as connection:
                        connection.execute(
                            "UPDATE trips SET carrier=?,departure_at=?,arrival_at=?,origin_airport=?,destination_airport=? WHERE id=? AND user_id=?",
                            (match.get("carrier", ""), match.get("departure", ""), match.get("arrival", ""), match.get("origin_airport", ""), match.get("destination_airport", ""), legacy_schedule["id"], account_id),
                        )
                    for field in ("carrier", "departure_at", "arrival_at", "origin_airport", "destination_airport"):
                        legacy_schedule[field] = match.get(field, "")
            except (OSError, ValueError, KeyError, TypeError):
                pass
    return {"trips": trips}


@router.post("/trips/{trip_id}/complete", dependencies=[Depends(require_browser_request)])
def complete_trip(trip_id: str, account_id: str = Depends(user_id)):
    with database() as connection:
        trip = connection.execute("SELECT id,checkout_completed FROM trips WHERE id=? AND user_id=?", (trip_id, account_id)).fetchone()
        if not trip:
            raise HTTPException(404, "Поездка не найдена.")
        connection.execute("UPDATE trips SET checkout_completed=1 WHERE id=? AND user_id=?", (trip_id, account_id))
    return {"id": trip_id, "checkout_completed": True}


@router.get("/trips/{trip_id}/weather")
def trip_weather(trip_id: str, account_id: str = Depends(user_id)):
    with database() as connection:
        trip = connection.execute("SELECT * FROM trips WHERE id=? AND user_id=?", (trip_id, account_id)).fetchone()
    if not trip:
        raise HTTPException(404, "Поездка не найдена.")
    target = date.fromisoformat(trip["departure_date"])
    if (target - date.today()).days > 15:
        return {"status": "NOT_YET_AVAILABLE", "message": "Прогноз на эту дату ещё не опубликован. Проверьте ближе к поездке.", "source": "Open-Meteo"}
    url = "https://api.open-meteo.com/v1/forecast?" + urlencode({
        "latitude": trip["destination_lat"], "longitude": trip["destination_lon"],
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
        return {"status": "UNAVAILABLE", "message": "Не удалось получить прогноз. Проверьте позже.", "source": "Open-Meteo"}
    risk = "Повышенное внимание к погоде" if temperature <= -35 or wind >= 70 or snow >= 3 else "Выраженных погодных факторов не видно"
    return {"status": "LIVE", "message": f"{trip['destination']}: от {temperature:g} °C, порывы до {wind:g} км/ч, снег {snow:g} см. {risk}.", "source": "Open-Meteo"}


class PolicyInput(BaseModel):
    plan_id: str | None = Field(default=None, pattern="^(basic|extended)$")
    product_id: str | None = Field(default=None, pattern="^(ALFA-SR|EVRO-SR)$")

    @model_validator(mode="after")
    def require_one_product(self):
        if bool(self.plan_id) == bool(self.product_id):
            raise ValueError("Укажите один тариф или один страховой продукт.")
        return self


@router.post("/trips/{trip_id}/policy", dependencies=[Depends(require_browser_request)])
def create_policy(trip_id: str, body: PolicyInput, account_id: str = Depends(user_id)):
    product = get_product(body.product_id)
    if product and not product.get("available_for_demo", True):
        raise HTTPException(422, "Эта карточка не включена в выбор: условия выплаты в рублях не подтверждены.")
    selected_plan = body.product_id or body.plan_id
    price = int(product["price_rub"].quantize(Decimal("1"), rounding=ROUND_HALF_UP)) if product else PLANS[body.plan_id]
    with database() as connection:
        trip = connection.execute("SELECT id,checkout_completed FROM trips WHERE id=? AND user_id=?", (trip_id, account_id)).fetchone()
        if not trip:
            raise HTTPException(404, "Поездка не найдена.")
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
    trip_id: str
    question: str = Field(min_length=2, max_length=500)
    history: list[dict[str, str]] = Field(default_factory=list, max_length=20)
    claim_request: ClaimInput | None = None


class FlightAdviceInput(BaseModel):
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
    if city.lower() in {"аэропорту", "рейсе", "полете", "декабре", "январе", "феврале"}:
        return None
    return city

def question_origin(question: str) -> str | None:
    match = re.search(r"\bиз\s+(?:города\s+)?([а-яё]+(?:-[а-яё]+)?)\b", question, re.IGNORECASE)
    return match.group(1) if match else None


def question_date(question: str) -> date | None:
    normalized = question.lower().replace("ё", "е")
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


@router.post("/assistant/flight-advice", dependencies=[Depends(require_browser_request)])
def flight_advice(body: FlightAdviceInput):
    city_name = question_destination(body.question)
    place = resolve_question_city(city_name) if city_name else resolve_place(body.destination_id) if body.destination_id else None
    origin_name = question_origin(body.question)
    origin = resolve_question_city(origin_name) if origin_name else resolve_place(body.origin_id) if body.origin_id else None
    target = question_date(body.question) or body.departure_date
    if not place and (city_name or body.destination_id):
        city = city_name or "выбранного города"
        return {"answer": f"Город {city} указан, но найти прогноз для него сейчас не удалось. Попробуйте выбрать город ещё раз.", "source_status": "CITY_UNAVAILABLE"}
    if not place or not target:
        missing = "город и дату" if not place and not target else "город" if not place else "дату"
        return {"answer": f"Уточните {missing} рейса, и я проверю прогноз. Без этих данных нельзя оценить погодные условия.", "source_status": "MISSING_CONTEXT"}
    if target < date.today():
        return {"answer": "Эта дата уже прошла. Уточните будущую дату рейса, и я проверю прогноз.", "source_status": "PAST_DATE"}
    day = target.strftime("%d.%m.%Y")
    city = place["name"]
    if (target - date.today()).days > 15:
        return {"answer": f"Прогноз для города {city} на {day} ещё недоступен. Сейчас нельзя сказать, возможна ли задержка из-за погоды. Ближе к вылету проверьте прогноз и статус рейса у авиакомпании.", "source_status": "NOT_YET_AVAILABLE", "city": city, "date": target.isoformat()}
    def forecast(city_place):
        url = "https://api.open-meteo.com/v1/forecast?" + urlencode({
            "latitude": city_place["latitude"], "longitude": city_place["longitude"],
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
            return {"city": city_place["name"], "temperature": temperature, "wind": wind, "snow": snow}
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            return None

    destination_weather = forecast(place)
    if not destination_weather:
        return {"answer": f"Не удалось получить прогноз для города {city} на {day}. Я не могу оценить, будут ли задержки. Проверьте прогноз позже и статус рейса у авиакомпании.", "source_status": "UNAVAILABLE", "city": city, "date": target.isoformat()}
    origin_weather = forecast(origin) if origin and origin["name"] != city else None
    if origin_weather:
        origin_difficult = origin_weather["temperature"] <= -35 or origin_weather["wind"] >= 70 or origin_weather["snow"] >= 3
        origin_caution = origin_weather["temperature"] <= -25 or origin_weather["wind"] >= 45 or origin_weather["snow"] >= 1
        origin_weather["level"] = "HIGH" if origin_difficult else "CAUTION" if origin_caution else "LOW"
    temperature = destination_weather["temperature"]
    wind = destination_weather["wind"]
    snow = destination_weather["snow"]
    difficult = temperature <= -35 or wind >= 70 or snow >= 3
    caution = temperature <= -25 or wind >= 45 or snow >= 1
    assessment = "Погода может осложнить вылет." if difficult else "Есть погодные факторы, за которыми стоит следить." if caution else "Сильных погодных факторов пока не видно."
    weather = {"city": city, "date": day, "temperature": temperature, "wind": wind, "snow": snow, "assessment": assessment, "level": "HIGH" if difficult else "CAUTION" if caution else "LOW", "origin": origin_weather}
    detail = f"порывы ветра до {wind:g} км/ч" if wind >= 45 else f"снег {snow:g} см" if snow >= 1 else f"температура около {temperature:g} °C, ветер до {wind:g} км/ч"
    answer = f"{city}, {day}: {detail}. {assessment} По прогнозу нельзя узнать, задержат или отменят именно ваш рейс. Ближе к вылету проверьте его статус у авиакомпании."
    if origin_weather:
        answer = f"{origin_weather['city']}: ветер до {origin_weather['wind']:g} км/ч; {city}: ветер до {wind:g} км/ч. {assessment} По прогнозу нельзя узнать, задержат или отменят рейс. Проверьте его статус у авиакомпании."
    mode = "LOCAL"
    if gigachat_configured():
        try:
            answer = gigachat_explain_weather(body.question, weather)
            mode = "GIGACHAT"
        except GigaChatError:
            mode = "FALLBACK"
    return {"answer": answer, "mode": mode, "source_status": "LIVE", "source": "Open-Meteo", "city": city, "date": target.isoformat()}


@router.post("/assistant", dependencies=[Depends(require_browser_request)])
def assistant(body: AssistantInput, account_id: str = Depends(user_id)):
    with database() as connection:
        trip = connection.execute("SELECT id,origin,destination,departure_date,flight_number,flight_source FROM trips WHERE id=? AND user_id=?", (body.trip_id, account_id)).fetchone()
        policy = connection.execute("SELECT * FROM product_policies WHERE trip_id=? AND user_id=?", (body.trip_id, account_id)).fetchone()
    if not trip:
        raise HTTPException(404, "Поездка не найдена.")
    question = body.question.strip()
    conversational = conversational_answer(question)
    if conversational:
        mode = "LOCAL"
        answer = conversational
        if gigachat_configured():
            try:
                answer = gigachat_explain_general(question, facts=[], history=body.history)
                mode = "GIGACHAT"
            except GigaChatError:
                mode = "FALLBACK"
        return {"mode": mode, "answer": answer, "citations": []}
    normalized = question.lower().replace("ё", "е")
    insurance_related = bool(re.search(r"страх|полис|тариф|выплат|компенсац|покрыва|лимит|задерж|отмен|багаж|расчет|расчёт|калькулятор|сумм", normalized))
    product_id = policy["product_id"] if policy else None
    chosen_plan = mentioned_plan(question) or (policy["plan_id"] if policy and not product_id and "мой полис" in normalized else None)
    if product_id and insurance_related and re.search(r"сравн|вариант|что лучше|выбрат", normalized):
        facts = product_facts("ALFA-SR")
    elif product_id and insurance_related:
        facts = product_facts(product_id)
    elif not policy and insurance_related:
        if "альфа" in normalized and "евроинс" not in normalized:
            facts = product_facts("ALFA-SR")
        elif "евроинс" in normalized and "альфа" not in normalized:
            facts = product_facts("EVRO-SR")
        else:
            facts = product_facts("ALFA-SR")
    else:
        facts = retrieve_clauses(question, chosen_plan)
    product_ids = [identifier for identifier in PRODUCTS if any(item.get("rule_id", "").startswith(identifier) for item in facts)]
    airspace_refund = airspace_refund_answer(question)
    if airspace_refund:
        return {"mode": "LOCAL", "answer": airspace_refund, "citations": facts}
    weather = None
    if any(word in question.lower().replace("ё", "е") for word in ("погод", "прогноз", "мороз", "ветер")):
        weather = trip_weather(body.trip_id, account_id)
        facts.insert(0, {"rule_id": "WEATHER-STATUS", "text": weather["message"], "source_document": "Open-Meteo", "source_version": trip["departure_date"]})
    flight_note = "Номер найден в расписании Яндекса, но фактический статус рейса не проверен." if trip["flight_source"] == "YANDEX_RASP" else "Номер рейса введён вручную и не подтверждён расписанием."
    if re.search(r"погод|прогноз|рейс|вылет|прилет|прилёт|билет|поездк|маршрут|небо|воздуш|беспилот|дрон|закры|огранич", question.lower()):
        facts.append({"rule_id": "TRIP-CONTEXT", "text": f"Поездка {trip['origin']} — {trip['destination']} на {trip['departure_date']}, номер рейса {trip['flight_number']}. {flight_note} Билеты здесь не продаются.", "source_document": "user_trip", "source_version": "v2"})
    calculation = None
    if body.claim_request:
        if not policy:
            raise HTTPException(409, "Сначала выберите учебный тариф для этой поездки.")
        request_data = body.claim_request.model_dump(exclude_none=True)
        if policy["product_id"]:
            try:
                calculation = evaluate_policy_product(policy, request_data)
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
            facts.extend([
                {"rule_id": "PROGRAM-CALCULATION", "text": "Результат расчёта программы (источник истины): " + json.dumps(calculation, ensure_ascii=False), "source_document": calculation["source_document"], "source_version": calculation["rules_version"]},
            ])
        else:
            calculation = evaluate_claim(policy["plan_id"], body.claim_request.event_type, body.claim_request.delay_hours, body.claim_request.expenses_rub, body.claim_request.carrier_confirmed, body.claim_request.expense_documents, delay_minutes=body.claim_request.delay_minutes)
    if calculation and policy["product_id"]:
        answer = calculation["explanation"]
        mode = "LOCAL"
        if gigachat_configured():
            try:
                answer = gigachat_explain_calculation(question, facts, calculation, body.history)
                mode = "GIGACHAT"
            except GigaChatError:
                mode = "FALLBACK"
    elif calculation:
        answer = calculation["explanation"]
        mode = "LOCAL"
        if gigachat_configured():
            try:
                answer = gigachat_explain(question, facts, claim_result=calculation, history=body.history)
                mode = "GIGACHAT"
            except GigaChatError as error:
                answer = error.fallback_answer or calculation["explanation"]
                mode = "FALLBACK"
    elif product_ids and insurance_related:
        answer = local_product_answer(product_ids, question)
        mode = "LOCAL"
        if gigachat_configured():
            try:
                answer = gigachat_explain_general(question, facts=facts, history=body.history)
                mode = "GIGACHAT"
            except GigaChatError:
                mode = "FALLBACK"
    else:
        if chosen_plan == "basic" and any(word in normalized for word in ("покрыва", "страхов", "защит", "полис", "тариф")):
            local_answer = "Базовый учебный тариф покрывает задержку от 4 часов. Отмену рейса и потерю багажа он не покрывает."
        elif chosen_plan == "extended" and any(word in normalized for word in ("покрыва", "страхов", "защит", "полис", "тариф")):
            local_answer = "Расширенный учебный тариф покрывает задержку от 4 часов и отмену рейса по условиям. Потеря багажа не покрывается."
        elif any(word in normalized for word in ("защит", "сравн", "вариант", "страхов")):
            local_answer = f"{weather['message'] + ' ' if weather else ''}Оба учебных тарифа покрывают задержку от 4 часов. Расширенный также покрывает отмену по условиям. Багаж не покрывается."
        elif any(item["rule_id"] == "HELP-DELAY-CAUSES" for item in facts):
            local_answer = "Учебные условия не перечисляют причины задержки. Оба тарифа покрывают подтверждённую перевозчиком задержку от 4 часов. При отмене только расширенный тариф покрывает подтверждённые невозвратные расходы; возврат билета зависит от авиакомпании и тарифа."
        else:
            local_answer = " ".join(item["text"] for item in facts[:2])
        mode = "LOCAL"
        answer = local_answer
        if gigachat_configured():
            try:
                answer = gigachat_explain(question, facts, history=body.history)
                mode = "GIGACHAT"
            except GigaChatError as error:
                answer = error.fallback_answer or local_answer
                mode = "FALLBACK"
    return {"mode": mode, "answer": answer, "citations": facts, "calculation": calculation}
