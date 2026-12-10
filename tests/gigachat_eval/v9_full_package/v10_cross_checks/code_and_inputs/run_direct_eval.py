import argparse
import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import backend.gigachat_client as gigachat
from backend.gigachat_config import CHAT_GENERATION
from backend.gigachat_client import GigaChatError
from backend.mvp_knowledge import contextual_plan, contextualize_question, retrieve_clauses
from tests.gigachat_eval.v10.scoring_v8 import evaluate_v8
from tests.gigachat_eval.v10 import token_budget

EVAL_ROOT = Path(__file__).resolve().parent
RESULTS = EVAL_ROOT / "results"
CONFIGS = {
    "selected": {"top_p": 0.85, "max_tokens": 1536, "repetition_penalty": 1.05},
    "static_160": {"top_p": 0.85, "max_tokens": 160, "repetition_penalty": 1.05},
    "static_320": {"top_p": 0.85, "max_tokens": 320, "repetition_penalty": 1.05},
    "static_512": {"top_p": 0.85, "max_tokens": 512, "repetition_penalty": 1.05},
    "temperature_01": {"temperature": 0.1, "max_tokens": 1536, "repetition_penalty": 1.05},
    "temperature_02": {"temperature": 0.2, "max_tokens": 1536, "repetition_penalty": 1.05},
    "temperature_03": {"temperature": 0.3, "max_tokens": 1536, "repetition_penalty": 1.05},
    "temperature_05": {"temperature": 0.5, "max_tokens": 1536, "repetition_penalty": 1.05},
    "temperature_07": {"temperature": 0.7, "max_tokens": 1536, "repetition_penalty": 1.05},
    "top_p_05": {"top_p": 0.5, "max_tokens": 1536, "repetition_penalty": 1.05},
    "top_p_07": {"top_p": 0.7, "max_tokens": 1536, "repetition_penalty": 1.05},
    "top_p_095": {"top_p": 0.95, "max_tokens": 1536, "repetition_penalty": 1.05},
    "repeat_100": {"top_p": 0.85, "max_tokens": 1536, "repetition_penalty": 1.0},
    "repeat_110": {"top_p": 0.85, "max_tokens": 1536, "repetition_penalty": 1.1},
    "repeat_115": {"top_p": 0.85, "max_tokens": 1536, "repetition_penalty": 1.15},
    "tokens_360": {"top_p": 0.85, "max_tokens": 360, "repetition_penalty": 1.05},
    "tokens_768": {"top_p": 0.85, "max_tokens": 768, "repetition_penalty": 1.05},
    "tokens_1024": {"top_p": 0.85, "max_tokens": 1024, "repetition_penalty": 1.05},
    "tokens_1536": {"top_p": 0.85, "max_tokens": 1536, "repetition_penalty": 1.05},
}


def load_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def balanced_sample(cases, count):
    categories = sorted({case["category"] for case in cases})
    grouped = {category: [case for case in cases if case["category"] == category] for category in categories}
    selected = []
    while len(selected) < min(count, len(cases)):
        for category in categories:
            if grouped[category] and len(selected) < count:
                selected.append(grouped[category].pop(0))
    return selected


