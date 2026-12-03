import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from claims import load_models, service as claim_service
from static_rules import is_public_path


ROOT = Path(__file__).resolve().parent
DATABASE = ROOT / "data" / "policies.sqlite3"
POLICY_VERSION = "demo-v1"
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


class SiteFiles(StaticFiles):
    """Статика сайта без базы данных, кода и служебных папок."""

    async def get_response(self, path, scope):
        if not is_public_path(path):
            raise HTTPException(status_code=404)
        return await super().get_response(path, scope)


class PolicyRequest(BaseModel):
    flight_id: str = Field(min_length=1, max_length=80)
    departure_date: str = Field(min_length=10, max_length=10)
    policy_version: str = Field(default=POLICY_VERSION, min_length=1, max_length=40)
    consent: bool


class ClaimRequest(BaseModel):
    policy_id: str = Field(min_length=1, max_length=80)
    policy_version: str = Field(default=POLICY_VERSION, min_length=1, max_length=40)
    event_date: str = Field(min_length=10, max_length=10)
    description: str = Field(min_length=1, max_length=2000)
    delay_minutes: int | None = Field(default=None, ge=0, le=20000)
    carrier_confirmation: bool = False


class AssistantTurn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(min_length=1, max_length=1000)
    topic: str | None = Field(default=None, max_length=40)


class AssistantRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    history: list[AssistantTurn] = Field(default_factory=list, max_length=12)


def connect_database():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    return connection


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
        claim_service.initialize(connection)
        connection.execute(
            """CREATE TABLE IF NOT EXISTS policy_knowledge (
                topic TEXT PRIMARY KEY,
                question TEXT NOT NULL,
                answer TEXT NOT NULL,
                version TEXT NOT NULL
            )"""
        )
        connection.executemany(
            "INSERT INTO policy_knowledge (topic, question, answer, version) VALUES (?, ?, ?, ?) ON CONFLICT(topic) DO UPDATE SET question = excluded.question, answer = excluded.answer, version = excluded.version",
            [(topic, question, answer, POLICY_VERSION) for topic, question, answer in KNOWLEDGE_BASE]
        )


@app.on_event("startup")
def startup():
    initialize_database()


@app.get("/api/status")
def status():
    return {"server": True, "policy_version": POLICY_VERSION, "claims": True}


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
def answer_insurance_question(request: AssistantRequest):
    topic = find_knowledge(request.question.strip(), request.history)
    with connect_database() as connection:
        entry = connection.execute(
            "SELECT question, answer, version FROM policy_knowledge WHERE topic = ?",
            (topic,)
        ).fetchone()

    if not entry:
        raise HTTPException(status_code=503, detail="Учебная база условий пока недоступна.")

    return {
        "answer": entry["answer"],
        "source": f"Учебная база условий · {entry['version']}",
        "topic": topic
    }


@app.post("/api/policies")
def create_policy(request: PolicyRequest):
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
            "INSERT OR IGNORE INTO policies (policy_id, flight_id, departure_date, policy_version, created_at) VALUES (?, ?, ?, ?, ?)",
            (
                str(uuid.uuid4()),
                request.flight_id,
                request.departure_date,
                request.policy_version,
                datetime.now(timezone.utc).isoformat()
            )
        )
        created = connection.total_changes == 1
        policy = connection.execute(
            "SELECT * FROM policies WHERE flight_id = ? AND departure_date = ? AND policy_version = ?",
            (request.flight_id, request.departure_date, request.policy_version)
        ).fetchone()

    return {**dict(policy), "created": created}


@app.get("/api/policies")
def list_policies(ids: str = ""):
    wanted = [item.strip() for item in ids.split(",") if item.strip()][:50]
    if not wanted:
        return []
    marks = ",".join("?" for _ in wanted)
    with connect_database() as connection:
        rows = connection.execute(
            f"SELECT * FROM policies WHERE policy_id IN ({marks}) ORDER BY created_at DESC",
            wanted,
        ).fetchall()
    return [dict(row) for row in rows]


@app.get("/api/policies/{policy_id}")
def get_policy(policy_id: str):
    with connect_database() as connection:
        policy = connection.execute(
            "SELECT * FROM policies WHERE policy_id = ?",
            (policy_id,)
        ).fetchone()

    if not policy:
        raise HTTPException(status_code=404, detail="Полис не найден.")

    return dict(policy)


@app.post("/api/claims")
def create_claim(request: ClaimRequest):
    if request.policy_version not in load_models():
        raise HTTPException(status_code=422, detail="Для этой версии условий расчёт недоступен.")
    try:
        datetime.strptime(request.event_date, "%Y-%m-%d")
    except ValueError as error:
        raise HTTPException(status_code=422, detail="Укажите дату в формате ГГГГ-ММ-ДД.") from error

    with connect_database() as connection:
        return claim_service.submit_claim(
            connection, request.policy_id, request.policy_version, request.event_date,
            request.description, request.delay_minutes, request.carrier_confirmation,
        )


@app.get("/api/claims")
def list_claims(policy_id: str):
    with connect_database() as connection:
        return claim_service.list_claims(connection, policy_id)


@app.get("/api/claims/{claim_id}")
def get_claim(claim_id: str):
    with connect_database() as connection:
        claim = claim_service.load_claim(connection, claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail="Обращение не найдено.")
    return claim


@app.get("/")
def index():
    return FileResponse(ROOT / "index.html")


app.mount("/", SiteFiles(directory=ROOT), name="assets")
