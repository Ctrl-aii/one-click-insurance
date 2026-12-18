import hashlib
import secrets
import os
import sqlite3
import re
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.gigachat_client import GigaChatError, asks_for_live_flight_status, stated_delay_duration_minutes, configured as gigachat_configured, explain as gigachat_explain, explain_general as gigachat_explain_general, explain_with_tools as gigachat_explain_with_tools, grounded_guard_fallback
from backend.assistant_contract import History, public_trip, trip_fact
from backend.assistant_answers import grounded_policy_reply, claim_turn, catalogue_payout_clarification
from backend.assistant_scope import classified_local_reply, local_packet, public_brief
from backend.assistant_authorship import audited_turn, author_fact, record
from backend.assistant_render import author_public, CALCULATION, POLICY, render_public_answer
from backend.ai_budget import model_budget
from backend.gigachat_config import GIGACHAT_RUNTIME_VERSION
from backend.official_web import search_official
from backend.mvp_knowledge import widget_reference, asks_about_recommendation, asks_for_trip_specific_context, contextual_plan, contextualize_question, conversational_answer, has_current_product_reference, is_contextual_follow_up, local_trip_answer, mentioned_plan, retrieve_clauses, retrieve_current_help_clauses
from backend.mvp_rules import INSURANCE_RULES, delay_minutes_from_hours, evaluate_claim, format_claim_result, infer_claim_inputs
from backend.mvp_weather import TIMEZONE as MVP_WEATHER_TIMEZONE, airport_weather
from backend.product_api import contextual_payout, chat_payout, chat_calculation_text, calculation_packet, question_date, question_destination, build_assistant_tools as build_product_assistant_tools, initialize_database as initialize_product_database, router as product_router, user_id as product_user_id
from backend.product_rules import product_question, mentioned_product_ids, asks_product_price, PRODUCTS, asks_for_insurance_benefit, asks_for_product_catalog, current_product_context_facts, local_product_answer, local_trip_benefit_answer


ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "frontend"
MVP_DIR = ROOT / "mvp"
DATABASE = Path(os.getenv("LEGACY_DATABASE_PATH") or ROOT / "data" / "policies.sqlite3")
POLICY_VERSION = "demo-v1"
MVP_POLICY_VERSION = INSURANCE_RULES.version
MVP_FLIGHT_ID = "S7-3007"
MVP_DEPARTURE_DATE = "2026-12-25"
MVP_PLAN_PRICES = {"basic": 390, "extended": 790}
FORECASTS = {
    "low": {
        "risk_label": "Низкий риск задержки",
        "signal": "Учебный погодный сигнал: существенных факторов для аэропорта Кольцово не выявлено",
        "recommendation": "По учебному прогнозу погодных причин для задержки не видно. Это не гарантия вылета по расписанию. Если хотите, перед оформлением билета можно посмотреть условия демополиса."
    },
    "medium": {
        "risk_label": "Есть риск задержки",
        "signal": "Учебный погодный сигнал: порывы ветра в районе аэропорта Кольцово могут вызвать ограничения",
        "recommendation": "Порывистый ветер может повлиять на работу аэропорта и расписание рейса. Это предупреждение, а не подтверждение задержки. До покупки билета проверьте, какие задержки и расходы покрывает демополис."
    },
    "high": {
        "risk_label": "Высокий риск задержки",
        "signal": "Учебный погодный сигнал: сильный боковой ветер и низкая видимость могут ограничить работу аэропорта Кольцово",
        "recommendation": "Сочетание сильного бокового ветра и низкой видимости может привести к ограничениям и задержке рейса. Точный исход неизвестен. Сравните это событие с условиями демополиса до покупки."
    },
    "unavailable": {
        "risk_label": "Нет данных о погоде",
        "signal": "Учебный источник не вернул погодные данные для аэропорта Кольцово",
        "recommendation": "Сейчас нельзя оценить погодный риск. Отсутствие данных не означает, что риск низкий. Попробуйте проверить прогноз позже; условия демополиса можно посмотреть отдельно."
    }
}
KNOWLEDGE_BASE = [
    ("product", "Что это за помощник?", "Я отвечаю по учебным условиям демополиса версии demo-v1. Это прототип, а не консультация страховщика."),
    ("coverage", "Что покрывает демополис?", "В прототипе рассматривается задержка авиарейса. Точный порог задержки и полный перечень покрываемых событий пока не согласованы, поэтому подтвердить покрытие конкретного случая я не могу."),
    ("payout", "Как рассчитывается выплата?", "Выплата зависит от условий полиса и подтверждённых расходов. Лимит и формула пока не предоставлены. В демо сумму нельзя достоверно назвать."),
    ("price", "Сколько стоит полис?", "Цена учебного полиса пока не задана."),
    ("documents", "Какие документы нужны для обращения?", "Список документов для обращения пока не согласован. Я не буду придумывать требования."),
    ("exclusions", "Какие есть исключения?", "Перечень исключений пока не предоставлен. Чтобы ответить точно, нужны утверждённые условия полиса."),
    ("weather", "Как прогноз связан со страховкой?", "Учебный прогноз показывает возможный риск задержки, но сам по себе не подтверждает страховой случай и не гарантирует выплату."),
    ("no_weather", "Что делать, если нет погодных данных?", "Если данных о погоде нет, оценить риск нельзя. Это не означает низкий риск. Попробуйте проверить прогноз позже; условия полиса можно посмотреть отдельно."),
    ("claim", "Как подать обращение?", "После оформления учебного полиса откройте раздел «Мои обращения» и опишите событие. Проверка события и расчёт выплаты пока подключаются отдельно."),
]
TOPIC_KEYWORDS = {
    "no_weather": ("нет данных", "отсутствуют данные", "прогноз недоступ", "не загрузил"),
    "exclusions": ("исключен", "не покрыва", "не выплат", "отказ"),
    "coverage": ("покрыва", "страхует", "застрахован", "что входит"),
    "payout": ("выплат", "компенсац", "сумм", "сколько получ", "лимит"),
    "price": ("цен", "стоим", "сколько стоит", "преми"),
    "documents": ("документ", "справк", "чек", "подтвердить"),
    "weather": ("прогноз", "погод", "ветер", "задержк", "риск"),
    "claim": ("обращен", "заявлен", "подать", "произошло событие"),
    "product": ("помощник", "что это", "демополис", "условия"),
}
KNOWLEDGE_BY_TOPIC = {item[0]: item for item in KNOWLEDGE_BASE}

app = FastAPI(title="Страховка в один клик")


class PolicyRequest(BaseModel):
    flight_id: str = Field(min_length=1, max_length=80)
    departure_date: str = Field(min_length=10, max_length=10)
    policy_version: str = Field(default=POLICY_VERSION, min_length=1, max_length=40)
    consent: bool


class MvpPolicyRequest(BaseModel):
    booking_id: str = Field(min_length=8, max_length=80)
    flight_id: str = Field(min_length=1, max_length=80)
    departure_date: str = Field(min_length=10, max_length=10)
    plan_id: str = Field(pattern="^(basic|extended)$")
    consent: bool


