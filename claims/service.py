"""Обращение по событию: входные данные, расчёт и хранение в SQLite.

Без FastAPI, чтобы проверяться обычным unittest. server.py только вызывает эти функции.
"""

import json
import uuid
from datetime import datetime, timezone

from .engine import evaluate_claim

CLAIMS_TABLE = """CREATE TABLE IF NOT EXISTS claims (
    claim_id TEXT PRIMARY KEY,
    policy_id TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    event_date TEXT NOT NULL,
    description TEXT NOT NULL,
    inputs_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    decision TEXT NOT NULL,
    amount REAL,
    currency TEXT,
    created_at TEXT NOT NULL
)"""

# Поля, которые форма обращения пока не спрашивает. Значения по умолчанию
# взяты из таблицы расчётов: полис действует, причина покрыта, нарушений нет.
# Причина задержки и документы в демо проверяются отдельно.
DEFAULT_INPUTS = {
    "policy_active": True,
    "cause_covered": True,
    "document_fraud_confirmed": False,
    "passenger_late": False,
    "arrival_only": False,
    "registered": True,
    "voluntary_refusal": False,
    "aggregate_sufficient": True,
}


def build_inputs(delay_minutes, carrier_confirmation):
    return {**DEFAULT_INPUTS, "delay_minutes": delay_minutes, "carrier_confirmation": bool(carrier_confirmation)}


def initialize(connection):
    connection.execute(CLAIMS_TABLE)


def submit_claim(connection, policy_id, policy_version, event_date, description, delay_minutes, carrier_confirmation):
    """Считает решение, сохраняет обращение и возвращает его целиком."""
    inputs = build_inputs(delay_minutes, carrier_confirmation)
    result = evaluate_claim(policy_version, inputs)
    claim = {
        "claim_id": str(uuid.uuid4()),
        "policy_id": policy_id,
        "policy_version": policy_version,
        "event_date": event_date,
        "description": description,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "result": result,
    }
    connection.execute(
        "INSERT INTO claims (claim_id, policy_id, policy_version, event_date, description, inputs_json, result_json, decision, amount, currency, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            claim["claim_id"], policy_id, policy_version, event_date, description,
            json.dumps(inputs, ensure_ascii=False), json.dumps(result, ensure_ascii=False),
            result["decision"], result["amount"], result["currency"], claim["created_at"],
        ),
    )
    return claim


def load_claim(connection, claim_id):
    row = connection.execute("SELECT * FROM claims WHERE claim_id = ?", (claim_id,)).fetchone()
    if row is None:
        return None
    return {
        "claim_id": row["claim_id"],
        "policy_id": row["policy_id"],
        "policy_version": row["policy_version"],
        "event_date": row["event_date"],
        "description": row["description"],
        "created_at": row["created_at"],
        "result": json.loads(row["result_json"]),
    }


def list_claims(connection, policy_id, limit=50):
    """Обращения по одному полису, новые первыми."""
    rows = connection.execute(
        "SELECT * FROM claims WHERE policy_id = ? ORDER BY created_at DESC LIMIT ?",
        (policy_id, limit),
    ).fetchall()
    return [
        {
            "claim_id": row["claim_id"],
            "policy_id": row["policy_id"],
            "policy_version": row["policy_version"],
            "event_date": row["event_date"],
            "description": row["description"],
            "created_at": row["created_at"],
            "result": json.loads(row["result_json"]),
        }
        for row in rows
    ]
