import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from fastapi.testclient import TestClient

from backend import gigachat_client, product_api, server
from tests.gigachat_eval.v10 import token_budget


ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"


def main():
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output = RESULTS / f"v10-http-smoke-{stamp}.json"
    if not gigachat_client.configured():
        output.write_text(json.dumps({"status": "skipped", "reason": "GigaChat credentials are not configured."}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"status": "skipped", "output": str(output)}, ensure_ascii=False))
        raise SystemExit(2)

    original_server_database = server.DATABASE
    original_product_database = product_api.DATABASE
    usage_events = []
    original_request = gigachat_client.request_json
    run_id = f"v10-http-smoke-{stamp}"
    temp_root = RESULTS / f".http-smoke-db-{stamp}"
    temp_root.mkdir()

    def traced(url, data, headers):
        if url != gigachat_client.CHAT_URL:
            return original_request(url, data, headers)
        call_id = token_budget.reserve(run_id, "HTTP-BAGGAGE-001", "selected", data)
        started = time.perf_counter()
        try:
            response = original_request(url, data, headers)
        except Exception as error:
            token_budget.settle_unknown(call_id, error)
            raise
        choices = response.get("choices", [])
        response_text = choices[0].get("message", {}).get("content", "") if choices else ""
        usage = response.get("usage", {})
        token_budget.settle(call_id, usage, response_text)
        usage_events.append({
            "latency_seconds": round(time.perf_counter() - started, 3),
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "total_tokens": usage.get("total_tokens"),
            "finish_reason": choices[0].get("finish_reason") if choices else None,
        })
        return response

    try:
        server.DATABASE = temp_root / "server.sqlite3"
        product_api.DATABASE = temp_root / "product.sqlite3"
        with patch.object(gigachat_client, "request_json", side_effect=traced):
            with TestClient(server.app) as client:
                response = client.post("/api/mvp/assistant", json={
                    "question": "Потеря багажа покрывается учебными тарифами?",
                    "external_ai_consent": True,
                })
            body = response.json()
            result = {
                "status": "passed" if response.status_code == 200 and body.get("mode") == "GIGACHAT" else "failed",
                "http_status": response.status_code,
                "mode": body.get("mode"),
                "answer": body.get("answer"),
                "citation_rule_ids": sorted({item.get("rule_id") for item in body.get("citations", []) if item.get("rule_id")}),
                "api_usage": usage_events,
                "token_budget": token_budget.current_usage(),
            }
            output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(json.dumps({"status": result["status"], "http_status": response.status_code, "mode": result["mode"], "output": str(output), "token_budget": result["token_budget"]}, ensure_ascii=False))
            if result["status"] != "passed":
                raise SystemExit(1)
    finally:
        server.DATABASE = original_server_database
        product_api.DATABASE = original_product_database
        for item in temp_root.iterdir():
            if item.is_file():
                item.unlink()
        temp_root.rmdir()


if __name__ == "__main__":
    main()