class MvpClaimPreviewRequest(BaseModel):
    policy_id: str = Field(min_length=1, max_length=80)
    event_type: Literal["delay", "cancel", "baggage"]
    delay_hours: float = Field(default=0, ge=0, le=72)
    delay_minutes: int | None = Field(default=None, ge=0, le=4320)
    expenses_rub: int = Field(default=0, ge=0, le=1000000)
    carrier_confirmed: bool = False
    expense_documents: bool = False


class MvpClaimSubmissionRequest(MvpClaimPreviewRequest):
    submission_id: str = Field(min_length=8, max_length=80)
    comment: str = Field(default="", max_length=500)


class AssistantTripContext(BaseModel):
    origin: str = Field(min_length=1, max_length=100)
    destination: str = Field(min_length=1, max_length=100)
    departure_date: date | None = None
    flight_number: str | None = Field(default=None, max_length=20)


class MvpAssistantRequest(BaseModel):
    question: str = Field(min_length=2, max_length=500)
    history: History = Field(default_factory=list)
    policy_id: str | None = Field(default=None, max_length=80)
    product_id: str | None = Field(default=None, pattern="^(ALFA-SR|EVRO-SR)$")
    trip_context: AssistantTripContext | None = None
    event_type: Literal["delay", "cancel", "baggage"] | None = None
    delay_hours: float = Field(default=0, ge=0, le=72)
    delay_minutes: int | None = Field(default=None, ge=0, le=4320)
    expenses_rub: int = Field(default=0, ge=0, le=1000000)
    carrier_confirmed: bool = False
    expense_documents: bool = False
    external_ai_consent: bool = False


class AssistantTurn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(min_length=1, max_length=1000)
    topic: str | None = Field(default=None, max_length=40)


class AssistantRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    history: list[AssistantTurn] = Field(default_factory=list, max_length=12)