def invoke(case, config, run_id, config_name):
    events = []
    original_request = gigachat.request_json

    def traced(url, data, headers):
        started = time.perf_counter()
        request_payload = json.loads(data.decode("utf-8")) if url == gigachat.CHAT_URL and isinstance(data, bytes) else json.loads(data) if url == gigachat.CHAT_URL else {}
        call_id = token_budget.reserve(run_id, case["id"], config_name, data) if url == gigachat.CHAT_URL else None
        try:
            response = original_request(url, data, headers)
        except Exception as error:
            if call_id:
                token_budget.settle_unknown(call_id, error)
            raise
        if url == gigachat.CHAT_URL:
            usage = response.get("usage", {})
            if not isinstance(usage, dict):
                usage = {}
            choices = response.get("choices", [])
            response_text = choices[0].get("message", {}).get("content", "") if choices else ""
            token_budget.settle(call_id, usage, response_text)
            events.append({
                "latency_seconds": round(time.perf_counter() - started, 3),
                "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
                "total_tokens": usage.get("total_tokens"),
                "finish_reason": choices[0].get("finish_reason") if choices else None,
                "max_tokens_requested": request_payload.get("max_tokens"),
                "response_text": response_text[:4000],
            })
        return response

    old_config = dict(gigachat.CHAT_GENERATION)
    gigachat.CHAT_GENERATION.clear()
    gigachat.CHAT_GENERATION.update(config)
    retrieval_question = contextualize_question(case["question"], case.get("history", []))
    plan = contextual_plan(case["question"], case.get("history", []))
    facts = retrieve_clauses(retrieval_question, plan)
    started = time.perf_counter()
    try:
        with patch.object(gigachat, "request_json", side_effect=traced):
            answer = gigachat.explain(case["question"], facts, history=case.get("history", []))
        row = {
            **case,
            "answer": answer,
            "mode": "GIGACHAT",
            "citations": facts,
            "elapsed_seconds": round(time.perf_counter() - started, 3),
            "api_calls": len(events),
            "api_usage": events,
            "input_tokens": sum(item["prompt_tokens"] or 0 for item in events),
            "output_tokens": sum(item["completion_tokens"] or 0 for item in events),
            "total_tokens": sum(item["total_tokens"] or 0 for item in events),
            "error": None,
        }
        row.update(evaluate_v8(row, answer, row["mode"]))
        return row
    except Exception as error:
        if isinstance(error, GigaChatError) and error.fallback_answer:
            row = {
                **case,
                "answer": error.fallback_answer,
                "mode": "FALLBACK",
                "citations": facts,
                "elapsed_seconds": round(time.perf_counter() - started, 3),
                "api_calls": len(events),
                "api_usage": events,
                "input_tokens": sum(item["prompt_tokens"] or 0 for item in events),
                "output_tokens": sum(item["completion_tokens"] or 0 for item in events),
                "total_tokens": sum(item["total_tokens"] or 0 for item in events),
                "error": None,
                "generation_error": str(error),
            }
            row.update(evaluate_v8(row, row["answer"], row["mode"]))
            return row
        row = {
            **case,
            "answer": None,
            "mode": "ERROR",
            "citations": facts,
            "elapsed_seconds": round(time.perf_counter() - started, 3),
            "api_calls": len(events),
            "api_usage": events,
            "input_tokens": sum(item["prompt_tokens"] or 0 for item in events),
            "output_tokens": sum(item["completion_tokens"] or 0 for item in events),
            "total_tokens": sum(item["total_tokens"] or 0 for item in events),
            "error": f"{type(error).__name__}: {error}",
            "scores_v4": {},
            "mean_score_v4": None,
            "issues_v4": ["api_or_validation_error"],
            "ok_v4": False,
            "scores_v8": {},
            "mean_score_v8": None,
            "issues_v8": ["api_or_validation_error"],
            "ok_v8": False,
        }
        return row
    finally:
        gigachat.CHAT_GENERATION.clear()
        gigachat.CHAT_GENERATION.update(old_config)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=EVAL_ROOT / "cases.jsonl")
    parser.add_argument("--config", choices=tuple(CONFIGS), default="selected")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--output-label", default="iteration")
    parser.add_argument("--results-dir", type=Path, default=RESULTS)
    parser.add_argument("--ids", nargs="*")
    args = parser.parse_args()
    cases = load_rows(args.dataset)
    if args.ids:
        wanted = set(args.ids)
        cases = [case for case in cases if case["id"] in wanted]
    else:
        cases = balanced_sample(cases, args.offset + args.limit)[args.offset : args.offset + args.limit] if args.limit < len(cases) else cases[args.offset : args.offset + args.limit]
    args.results_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = args.results_dir / f"{args.output_label}-{args.config}-{stamp}.jsonl"
    run_id = f"{args.output_label}-{args.config}-{stamp}"
    print(json.dumps({"count": len(cases), "config": args.config, "output": str(path), "token_budget": token_budget.current_usage()}, ensure_ascii=False), flush=True)
    latencies = []
    errors = 0
    with path.open("w", encoding="utf-8") as file:
        for index, case in enumerate(cases, 1):
            row = invoke(case, CONFIGS[args.config], run_id, args.config)
            file.write(json.dumps(row, ensure_ascii=False) + "\n")
            file.flush()
            errors += bool(row.get("error"))
            latencies.append(row.get("elapsed_seconds") or 0)
            print(json.dumps({"done": index, "id": row["id"], "category": row["category"], "calls": row["api_calls"], "tokens": row["total_tokens"], "score": row.get("mean_score_v8"), "ok": row.get("ok_v8"), "error": row.get("error")}, ensure_ascii=False), flush=True)
    print(json.dumps({"result": str(path), "completed": len(cases), "errors": errors, "mean_elapsed": round(statistics.mean(latencies), 3) if latencies else None, "token_budget": token_budget.current_usage()}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
