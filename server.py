import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field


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

app = FastAPI(title="Страховка в один клик")


class PolicyRequest(BaseModel):
    flight_id: str = Field(min_length=1, max_length=80)
    departure_date: str = Field(min_length=10, max_length=10)
    policy_version: str = Field(default=POLICY_VERSION, min_length=1, max_length=40)
    consent: bool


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


@app.on_event("startup")
def startup():
    initialize_database()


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


@app.get("/")
def index():
    return FileResponse(ROOT / "index.html")


app.mount("/", StaticFiles(directory=ROOT), name="assets")