@contextmanager
def connect_database():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize_database():
    with connect_database() as connection:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS policies (
                policy_id TEXT PRIMARY KEY,
                flight_id TEXT NOT NULL,
                departure_date TEXT NOT NULL,
                policy_version TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (flight_id, departure_date, policy_version)
            )"""
        )
        connection.execute(
            """CREATE TABLE IF NOT EXISTS policy_knowledge (
                topic TEXT PRIMARY KEY,
                question TEXT NOT NULL,
                answer TEXT NOT NULL,
                version TEXT NOT NULL
            )"""
        )
        connection.execute(
            """CREATE TABLE IF NOT EXISTS mvp_policies (
                policy_id TEXT PRIMARY KEY,
                booking_id TEXT NOT NULL UNIQUE,
                flight_id TEXT NOT NULL,
                departure_date TEXT NOT NULL,
                plan_id TEXT NOT NULL,
                premium_rub INTEGER NOT NULL,
                policy_version TEXT NOT NULL,
                created_at TEXT NOT NULL
            )"""
        )
        connection.execute(
            """CREATE TABLE IF NOT EXISTS mvp_claims (
                claim_id TEXT PRIMARY KEY,
                submission_id TEXT NOT NULL UNIQUE,
                policy_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                delay_hours REAL NOT NULL,
                delay_minutes INTEGER NOT NULL DEFAULT 0,
                expenses_rub INTEGER NOT NULL,
                carrier_confirmed INTEGER NOT NULL,
                expense_documents INTEGER NOT NULL,
                comment TEXT NOT NULL,
                preview_amount_rub INTEGER NOT NULL,
                policy_version TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (policy_id) REFERENCES mvp_policies(policy_id)
            )"""
        )
        # Old rows have no verifiable owner. Retain them unchanged for offline administration.
        if "owner_key" not in {r["name"] for r in connection.execute("PRAGMA table_info(mvp_policies)")}:
            connection.execute("ALTER TABLE mvp_policies ADD COLUMN owner_key TEXT")
        connection.execute("CREATE TABLE IF NOT EXISTS scoped_policies (policy_id TEXT PRIMARY KEY, owner_key TEXT NOT NULL, "
                           "flight_id TEXT NOT NULL,departure_date TEXT NOT NULL,policy_version TEXT NOT NULL,created_at TEXT NOT NULL,"
                           "UNIQUE(owner_key, flight_id, departure_date, policy_version))")
        claim_columns = {row["name"] for row in connection.execute("PRAGMA table_info(mvp_claims)")}
        if "public_submission" not in claim_columns:
            connection.execute("ALTER TABLE mvp_claims ADD COLUMN public_submission TEXT")
        if "delay_minutes" not in claim_columns:
            connection.execute("ALTER TABLE mvp_claims ADD COLUMN delay_minutes INTEGER NOT NULL DEFAULT 0")
            connection.execute("UPDATE mvp_claims SET delay_minutes = CAST(delay_hours * 60 AS INTEGER)")
        connection.executemany(
            "INSERT INTO policy_knowledge (topic, question, answer, version) VALUES (?, ?, ?, ?) ON CONFLICT(topic) DO UPDATE SET question = excluded.question, answer = excluded.answer, version = excluded.version",
            [(topic, question, answer, POLICY_VERSION) for topic, question, answer in KNOWLEDGE_BASE]
        )


@app.on_event("startup")
def startup():
    initialize_database()
    initialize_product_database()


@app.get("/api/forecast")
def forecast(flight_id: str, departure_date: str, origin: str = "Екатеринбург", destination: str = "Сочи", scenario: str = "low"):
    if scenario not in FORECASTS:
        raise HTTPException(status_code=422, detail="Неизвестный учебный сценарий прогноза.")
    try:
        datetime.strptime(departure_date, "%Y-%m-%d")
    except ValueError as error:
        raise HTTPException(status_code=422, detail="Укажите дату в формате ГГГГ-ММ-ДД.") from error

    return {
        "flight_id": flight_id,
        "departure_date": departure_date,
        "origin": origin,
        "destination": destination,
        "forecast_place": f"Город вылета: {origin}",
        "forecasted_at": datetime.now(timezone.utc).isoformat(),
        "scenario": scenario,
        **FORECASTS[scenario]
    }


@app.get("/api/mvp/forecast")
def mvp_forecast(flight_id: str, departure_date: str):
    if flight_id != MVP_FLIGHT_ID:
        raise HTTPException(status_code=404, detail="Для этого рейса учебный прогноз недоступен.")
    try:
        arrival_date = date.fromisoformat(departure_date) + timedelta(days=1)
    except ValueError as error:
        raise HTTPException(status_code=422, detail="Укажите дату в формате ГГГГ-ММ-ДД.") from error
    return {"flight_id": flight_id, "departure_date": departure_date, "flight_data_status": "SIMULATED", **airport_weather(arrival_date)}


def parse_mvp_weather_date(text: str, today: date) -> date | None:
    normalized = text.lower().replace("ё", "е")
    relative = (("послезавтра", 2), ("завтра", 1), ("сегодня", 0))
    for word, offset in relative:
        if re.search(rf"\b{word}\b", normalized):
            return today + timedelta(days=offset)
    match = re.search(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", normalized)
    if match:
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return None
    match = re.search(r"\b(\d{1,2})[./](\d{1,2})(?:[./](20\d{2}))?\b", normalized)
    if match:
        year = int(match.group(3)) if match.group(3) else today.year
        month = int(match.group(2))
        if not match.group(3) and today.month == 12 and month < 12:
            year += 1
        try:
            return date(year, month, int(match.group(1)))
        except ValueError:
            return None
    months = {
        "января": 1, "февраля": 2, "марта": 3, "апреля": 4,
        "мая": 5, "июня": 6, "июля": 7, "августа": 8,
        "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
    }
    match = re.search(r"\b(\d{1,2})\s+(января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)(?:\s+(20\d{2}))?\b", normalized)
    if not match:
        return None
    year = int(match.group(3)) if match.group(3) else today.year
    month = months[match.group(2)]
    if not match.group(3) and today.month == 12 and month < 12:
        year += 1
    try:
        return date(year, month, int(match.group(1)))
    except ValueError:
        return None


def mvp_weather_date(question: str, history: list[dict[str, str]], departure_date: str | None = None) -> date:
    today = datetime.now(MVP_WEATHER_TIMEZONE).date()
    explicit_date = parse_mvp_weather_date(question, today)
    if explicit_date:
        return explicit_date
    for turn in reversed(history or []):
        role = turn.get("role") if isinstance(turn, dict) else getattr(turn, "role", None)
        content = turn.get("content", "") if isinstance(turn, dict) else getattr(turn, "content", "")
        if role == "user":
            prior_date = parse_mvp_weather_date(content, today)
            if prior_date:
                return prior_date
    if departure_date:
        try:
            return date.fromisoformat(departure_date) + timedelta(days=1)
        except ValueError:
            pass
    return today


def legacy_owner(browser_request, response=None):
    if not browser_request:
        return None
    if browser_request.cookies.get("product_session"):
        return "account:" + product_user_id(browser_request)
    token = browser_request.cookies.get("travel_demo_owner", "")
    if not re.fullmatch(r"[a-f0-9]{64}", token):
        if response is None:
            return None
        token = secrets.token_hex(32)
        response.set_cookie("travel_demo_owner", token, httponly=True, samesite="strict", path="/api", max_age=604800,
                            secure=browser_request.url.scheme == "https" or os.getenv("PRODUCT_COOKIE_SECURE","").lower()=="true")
    return "browser:" + hashlib.sha256(token.encode()).hexdigest()


def scoped_key(owner, external):
    return hashlib.sha256((owner + ":" + external).encode()).hexdigest()


def public_legacy(row):
    return {k: v for k,v in dict(row).items() if k not in {"owner_key","public_submission"}}


@app.post("/api/mvp/policies")
def create_mvp_policy(request: MvpPolicyRequest, browser_request: Request, response: Response):
    owner = legacy_owner(browser_request, response)
    if not request.consent:
        raise HTTPException(status_code=422, detail="Для демо-оформления нужно согласие.")
    if request.flight_id != MVP_FLIGHT_ID or request.departure_date != MVP_DEPARTURE_DATE:
        raise HTTPException(status_code=422, detail="Рейс не соответствует учебному сценарию.")

    with connect_database() as connection:
        connection.execute(
            "INSERT OR IGNORE INTO mvp_policies (policy_id, owner_key, booking_id, flight_id, departure_date, plan_id, premium_rub, policy_version, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                str(uuid.uuid4()),
                owner, scoped_key(owner, request.booking_id),
                request.flight_id,
                request.departure_date,
                request.plan_id,
                MVP_PLAN_PRICES[request.plan_id],
                MVP_POLICY_VERSION,
                datetime.now(timezone.utc).isoformat()
            )
        )
        created = connection.total_changes == 1
        policy = connection.execute(
            "SELECT * FROM mvp_policies WHERE booking_id = ? AND owner_key = ?",
            (scoped_key(owner, request.booking_id), owner)
        ).fetchone()
        if policy["plan_id"] != request.plan_id:
            raise HTTPException(status_code=409, detail="Для этого заказа уже выбран другой тариф.")

    return {**public_legacy(policy), "booking_id": request.booking_id, "created": created, "source_status": "SIMULATED"}


@app.post("/api/mvp/claims/preview")
def preview_mvp_claim(request: MvpClaimPreviewRequest, browser_request: Request):
    owner = legacy_owner(browser_request)
    with connect_database() as connection:
        policy = connection.execute(
            "SELECT policy_id, plan_id, policy_version FROM mvp_policies WHERE policy_id = ? AND owner_key = ?",
            (request.policy_id,owner)
        ).fetchone()
    if not policy:
        raise HTTPException(status_code=404, detail="Учебный полис не найден.")
    if policy["policy_version"] != MVP_POLICY_VERSION:
        raise HTTPException(status_code=409, detail="Версия учебных условий не поддерживается.")
    result = evaluate_claim(
        policy["plan_id"],
        request.event_type,
        request.delay_hours,
        request.expenses_rub,
        request.carrier_confirmed,
        request.expense_documents,
        delay_minutes=request.delay_minutes,
    )
    return {
        "policy_id": policy["policy_id"],
        "policy_version": policy["policy_version"],
        "source_status": "SIMULATED",
        "source_document": "docs/mvp-terms.md",
        **result,
    }


@app.post("/api/mvp/claims")
def create_mvp_claim(request: MvpClaimSubmissionRequest, browser_request: Request):
    owner = legacy_owner(browser_request)
    with connect_database() as connection:
        policy = connection.execute(
            "SELECT policy_id, plan_id, policy_version FROM mvp_policies WHERE policy_id = ? AND owner_key = ?",
            (request.policy_id,owner)
        ).fetchone()
        if not policy:
            raise HTTPException(status_code=404, detail="Учебный полис не найден.")
        if policy["policy_version"] != MVP_POLICY_VERSION:
            raise HTTPException(status_code=409, detail="Версия учебных условий не поддерживается.")

        reported_delay_minutes = request.delay_minutes if request.delay_minutes is not None else delay_minutes_from_hours(request.delay_hours)
        stored_delay_hours = reported_delay_minutes / 60 if request.delay_minutes is not None else request.delay_hours
        result = evaluate_claim(
            policy["plan_id"],
            request.event_type,
            stored_delay_hours,
            request.expenses_rub,
            request.carrier_confirmed,
            request.expense_documents,
            delay_minutes=reported_delay_minutes,
        )
        if result["status"] != "ELIGIBLE" or result["amount_rub"] <= 0:
            raise HTTPException(status_code=422, detail=result["explanation"])

        comment = request.comment.strip()
        values = (
            request.submission_id,
            request.policy_id,
            request.event_type,
            stored_delay_hours,
            reported_delay_minutes,
            request.expenses_rub,
            int(request.carrier_confirmed),
            int(request.expense_documents),
            comment,
        )
        connection.execute(
            """INSERT OR IGNORE INTO mvp_claims (
                claim_id, submission_id, policy_id, event_type, delay_hours, delay_minutes, expenses_rub,
                carrier_confirmed, expense_documents, comment, preview_amount_rub,
                policy_version, status, created_at, public_submission
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                str(uuid.uuid4()),
                scoped_key(owner, values[0]), *values[1:],
                result["amount_rub"],
                policy["policy_version"],
                "RECEIVED",
                datetime.now(timezone.utc).isoformat(), request.submission_id,
            ),
        )
        created = connection.total_changes == 1
        claim = connection.execute(
            "SELECT * FROM mvp_claims WHERE submission_id = ?",
            (scoped_key(owner,request.submission_id),)
        ).fetchone()
        stored_values = tuple(claim[field] for field in (
            "submission_id", "policy_id", "event_type", "delay_hours", "delay_minutes", "expenses_rub",
            "carrier_confirmed", "expense_documents", "comment",
        ))
        if stored_values != (scoped_key(owner,values[0]), *values[1:]):
            raise HTTPException(status_code=409, detail="Этот номер отправки уже использован для другого заявления.")

    return {**public_legacy(claim), "submission_id": request.submission_id, "created": created, "source_status": "SIMULATED"}


