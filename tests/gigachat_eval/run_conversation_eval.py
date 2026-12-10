import argparse
import json
import statistics
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tests.gigachat_eval.run_direct_eval import CONFIGS, balanced_sample, invoke, load_rows
from tests.gigachat_eval.scoring_v4 import evaluate_v4
from tests.gigachat_eval.v10.scoring_v11 import evaluate_v11
from backend import gigachat_client, server
from backend.gigachat_client import GigaChatError


EVAL_ROOT = Path(__file__).resolve().parent
RESULTS = EVAL_ROOT / "results"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=EVAL_ROOT / "conversation_control_v6.jsonl")
    parser.add_argument("--config", choices=tuple(CONFIGS), default="selected")
    parser.add_argument("--limit", type=int, default=250)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--output-label", default="conversation-v6")
    parser.add_argument("--ids", nargs="*")
    parser.add_argument("--rubric", choices=("v4", "v11"), default="v4")
    args = parser.parse_args()
    cases = load_rows(args.dataset)
    if args.ids:
        wanted = set(args.ids)
        cases = [case for case in cases if case["id"] in wanted]
    elif args.limit < len(cases):
        cases = balanced_sample(cases, args.offset + args.limit)[args.offset:args.offset + args.limit]
    else:
        cases = cases[args.offset:args.offset + args.limit]
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = RESULTS / f"{args.output_label}-{args.config}-{stamp}.jsonl"
    print(json.dumps({"count": len(cases), "config": args.config, "output": str(path)}, ensure_ascii=False), flush=True)
    evaluator = evaluate_v11 if args.rubric == "v11" else evaluate_v4
    pass_key = "ok_v11" if args.rubric == "v11" else "ok_v4"
    score_key = "mean_score_v11" if args.rubric == "v11" else "mean_score_v4"
    elapsed = []
    events = []
    validation_rejections = []
    model_attempts = []
    original_request = gigachat_client.request_json
    original_explain = server.gigachat_explain

    def traced_explain(*args, **kwargs):
        kwargs["trace_callback"] = model_attempts.append
        try:
            return original_explain(*args, **kwargs)
        except GigaChatError as error:
            validation_rejections.append(str(error))
            raise

    def traced(url, data, headers):
        started = time.perf_counter()
        try:
            response = original_request(url, data, headers)
        except Exception as error:
            if url == gigachat_client.CHAT_URL:
                events.append({
                    "latency_seconds": round(time.perf_counter() - started, 3),
                    "api_error": f"{type(error).__name__}: {error}",
                    "response_text": "",
                })
            raise
        if url == gigachat_client.CHAT_URL:
            usage = response.get("usage", {})
            choices = response.get("choices", [])
            events.append({
                "latency_seconds": round(time.perf_counter() - started, 3),
                "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
                "total_tokens": usage.get("total_tokens"),
                "finish_reason": choices[0].get("finish_reason") if choices else None,
                "response_text": choices[0].get("message", {}).get("content", "")[:4000] if choices else "",
            })

        return response

    database_path = ROOT / "data" / f"conversation-eval-{uuid.uuid4().hex}.sqlite3"
    old_config = dict(gigachat_client.CHAT_GENERATION)
    gigachat_client.CHAT_GENERATION.clear()
    gigachat_client.CHAT_GENERATION.update(CONFIGS[args.config])
    try:
        with patch.object(server, "DATABASE", database_path):
            server.initialize_database()
            with TestClient(server.app) as client, patch.object(gigachat_client, "request_json", side_effect=traced), patch.object(server, "gigachat_explain", side_effect=traced_explain):
                with path.open("w", encoding="utf-8") as output:
                    for index, case in enumerate(cases, 1):
                        started = time.perf_counter()
                        try:
                            response = client.post("/api/mvp/assistant", json={
                                "question": case["question"],
                                "history": case.get("history", []),
                                "external_ai_consent": True,
                            })
                            body = response.json()
                            answer = body.get("answer", "")
                            mode = body.get("mode", "ERROR")
                            api_error = None if response.status_code == 200 else f"HTTP {response.status_code}: {body}"
                            citations = body.get("citations", [])
                            api_usage = list(events)
                            attempts = [
                                {
                                    **attempt,
                                    "raw_answer": api_usage[index].get("response_text", attempt.get("candidate_answer", "")) if index < len(api_usage) else attempt.get("candidate_answer", ""),
                                    "usage": api_usage[index] if index < len(api_usage) else None,
                                }
                                for index, attempt in enumerate(model_attempts)
                            ]
                            row = {
                                **case,
                                "answer": answer,
                                "final_answer_shown": answer,
                                "initial_model_answer": attempts[0]["raw_answer"] if attempts else None,
                                "retry_answers": [attempt["raw_answer"] for attempt in attempts[1:]],
                                "model_attempts": attempts,
                                "mode": mode,
                                "http_status": response.status_code,
                                "citations": citations,
                                "source_status": body.get("source_status"),
                                "claim_result": body.get("claim_result"),
                                "elapsed_seconds": round(time.perf_counter() - started, 3),
                                "api_calls": len(api_usage),
                                "api_usage": api_usage,
                                "input_tokens": sum(item.get("prompt_tokens") or 0 for item in api_usage),
                                "output_tokens": sum(item.get("completion_tokens") or 0 for item in api_usage),
                                "total_tokens": sum(item.get("total_tokens") or 0 for item in api_usage),
                                "error": api_error,
                                "validation_rejections": list(validation_rejections),
                            }
                        except Exception as error:
                            api_usage = list(events)
                            attempts = [
                                {
                                    **attempt,
                                    "raw_answer": api_usage[index].get("response_text", attempt.get("candidate_answer", "")) if index < len(api_usage) else attempt.get("candidate_answer", ""),
                                    "usage": api_usage[index] if index < len(api_usage) else None,
                                }
                                for index, attempt in enumerate(model_attempts)
                            ]
                            answer = ""
                            mode = "ERROR"
                            row = {
                                **case,
                                "answer": "",
                                "final_answer_shown": "",
                                "initial_model_answer": attempts[0]["raw_answer"] if attempts else None,
                                "retry_answers": [attempt["raw_answer"] for attempt in attempts[1:]],
                                "model_attempts": attempts,
                                "mode": "ERROR",
                                "http_status": None,
                                "citations": [],
                                "source_status": None,
                                "claim_result": None,
                                "elapsed_seconds": round(time.perf_counter() - started, 3),
                                "api_calls": len(api_usage),
                                "api_usage": api_usage,
                                "input_tokens": sum(item.get("prompt_tokens") or 0 for item in api_usage),
                                "output_tokens": sum(item.get("completion_tokens") or 0 for item in api_usage),
                                "total_tokens": sum(item.get("total_tokens") or 0 for item in api_usage),
                                "error": f"{type(error).__name__}: {error}",
                                "validation_rejections": list(validation_rejections),
                            }
                        events.clear()
                        validation_rejections.clear()
                        model_attempts.clear()
                        row.update(evaluator(row, answer, mode))
                        output.write(json.dumps(row, ensure_ascii=False) + "\n")
                        output.flush()
                        elapsed.append(row.get("elapsed_seconds") or 0)
                        print(json.dumps({"done": index, "id": row["id"], "category": row["category"], "mode": mode, "http": row["http_status"], "calls": row["api_calls"], "tokens": row["total_tokens"], "score": row.get(score_key), "ok": row.get(pass_key), "issues": row.get(f"issues_{args.rubric}"), "error": row.get("error")}, ensure_ascii=False), flush=True)
    finally:
        gigachat_client.CHAT_GENERATION.clear()
        gigachat_client.CHAT_GENERATION.update(old_config)
        database_path.unlink(missing_ok=True)
    rows = load_rows(path)
    print(json.dumps({
        "result": str(path),
        "completed": len(rows),
        "passed": sum(bool(row.get(pass_key)) for row in rows),
        "mean_score": round(statistics.mean(row[score_key] for row in rows if row.get(score_key) is not None), 3) if rows else None,
        "mean_elapsed_seconds": round(statistics.mean(elapsed), 3) if elapsed else None,
        "api_calls": sum(row.get("api_calls", 0) for row in rows),
        "input_tokens": sum(row.get("input_tokens", 0) for row in rows),
        "output_tokens": sum(row.get("output_tokens", 0) for row in rows),
        "total_tokens": sum(row.get("total_tokens", 0) for row in rows),
        "modes": {mode: sum(row.get("mode") == mode for row in rows) for mode in sorted({row.get("mode") for row in rows})},
    }, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
