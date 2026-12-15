import argparse
import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

import backend.gigachat_client as gigachat_client
import backend.server as server
try:
    from fastapi.testclient import TestClient
except RuntimeError:
    from tests.asgi_client import ASGITestClient as TestClient
from tests.gigachat_eval.v10 import token_budget
from tests.gigachat_eval.v10.scoring_v11 import evaluate_v11


OUTPUT = Path(__file__).resolve().parent
DATASETS = {
    "main": OUTPUT / "main-2000.jsonl",
    "control": OUTPUT / "control-300.jsonl",
    "naturalness": OUTPUT / "naturalness-30.jsonl",
}


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def balanced(rows, limit):
    grouped = {}
    for row in rows:
        grouped.setdefault(row["category"], []).append(row)
    selected = []
    while len(selected) < min(limit, len(rows)):
        advanced = False
        for category in sorted(grouped):
            if grouped[category] and len(selected) < limit:
                selected.append(grouped[category].pop(0))
                advanced = True
        if not advanced:
            break
    return selected


def configured():
    return bool(server.gigachat_configured())


def append_jsonl(path, row):
    with path.open("a", encoding="utf-8", newline="\n") as output:
        output.write(json.dumps(row, ensure_ascii=False) + "\n")
        output.flush()


def traced_request(original_request, run_id, case_id, events):
    def request(url, data, headers):
        if url != gigachat_client.CHAT_URL:
            return original_request(url, data, headers)
        call_id = token_budget.reserve(run_id, case_id, "v13-agent-tools", data)
        started = time.perf_counter()
        try:
            response = original_request(url, data, headers)
        except Exception as error:
            token_budget.settle_unknown(call_id, error)
            cause = error.__cause__
            events.append({
                "latency_seconds": round(time.perf_counter() - started, 3),
                "error_type": type(error).__name__,
                "http_status": cause.code if isinstance(cause, HTTPError) else None,
                "network_error_type": type(cause).__name__ if isinstance(cause, URLError) else None,
            })
            raise
        usage = response.get("usage", {})
        choices = response.get("choices", [])
        choice = choices[0] if choices and isinstance(choices[0], dict) else {}
        message = choice.get("message", {}) if isinstance(choice, dict) else {}
        response_text = message.get("content", "") if isinstance(message, dict) else ""
        token_budget.settle(call_id, usage, response_text)
        events.append({
            "latency_seconds": round(time.perf_counter() - started, 3),
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "total_tokens": usage.get("total_tokens"),
            "finish_reason": choice.get("finish_reason") if isinstance(choice, dict) else None,
            "function_call": (message.get("function_call") or {}).get("name") if isinstance(message, dict) else None,
        })
        return response
    return request