@app.get("/api/mvp/claims/{claim_id}")
def get_mvp_claim(claim_id: str, browser_request: Request):
    with connect_database() as connection:
        claim = connection.execute("SELECT c.* FROM mvp_claims c JOIN mvp_policies p ON c.policy_id=p.policy_id WHERE c.claim_id=? AND p.owner_key=?", (claim_id,legacy_owner(browser_request))).fetchone()
    if not claim:
        raise HTTPException(status_code=404, detail="Учебное заявление не найдено.")
    return {**public_legacy(claim), "submission_id": claim["public_submission"], "source_status": "SIMULATED"}


@app.get("/api/mvp/assistant/status")
def mvp_assistant_status():
    return {"gigachat_configured": gigachat_configured(), "runtime_version": GIGACHAT_RUNTIME_VERSION}


def build_mvp_assistant_tools(question: str, history: list[dict[str, str]], policy: dict | None, account_id: str = "", claim_result: dict | None = None, selected_product_id: str | None = None, preview_trip: dict | None = None):
    stored_product_id = (policy or {}).get("product_id")
    current_product_id = stored_product_id if stored_product_id in PRODUCTS else selected_product_id if selected_product_id in PRODUCTS else None
    current_product_context = current_product_id is not None or has_current_product_reference(question, history) or asks_for_product_catalog(question)
    plan_id = None if current_product_context else contextual_plan(question, history) or (policy.get("plan_id") if policy else None)
    trip = {
        "origin": None,
        "destination": "Якутск" if policy and policy.get("flight_id") == MVP_FLIGHT_ID else None,
        "departure_date": policy.get("departure_date") if policy else None,
        "flight_number": policy.get("flight_id") if policy else None,
        "flight_source": "SIMULATED" if policy else None,
    }
    if preview_trip:
        trip = preview_trip
    policy_context = dict(policy) if policy and current_product_id and stored_product_id == current_product_id else {"plan_id": plan_id, "product_id": None} if policy and plan_id and not current_product_context else None
    handlers = build_product_assistant_tools(account_id, trip if (policy or preview_trip) and asks_for_trip_specific_context(question, history) else None, policy_context, question, existing_calculation=claim_result, product_context_id=current_product_id, history=history)

    if policy and not current_product_context:
        def search_legacy_knowledge(arguments):
            query = str(arguments.get("query", "")).strip()[:180]
            clauses = retrieve_clauses(query, plan_id)
            return {"status": "FOUND" if clauses else "NOT_FOUND", "source_status": "SIMULATED", "citations": clauses[:12]}

        def legacy_trip_context(_arguments):
            return {"status": "FOUND", "source_status": "SIMULATED", "trip": {
                "flight_number": public_trip({"flight_number": policy.get("flight_id")})["flight_number"],
                "departure_date": public_trip({"departure_date": policy.get("departure_date")})["departure_date"],
                "selected_policy": {"plan_id": plan_id, "policy_version": policy.get("policy_version"), "premium_rub": policy.get("premium_rub"), "demo_only": True},
                "flight_status": "Фактический статус рейса не проверен.",
            }}

        def legacy_calculation(arguments):
            if claim_result:
                result = claim_result
            else:
                minutes = arguments.get("delay_minutes")
                delay_hours = minutes / 60 if isinstance(minutes, int) else 0
                try:
                    result = evaluate_claim(
                        plan_id or policy["plan_id"],
                        str(arguments.get("event_type", "delay")),
                        delay_hours,
                        int(arguments.get("expenses_rub", 0) or 0),
                        arguments.get("carrier_proof") is True,
                        arguments.get("expense_documents") is True,
                        delay_minutes=minutes,
                    )
                except (ValueError, KeyError, TypeError) as error:
                    return {"status": "INVALID_ARGUMENTS", "source_status": "INVALID", "message": str(error)}
            return {"status": result.get("status", "CALCULATED"), "source_status": "SIMULATED", "calculation": result, "citations": result.get("citations", [])}

        def legacy_weather(arguments):
            if policy.get("flight_id") != MVP_FLIGHT_ID:
                return {"status": "NEED_INFO", "source_status": "NEED_INFO", "message": "Для прогноза по этой поездке нет подтверждённого аэропорта."}
            target = parse_mvp_weather_date(str(arguments.get("date", "")), datetime.now(MVP_WEATHER_TIMEZONE).date()) if arguments.get("date") else mvp_weather_date(question, history, policy.get("departure_date"))
            if not target:
                return {"status": "NEED_INFO", "source_status": "NEED_INFO", "message": "Для прогноза нужна дата."}
            forecast = airport_weather(target)
            citation = {"rule_id": "WEATHER-STATUS", "text": f"{forecast['signal']} {forecast['recommendation']}", "source_document": forecast["source_url"], "source_version": forecast["forecasted_at"]}
            status = forecast.get("source_status", "UNAVAILABLE")
            return {"status": status, "source_status": "LIVE" if status == "LIVE" else status, "message": f"{forecast['signal']} {forecast['recommendation']}", "city": "Якутск", "date": target.isoformat(), "citations": [citation]}

        handlers["search_project_knowledge"] = search_legacy_knowledge
        if asks_for_trip_specific_context(question, history):
            handlers["get_trip_context"] = legacy_trip_context
        handlers["calculate_demo_claim"] = legacy_calculation
        handlers["get_weather_forecast"] = legacy_weather

    return handlers


