import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend import server
from backend.gigachat_client import configured


def main():
    if not configured():
        raise SystemExit("GigaChat credential is not configured in the local environment.")
    output_dir = Path(__file__).resolve().parent / "results"
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output_path = output_dir / f"http-integration-{stamp}.json"
    question = "Какие условия учебного тарифа действуют при задержке рейса от 4 часов?"
    database_path = ROOT / "data" / f"http-integration-{uuid.uuid4().hex}.sqlite3"
    try:
        with patch.object(server, "DATABASE", database_path):
            server.initialize_database()
            with TestClient(server.app) as client:
                status_response = client.get("/api/mvp/assistant/status")
                response = client.post("/api/mvp/assistant", json={
                    "question": question,
                    "history": [
                        {"role": "user", "content": "Я лечу по базовому учебному тарифу."},
                        {"role": "assistant", "content": "Задержка от 4 часов включительно покрывается обоими тарифами."},
                    ],
                    "external_ai_consent": True,
                })
    finally:
        database_path.unlink(missing_ok=True)
    result = {
        "timestamp_utc": stamp,
        "http_status": response.status_code,
        "assistant_status_http": status_response.status_code,
        "gigachat_configured": status_response.json().get("gigachat_configured"),
        "question": question,
    }
    if response.status_code == 200:
        body = response.json()
        result.update({
            "mode": body.get("mode"),
            "answer": body.get("answer"),
            "source_status": body.get("source_status"),
            "sources": [
                {
                    "rule_id": item.get("rule_id"),
                    "source_document": item.get("source_document"),
                }
                for item in body.get("citations", [])
            ],
            "claim_result": body.get("claim_result"),
        })
    else:
        result["error"] = response.text[:2000]
    output_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"result": str(output_path), **result}, ensure_ascii=True), flush=True)
    if response.status_code != 200 or result.get("mode") != "GIGACHAT":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