def evaluate_case(client, row, run_id):
    events = []
    started = time.perf_counter()
    original_request = gigachat_client.request_json
    output = {
        "run_id": run_id,
        "id": row["id"],
        "category": row["category"],
        "question": row["question"],
        "history": row.get("history", []),
        "expected_behavior": row.get("expected_behavior", ""),
        "required_concepts": row.get("required_concepts", []),
        "forbidden_concepts": row.get("forbidden_concepts", []),
        "format_hint": row.get("format_hint", "free"),
    }
    try:
        with patch.object(gigachat_client, "request_json", side_effect=traced_request(original_request, run_id, row["id"], events)):
            response = client.post("/api/mvp/assistant", json={
                "question": row["question"],
                "history": row.get("history", []),
                "external_ai_consent": True,
            })
        output["http_status"] = response.status_code
        payload = response.json()
        output.update({
            "answer": payload.get("answer"),
            "mode": payload.get("mode"),
            "source_status": payload.get("source_status"),
            "tool_statuses": payload.get("tool_statuses", []),
            "citations": payload.get("citations", []),
            "calculation": payload.get("calculation"),
            "error": payload.get("error") if response.status_code >= 400 else None,
        })
        if output.get("answer") is not None:
            score_case = {**row, "citations": output["citations"]}
            output.update(evaluate_v11(score_case, output["answer"], output.get("mode", "ERROR")))
    except Exception as error:
        output.update({"mode": "ERROR", "answer": None, "error": f"{type(error).__name__}: {error}"})
    output["api_usage"] = events
    output["api_calls"] = len(events)
    output["input_tokens"] = sum(event.get("prompt_tokens") or 0 for event in events)
    output["output_tokens"] = sum(event.get("completion_tokens") or 0 for event in events)
    output["total_tokens"] = sum(event.get("total_tokens") or 0 for event in events)
    output["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=("pilot", "main", "control", "naturalness"), default="pilot")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--ids", nargs="+", help="Run only these existing case IDs from the selected dataset.")
    parser.add_argument("--resume-run")
    args = parser.parse_args()
    if args.ids:
        dataset_name = "main" if args.split == "pilot" else args.split
        dataset = read_jsonl(DATASETS[dataset_name])
        by_id = {row["id"]: row for row in dataset}
        unknown_ids = sorted(set(args.ids) - set(by_id))
        if unknown_ids:
            parser.error(f"Не найдены ID в наборе {dataset_name}: {', '.join(unknown_ids)}")
        rows = [by_id[case_id] for case_id in args.ids]
        split_name = "targeted"
    elif args.split == "pilot":
        dataset = DATASETS["main"]
        rows = balanced(read_jsonl(dataset), args.limit or 20)
        split_name = "pilot"
    else:
        dataset = DATASETS[args.split]
        rows = read_jsonl(dataset)
        if args.limit is not None:
            rows = rows[:args.limit]
        split_name = args.split
    completed_rows = []
    if args.resume_run:
        if args.split != "main" or not args.resume_run.startswith("v13-main-"):
            parser.error("--resume-run принимает только незавершённый прогон main.")
        run_id = args.resume_run
        output_path = OUTPUT / f"{run_id}.jsonl"
        if not output_path.is_file():
            parser.error(f"Не найден файл сохранённых ответов: {output_path.name}")
        completed_rows = read_jsonl(output_path)
        completed_ids = {row.get("id") for row in completed_rows}
        dataset_ids = {row["id"] for row in read_jsonl(DATASETS["main"])}
        if len(completed_ids) != len(completed_rows) or not completed_ids.issubset(dataset_ids):
            parser.error("Сохранённый прогон содержит повторяющиеся или неизвестные ID тестов.")
        rows = [row for row in rows if row["id"] not in completed_ids]
        split_name = "main"
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        run_id = f"v13-{split_name}-{stamp}"
        output_path = OUTPUT / f"{run_id}.jsonl"
    scheduled_cases = len(read_jsonl(DATASETS[split_name])) if args.resume_run else len(rows)
    if not configured():
        preflight = {
            "run_id": run_id,
            "split": split_name,
            "status": "BLOCKED_MISSING_GIGACHAT_CREDENTIALS",
            "scheduled_cases": scheduled_cases,
            "completed_cases": len(completed_rows),
            "api_requests": 0,
            "api_tokens_used": 0,
            "reason": "GIGACHAT_CREDENTIALS is empty in the local environment and .env.local.",
            "output_file": output_path.name,
            "token_budget": token_budget.current_usage(),
        }
        path = OUTPUT / f"{run_id}-preflight.json"
        path.write_text(json.dumps(preflight, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(preflight, ensure_ascii=False))
        return 2
    latencies = [row.get("elapsed_seconds", 0) for row in completed_rows]
    counts = {"GIGACHAT": 0, "LOCAL": 0, "FALLBACK": 0, "ERROR": 0}
    with TestClient(server.app) as client:
        for index, row in enumerate(rows, len(completed_rows) + 1):
            result = evaluate_case(client, row, run_id)
            append_jsonl(output_path, result)
            counts[result.get("mode") if result.get("mode") in counts else "ERROR"] += 1
            latencies.append(result["elapsed_seconds"])
            print(json.dumps({
                "done": index,
                "total": scheduled_cases,
                "id": result["id"],
                "mode": result.get("mode"),
                "api_calls": result["api_calls"],
                "tokens": result["total_tokens"],
                "strict_pass": result.get("ok_v11"),
                "error": result.get("error"),
            }, ensure_ascii=False), flush=True)
    all_rows = read_jsonl(output_path)
    summary = {
        "run_id": run_id,
        "split": split_name,
        "status": "COMPLETED",
        "dataset_count": scheduled_cases,
        "completed_cases": len(all_rows),
        "mode_counts": {mode: sum(row.get("mode") == mode for row in all_rows) for mode in counts},
        "api_requests": sum(row.get("api_calls", 0) for row in all_rows),
        "api_tokens_used": sum(row.get("total_tokens", 0) for row in all_rows),
        "mean_response_seconds": round(statistics.mean(row.get("elapsed_seconds", 0) for row in all_rows), 3) if all_rows else None,
        "resumed_from_interrupted_run": bool(args.resume_run),
        "resumed_case_count": len(completed_rows),
        "result_file": output_path.name,
        "token_budget": token_budget.current_usage(),
    }
    (OUTPUT / f"{run_id}-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