@app.post("/api/mvp/assistant")
@audited_turn
def answer_mvp_question(request: MvpAssistantRequest, browser_request: Request = None):
    policy = None
    preview_trip = request.trip_context.model_dump(mode="json") if request.trip_context else None
    use_preview_trip = bool(preview_trip and asks_for_trip_specific_context(request.question, request.history))
    if request.policy_id:
        with connect_database() as connection:
            policy = connection.execute(
                "SELECT policy_id, plan_id, policy_version, flight_id, departure_date FROM mvp_policies WHERE policy_id = ? AND owner_key = ?",
                (request.policy_id,legacy_owner(browser_request))
            ).fetchone()
        if not policy:
            raise HTTPException(status_code=404, detail="Учебный полис не найден.")

    caller = "ip:" + (browser_request.client.host if browser_request and browser_request.client else "local")

    def confirmed(packet, kind, extra=()):
        facts = list(extra)
        if kind in {POLICY,CALCULATION}:
            facts += current_product_context_facts(product_question(request.question,request.history),request.product_id)
        rendered = author_public(packet, kind, question=request.question, history=request.history,
            consent=request.external_ai_consent, configured=gigachat_configured, admit=model_budget.admit, caller=caller,
            handlers=lambda:build_mvp_assistant_tools(request.question,request.history,dict(policy) if policy else None,
                claim_result=packet.get("calculation"),selected_product_id=request.product_id,preview_trip=preview_trip if use_preview_trip else None),
            facts=facts,provider=gigachat_explain_with_tools)
        return {**rendered, "policy_version":MVP_POLICY_VERSION, "flight_data_status":"SIMULATED",
                "claim_result":packet.get("calculation")}

    # Refusals and private/account-sensitive requests are resolved before model use.
    early, kind = classified_local_reply(request.question, request.history, bool(request.product_id or policy))
    if early:
        return confirmed(local_packet(early), kind)

    asks_duration=catalogue_payout_clarification(request.question,request.history)
    if not policy and asks_duration:
        return confirmed(local_packet(asks_duration),"payout_missing_duration",
                         current_product_context_facts(product_question(request.question,request.history)))
    if not policy and not contextual_plan(request.question, request.history):
        resolved = contextual_payout(request.question, request.history, request.product_id)
        if resolved:
            return confirmed(resolved, CALCULATION)
        answer = grounded_policy_reply(request.question, request.history, request.product_id)
        if answer:
            return confirmed(local_packet(answer), POLICY)

    if not policy and (widget_reference(request.question, request.history) or asks_about_recommendation(request.question)
                       or use_preview_trip and re.search(r"погод|прогноз|видимост|риск", request.question.casefold())):
        info = {"rule_id":"WIDGET-STATE","source_document":"widget","text":"weather_snapshot_available=false; provider_status=UNAVAILABLE; требуется открыть погодную оценку рейса"}
        return {**confirmed({**local_packet("Для этого рейса сейчас нет проверенной оценки погодного виджета. Войдите и откройте рейс, чтобы увидеть прогноз по аэропортам."),"mode_reason":"no_displayed_weather"},"unavailable",[info]),"flight_data_status":"UNAVAILABLE"}

    if use_preview_trip:
        direct_trip = local_trip_answer(request.question, preview_trip, request.history)
        if direct_trip:
            return confirmed(local_packet(direct_trip),"trip",[trip_fact(preview_trip,preview=True)])
    elif not policy and re.search(r"\b(?:куда|откуда)\s+я\s+лечу\b", request.question.casefold()):
        return confirmed(local_packet("Сначала выберите рейс в поиске или откройте нужную поездку в разделе «Мои поездки»."),"unavailable",
                         [{"rule_id":"SELECTION","source_document":"ui","text":"selected_trip=null"}])


    topic = product_question(request.question, request.history)
    names = mentioned_product_ids(topic)
    selected = names[0] if len(names) == 1 else request.product_id
    catalog = asks_for_product_catalog(topic) or bool(re.search(r"отлич|сравн|разниц", topic.lower()) and (names or any(asks_for_product_catalog(t.get("content","")) or mentioned_product_ids(t.get("content","")) for t in request.history)))
    modern = not policy and not contextual_plan(request.question, request.history)
    guest_calc = None
    if modern and (names or request.product_id or asks_for_product_catalog(topic)):
        tools = build_mvp_assistant_tools(request.question, request.history, None, selected_product_id=selected)
        estimate = chat_payout(request.question, request.history, tools, selected) or {}
        packet=calculation_packet(estimate,request.question,request.history)
        if packet:
            return confirmed(packet,CALCULATION)
    if modern and claim_turn(request.question,request.history,stated_delay_duration_minutes):
        return confirmed(local_packet("Калькулятор не подтвердил сумму для текущего случая. Уточните страховую карточку, длительность задержки и выполненные условия."),POLICY)
    agent_failure = False
    agent_error = ""
    if request.external_ai_consent and gigachat_configured():
        try:
            if not model_budget.admit(caller):
                raise GigaChatError("Достигнут лимит внешних ответов.",reason="budget_limit")
            policy_data = dict(policy) if policy else None
            try:
                account_id = product_user_id(browser_request) if browser_request else ""
            except HTTPException:
                account_id = ""
            claim_result = guest_calc
            current_product_context = request.product_id in PRODUCTS or has_current_product_reference(request.question, request.history) or asks_for_product_catalog(request.question)
            if policy_data and request.event_type and not current_product_context:
                claim_result = evaluate_claim(
                    policy_data["plan_id"], request.event_type, request.delay_hours,
                    request.expenses_rub, request.carrier_confirmed, request.expense_documents,
                    delay_minutes=request.delay_minutes,
                )
            context_facts = []
            if use_preview_trip:
                context_facts.append(trip_fact(preview_trip, preview=True))
            elif policy_data and asks_for_trip_specific_context(request.question, request.history):
                context_facts.append({
                    "rule_id": "TRIP-CONTEXT",
                    "text": trip_fact({"flight_number": policy_data["flight_id"], "departure_date": policy_data["departure_date"]})["text"],
                    "source_document": "user_trip",
                    "source_version": policy_data["policy_version"],
                })
            if claim_result:
                context_facts.extend(claim_result.get("citations", []))
            elif policy_data and not current_product_context:
                context_facts.extend(retrieve_clauses(request.question, policy_data["plan_id"]))
            else:
                context_query = topic if names or catalog else contextualize_question(request.question, request.history)
                context_facts.extend(current_product_context_facts(context_query, request.product_id))
                context_facts.extend(retrieve_current_help_clauses(context_query))
            handlers = build_mvp_assistant_tools(request.question, request.history, policy_data, account_id, claim_result, selected, preview_trip if use_preview_trip else None)
            result = gigachat_explain_with_tools(
                request.question,
                handlers,
                history=request.history,
                facts=context_facts,
                claim_result=claim_result,
            )
            if result.get("mode") == "FALLBACK" and modern and (catalog or names and asks_product_price(topic)) and not use_preview_trip:
                result["answer"] = local_product_answer(list(PRODUCTS) if catalog else names, topic)
                result["calculation"] = None
            return {
                "answer": result["answer"], "mode": result.get("mode", "GIGACHAT"),
                "citations": result.get("citations", []),
                "policy_version": policy["policy_version"] if policy else MVP_POLICY_VERSION,
                "source_status": "LIVE" if any(item.get("source_status") == "LIVE" for item in result.get("tool_statuses", [])) else "UNAVAILABLE" if any(item.get("source_status") in {"UNAVAILABLE", "NOT_YET_AVAILABLE", "NEED_INFO"} for item in result.get("tool_statuses", [])) else "SIMULATED",
                "flight_data_status": "SIMULATED",
                "claim_result": result.get("calculation") or claim_result,
                "tool_calls": result.get("tool_calls", []),
                "tool_statuses": result.get("tool_statuses", []),
            }
        except GigaChatError as error:
            record(failure=error.reason)
            agent_failure = True
            agent_error = str(error)

    if modern and (catalog or names and asks_product_price(topic)) and not use_preview_trip:
        chosen = list(PRODUCTS) if catalog else names or [selected]
        return {
            "answer": local_product_answer(chosen, topic),
            "mode": "FALLBACK" if agent_failure else "LOCAL", "citations": current_product_context_facts(topic, selected),
            "policy_version": MVP_POLICY_VERSION, "source_status": "SIMULATED", "flight_data_status": "SIMULATED",
            "claim_result": guest_calc,
        }

    # Resolve ordinary destination weather separately from insurance retrieval. The historical
    # Yakutsk forecast is only for that airport, never a default for another city.
    weather_question = request.question.casefold().replace("ё", "е")
    wants_weather = re.search(r"погод|прогноз|видимост|температур|порыв|снегопад", weather_question)
    mixed = re.search(r"страх|полис|выплат|расчет|покры|рекомендац|статус|почему.{0,30}задерж|причин", weather_question)
    if wants_weather and not mixed and not request.event_type:
        city = question_destination(request.question)
        if not city and use_preview_trip:
            city = public_trip(preview_trip)["destination"]
        yakutsk = bool(city and city.lower().startswith("якутск")) or not city and policy and policy["flight_id"] == MVP_FLIGHT_ID
        if yakutsk:
            when = mvp_weather_date(request.question, request.history, policy["departure_date"] if policy else None)
            weather = airport_weather(when)
            text = f"{weather['signal']} {weather['recommendation']}"
            status = weather["source_status"]
            citations = [{"rule_id":"WEATHER-STATUS","text":text,"source_document":weather["source_url"],"source_version":weather["forecasted_at"]}]
        else:
            when = question_date(request.question) or (preview_trip.get("departure_date") if use_preview_trip else None)
            handlers = build_mvp_assistant_tools(request.question, request.history, None)
            weather = handlers["get_weather_forecast"]({"city":city or "", "date":str(when or "")})
            text = weather["message"]
            status = weather["source_status"]
            citations = weather.get("citations", [])
        return {**local_packet(text), "mode":"FALLBACK" if agent_failure else "LOCAL", "citations":citations,
                "source_status":status, "policy_version":MVP_POLICY_VERSION, "flight_data_status":"SIMULATED", "claim_result":None}

    normalized_question = request.question.lower().replace("ё", "е")
    retrieval_question = contextualize_question(request.question, request.history)
    current_product_context = request.product_id in PRODUCTS or has_current_product_reference(request.question, request.history)
    requested_plan = None if current_product_context else contextual_plan(request.question, request.history)
    chosen_plan = requested_plan or (policy["plan_id"] if policy and "мой полис" in normalized_question and not current_product_context else None)
    legacy_context = chosen_plan in {"basic", "extended"}
    if legacy_context and not current_product_context:
        direct_clauses = retrieve_clauses(request.question, chosen_plan)
        clauses = retrieve_clauses(retrieval_question, chosen_plan)
    else:
        direct_clauses = [*current_product_context_facts(request.question, request.product_id), *retrieve_current_help_clauses(request.question)]
        clauses = [*current_product_context_facts(retrieval_question, request.product_id), *retrieve_current_help_clauses(retrieval_question)]
    web_sources = []
    web_intent = any(term in retrieval_question.lower().replace("ё", "е") for term in ("сейчас", "сегодня", "последн", "актуаль", "официальн", "статус рейса", "правила авиакомпании", "правила возврата", "закон", "новост", "причин задерж", "какие причины", "аэропорт закрыт", "авиакомпания отмен"))
    only_scope = len(clauses) == 1 and clauses[0]["rule_id"] == "HELP-SCOPE"
    small_talk = bool(re.fullmatch(r"(?:кто ты|ты кто|подробнее|привет(?:ик)?(?:\s*,?\s*есть минутк\w*)?|здравствуйте|здравствуй|здрасьте|добрый день|доброе утро|добрый вечер|салют|хай|йо|здорово|спасибо(?: большое)?|благодарю|спс|пожалуйста|ок(?:ей)?|ясно|ага|ладно|хорошо(?:, так и сделаю)?|понял(?:а)?|да|нет|неа)[?!., ]*", normalized_question))
    capability_question = bool(re.search(r"что ты (?:умеешь|можешь)|чем ты можешь помочь|какие вопросы можно задать", normalized_question))
    direct_only_scope = len(direct_clauses) == 1 and direct_clauses[0]["rule_id"] == "HELP-SCOPE"
    contextual_followup = bool(request.history and is_contextual_follow_up(request.question))
    explicit_topic_change = bool(re.search(r"\b(?:а теперь|другая тема|кстати)\b", normalized_question))
    topic_correction = bool(re.search(r"(?:я спрашивал\w*.{0,30}билет|я про билет|я спрашивал не про страхов|ты меня не слушаешь)", normalized_question))
    previous_user_context = " ".join(turn.get("content", "") for turn in request.history if turn.get("role") == "user" and isinstance(turn.get("content"), str)).lower().replace("ё", "е")
    previous_insurance_topic = bool(re.search(r"страхов\w*|полис\w*|тариф\w*|альфа|евроинс", previous_user_context))
    insurance_specific = bool(re.search(r"страхов\w*|полис\w*|тариф\w*|выплат\w*|перевозчик\w*|рейс\w*|погод\w*|аэропорт\w*|чек\w*|квитанц\w*|гостиниц\w*|отел\w*|расход\w*|подтвержден\w*|задерж\w*|отмен\w*|багаж\w*", normalized_question)) or contextual_followup and previous_insurance_topic
    general_question = small_talk or topic_correction or not capability_question and not insurance_specific and (not contextual_followup or explicit_topic_change)
    if not small_talk and (web_intent or only_scope and not capability_question and not insurance_specific):
        web_sources = search_official(public_brief(request.question))
        clauses.extend(web_sources)
    asks_live_flight_status = asks_for_live_flight_status(request.question, request.history)
    if asks_live_flight_status:
        return {
            "answer": "Не удалось подтвердить актуальный статус именно этого рейса. Проверьте табло аэропорта или сайт/приложение авиакомпании.",
            "mode": "FALLBACK" if agent_failure else "LOCAL",
            "citations": web_sources,
            "policy_version": MVP_POLICY_VERSION,
            "source_status": "UNAVAILABLE",
            "flight_data_status": "SIMULATED",
            "claim_result": None,
        }
    forecast = None
    if (policy and policy["flight_id"] == MVP_FLIGHT_ID or "якутск" in normalized_question) and any(word in normalized_question for word in ("погод", "прогноз", "мороз", "ветер", "туман")):
        forecast = airport_weather(mvp_weather_date(request.question, request.history, policy["departure_date"] if policy else None))
        clauses.insert(0, {
            "rule_id": "WEATHER-STATUS",
            "text": f"{forecast['signal']} {forecast['recommendation']}",
            "source_document": forecast["source_url"],
            "source_version": forecast["forecasted_at"],
        })
    if policy and asks_for_trip_specific_context(request.question, request.history):
        clauses.insert(0, {
            "rule_id": "TRIP-CONTEXT",
            "text": f"Выбран учебный рейс {policy['flight_id']} на {policy['departure_date']}. Это демо-данные; фактический статус рейса не проверен.",
            "source_document": "user_trip",
            "source_version": policy["policy_version"],
        })
    asks_current_flight_event = bool(re.search(r"(?:сейчас|сегодня|в данный момент|на данный момент|по состоянию на сегодня).{0,90}(?:причин\w*.{0,30}(?:задерж|отмен)|(?:задерж|отмен)\w*.{0,30}причин|статус рейса)|(?:причин\w*.{0,30}(?:задерж|отмен)|(?:задерж|отмен)\w*.{0,30}причин).{0,90}(?:сейчас|сегодня|аэропорт)|(?:почему|из-за чего).{0,70}(?:отмен\w*|задерж\w*).{0,35}(?:сегодня|сейчас|прямо сейчас)", normalized_question))
    has_live_flight_data = any(item.get("rule_id") == "LIVE-FLIGHT-STATUS" for item in web_sources)
    if asks_current_flight_event and not has_live_flight_data:
        return {
            "answer": "Не удалось найти актуальное подтверждение причины в официальных источниках. Проверьте табло аэропорта или сообщения авиакомпании.",
            "mode": "FALLBACK" if agent_failure else "LOCAL",
            "citations": [],
            "policy_version": MVP_POLICY_VERSION,
            "source_status": "UNAVAILABLE",
            "flight_data_status": "SIMULATED",
            "claim_result": None,
        }
    claim_result = None
    if request.event_type and policy:
        claim_result = evaluate_claim(
            policy["plan_id"],
            request.event_type,
            request.delay_hours,
            request.expenses_rub,
            request.carrier_confirmed,
            request.expense_documents,
            delay_minutes=request.delay_minutes,
        )
    elif not request.event_type:
        inferred = infer_claim_inputs(retrieval_question, chosen_plan)
        if inferred:
            claim_result = evaluate_claim(
                inferred["plan_id"],
                inferred["event_type"],
                inferred["delay_minutes"] / 60,
                inferred["expenses_rub"],
                inferred["carrier_confirmed"],
                inferred["expense_documents"],
                delay_minutes=inferred["delay_minutes"],
            )
    if claim_result:
        known_ids = {item["rule_id"] for item in clauses}
        clauses.extend(
            {**item, "source_document": "docs/mvp-terms.md", "source_version": policy["policy_version"] if policy else MVP_POLICY_VERSION}
            for item in claim_result["citations"]
            if item["rule_id"] not in known_ids
        )

    if general_question:
        answer = "Не удалось подтвердить ответ по доступным источникам."
        mode = "LOCAL"
        general_facts = retrieve_clauses(request.question + " возврат билета") if topic_correction else [item for item in direct_clauses if item.get("rule_id") == "HELP-SCOPE"]
        if not general_facts:
            general_facts = [item for item in retrieve_current_help_clauses("") if item.get("rule_id") == "HELP-SCOPE"]
        citations = [*general_facts, *web_sources]
        current_request = bool(re.search(r"(?:сейчас|сегодня|завтра|актуальн\w*|последн\w*|текущ\w*|по состоянию|статус рейса|свеж\w* данн|на данный момент)", request.question.lower().replace("ё", "е")))
        if current_request and not web_sources:
            answer = "Не удалось найти актуальное подтверждение в официальных источниках. Проверьте сайт или приложение авиакомпании либо табло аэропорта."
            return {
                "answer": answer,
                "mode": "FALLBACK" if agent_failure else "LOCAL",
                "citations": citations,
                "policy_version": MVP_POLICY_VERSION,
                "source_status": "UNAVAILABLE",
                "flight_data_status": "SIMULATED",
                "claim_result": None,
            }
        if request.external_ai_consent and gigachat_configured() and not agent_failure:
            try:
                answer = gigachat_explain_general(request.question, web_sources, request.history, general_facts)
                mode = "GIGACHAT"
            except GigaChatError as error:
                mode = "FALLBACK"
                answer = error.fallback_answer or "Не удалось сформировать ответ. Попробуйте переформулировать вопрос."
        if agent_failure:
            mode = "FALLBACK"
            answer = "Не удалось сформировать ответ. Попробуйте переформулировать вопрос."
        return {
            "answer": answer,
            "mode": mode,
            "citations": citations,
            "policy_version": MVP_POLICY_VERSION,
            "source_status": "LIVE" if web_sources else "SIMULATED",
            "flight_data_status": "SIMULATED",
            "claim_result": None,
        }

    if agent_failure and not policy:
        current_facts = current_product_context_facts(retrieval_question, request.product_id)
        current_help = retrieve_current_help_clauses(retrieval_question)
        current_facts.extend(current_help)
        answer = local_product_answer([request.product_id] if request.product_id in PRODUCTS else list(PRODUCTS), request.question) if asks_for_insurance_benefit(request.question) else grounded_guard_fallback(request.question, agent_error, request.history, facts=current_facts)
        if use_preview_trip and asks_for_insurance_benefit(request.question):
            answer = local_trip_benefit_answer(preview_trip, request.product_id)
        if not answer:
            cited_rules = {item.get("rule_id") for item in current_help}
            if "HELP-PURCHASE" in cited_rules:
                answer = " ".join(str(item.get("text", "")).strip() for item in current_help if item.get("rule_id") in {"HELP-PRODUCT-CHOICE", "HELP-PURCHASE"} and item.get("text"))
            elif "HELP-SCOPE" in cited_rules:
                answer = next(str(item.get("text", "")).strip() for item in current_help if item.get("rule_id") == "HELP-SCOPE")
            else:
                answer = "В актуальных учебных карточках подтверждены условия расчёта задержки. По остальной части вопроса проверенных данных не нашёл."
        return {
            "answer": answer,
            "mode": "FALLBACK",
            "citations": current_facts,
            "policy_version": MVP_POLICY_VERSION,
            "source_status": "SIMULATED",
            "flight_data_status": "SIMULATED",
            "claim_result": None,
        }

    if claim_result:
        local_answer = format_claim_result(claim_result)
    elif not legacy_context and not request.product_id and re.search(r"задерж\w*", normalized_question) and re.search(r"(?:ровно\s*)?4\s*час|240\s*минут", normalized_question):
        local_answer = "Ровно 4 часа достигают порога Евроинса (от 240 минут включительно), но не порога Альфы (строго больше 240 минут). Это только проверка порога; остальные условия выплаты не проверены."
    elif not legacy_context and not request.product_id and re.search(r"задерж\w*", normalized_question) and re.search(r"(?:\b3\s*час|180\s*минут)", normalized_question):
        local_answer = "При задержке 3 часа порог ни одной из двух учебных карточек не достигнут, выплата по ним не рассчитывается."
    elif asks_for_insurance_benefit(request.question) and not legacy_context:
        local_answer = local_product_answer([request.product_id] if request.product_id in PRODUCTS else list(PRODUCTS), request.question)
    elif legacy_context and forecast and any(word in normalized_question for word in ("защит", "страхов", "тариф")):
        local_answer = f"{forecast['signal']} Оба учебных тарифа покрывают задержку от 4 часов. Расширенный также покрывает отмену по условиям; потеря багажа не покрывается."
    elif clauses:
        rule_ids = {item["rule_id"] for item in clauses}
        delay_hours = re.search(r"(\d+(?:[.,]\d+)?)\s*час", normalized_question)
        if requested_plan == "basic" and any(word in normalized_question for word in ("покрыва", "страхов", "защит", "полис", "тариф")):
            local_answer = "Базовый учебный тариф покрывает задержку от 4 часов. Отмену рейса и потерю багажа он не покрывает."
        elif requested_plan == "extended" and any(word in normalized_question for word in ("покрыва", "страхов", "защит", "полис", "тариф")):
            local_answer = "Расширенный учебный тариф покрывает задержку от 4 часов и отмену рейса по условиям. Потеря багажа не покрывается."
        elif delay_hours and "DELAY-4H" in rule_ids:
            if float(delay_hours.group(1).replace(",", ".")) < 4:
                local_answer = "Задержка менее 4 часов по учебным условиям не оплачивается."
            else:
                local_answer = "Задержка от 4 часов входит в оба учебных тарифа. Для выплаты нужно подтверждение от перевозчика; сумму определяет программа по условиям полиса."
        elif {"DELAY-4H", "CANCEL-EXTENDED", "BAGGAGE-EXCLUDED"}.issubset(rule_ids) and not any(word in normalized_question for word in ("документ", "задерж", "отмен", "багаж")):
            local_answer = "Оба учебных тарифа покрывают задержку от 4 часов. Расширенный также покрывает отмену рейса по условиям. Потеря багажа не покрывается."
        elif "документ" in normalized_question or "справк" in normalized_question:
            evidence = [item["text"] for item in clauses if item["rule_id"] in ("CARRIER-EVIDENCE", "EXPENSE-EVIDENCE")]
            current_docs = [item["text"] for item in clauses if item["rule_id"].endswith("-DOCUMENTS")]
            local_answer = " ".join(evidence or current_docs) or "Уточните, для какой карточки и какого события нужны документы."
        elif legacy_context and "HELP-DELAY-CAUSES" in rule_ids:
            local_answer = "Учебные условия не перечисляют причины задержки. Оба тарифа покрывают подтверждённую перевозчиком задержку от 4 часов. При отмене только расширенный тариф покрывает подтверждённые невозвратные расходы; возврат билета зависит от авиакомпании и тарифа."
        else:
            useful = next((c["text"] for c in clauses
                           if not c["rule_id"].endswith(("-PRODUCT", "-PRICE")) and c["rule_id"] != "HELP-SCOPE"
                           and not (not legacy_context and c["rule_id"] == "HELP-DELAY-CAUSES")), None)
            local_answer = useful or "В демо есть условия по задержке авиарейса. Вас интересует покрытие, стоимость или расчёт выплаты?"
    else:
        local_answer = "Не нашёл подходящий пункт в материалах проекта и не смог подтвердить ответ официальными источниками."

    mode = "FALLBACK" if agent_failure else "LOCAL"
    answer = local_answer
    if request.external_ai_consent and gigachat_configured() and clauses and not agent_failure:
        try:
            answer = gigachat_explain(request.question, clauses, claim_result, request.history)
            mode = "GIGACHAT"
        except GigaChatError as error:
            if claim_result:
                answer = local_answer
            elif error.fallback_answer:
                answer = error.fallback_answer
            mode = "FALLBACK"

    if claim_result and forecast and any(word in normalized_question for word in ("погод", "прогноз", "мороз", "ветер", "туман", "снег", "видимост")):
        normalized_answer = answer.lower().replace("ё", "е")
        mentions_weather = bool(re.search(r"погод|прогноз|ветер|температур|видимост|снег", normalized_answer))
        separates_forecast_from_status = bool(re.search(r"не\s+(?:подтверждает|доказывает|показывает).{0,45}задержк|статус рейса.{0,30}не проверен", normalized_answer))
        note = forecast.get("signal", "Погодный прогноз сейчас недоступен.").rstrip(" .")
        if forecast.get("source_status") == "LIVE":
            if not mentions_weather:
                note = f"{forecast.get('risk_label', 'Погодный сигнал')}: {note}"
            if not separates_forecast_from_status:
                note += ". Прогноз не подтверждает задержку конкретного рейса"
        elif not separates_forecast_from_status:
            note += ". Статус рейса этим прогнозом не проверен"
        answer = f"{answer.rstrip()} {note}."

    if use_preview_trip and asks_for_insurance_benefit(request.question) and not claim_result and mode != "GIGACHAT":
        answer = local_trip_benefit_answer(preview_trip, request.product_id)

    return {
        "answer": answer,
        "mode": mode,
        "citations": clauses,
        "policy_version": MVP_POLICY_VERSION,
        "source_status": "LIVE" if web_sources or forecast and forecast.get("source_status") == "LIVE" else "SIMULATED",
        "flight_data_status": "SIMULATED",
        "claim_result": claim_result,
    }


def find_knowledge(question: str, history: list[AssistantTurn]):
    normalized = question.lower().replace("ё", "е")
    for topic, keywords in TOPIC_KEYWORDS.items():
        if any(keyword.replace("ё", "е") in normalized for keyword in keywords):
            return topic
    for turn in reversed(history):
        if turn.role == "assistant" and turn.topic in KNOWLEDGE_BY_TOPIC:
            return turn.topic
    return "product"


@app.post("/api/assistant")
def answer_insurance_question(request: MvpAssistantRequest, browser_request: Request = None):
    result = answer_mvp_question(request,browser_request)
    source_names = list(dict.fromkeys(
        str(item.get("source_document", "")).strip()
        for item in result.get("citations", [])
        if item.get("source_document")
    ))
    result["source"] = " · ".join(source_names) or "Учебная база условий"
    return result


@app.post("/api/policies")
def create_policy(request: PolicyRequest, browser_request: Request, response: Response):
    owner=legacy_owner(browser_request,response)
    if not request.consent:
        raise HTTPException(status_code=422, detail="Для оформления нужно согласие покупателя.")
    if request.policy_version != POLICY_VERSION:
        raise HTTPException(status_code=422, detail="Для демо доступна только текущая версия условий.")

    try:
        datetime.strptime(request.departure_date, "%Y-%m-%d")
    except ValueError as error:
        raise HTTPException(status_code=422, detail="Укажите дату в формате ГГГГ-ММ-ДД.") from error

    with connect_database() as connection:
        connection.execute(
            "INSERT OR IGNORE INTO scoped_policies (policy_id, owner_key, flight_id, departure_date, policy_version, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                str(uuid.uuid4()), owner,
                request.flight_id,
                request.departure_date,
                request.policy_version,
                datetime.now(timezone.utc).isoformat()
            )
        )
        created = connection.total_changes == 1
        policy = connection.execute(
            "SELECT * FROM scoped_policies WHERE owner_key=? AND flight_id = ? AND departure_date = ? AND policy_version = ?",
            (owner,request.flight_id, request.departure_date, request.policy_version)
        ).fetchone()

    return {**public_legacy(policy), "created": created}


@app.get("/api/policies/{policy_id}")
def get_policy(policy_id: str, browser_request: Request):
    with connect_database() as connection:
        policy = connection.execute(
            "SELECT * FROM scoped_policies WHERE policy_id = ? AND owner_key=?",
            (policy_id,legacy_owner(browser_request))
        ).fetchone()

    if not policy:
        raise HTTPException(status_code=404, detail="Полис не найден.")

    return public_legacy(policy)


@app.get("/")
def index():
    return RedirectResponse("/mvp/", status_code=307)


app.include_router(product_router)
app.mount("/mvp", StaticFiles(directory=ROOT / "mvp", html=True), name="mvp")
