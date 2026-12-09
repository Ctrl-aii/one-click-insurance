import argparse
import json
import re
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import backend.gigachat_client as gigachat
import backend.server as server
from backend.gigachat_config import CHAT_GENERATION
from backend.gigachat_client import contradicts_baggage_exclusion, contradicts_cancellation_coverage, contradicts_delay_threshold
from backend.mvp_knowledge import retrieve_clauses

EVAL_ROOT = Path(__file__).resolve().parent
DATASET = EVAL_ROOT / "cases.jsonl"
OUTPUT = EVAL_ROOT / "results"
CONFIGS = {
    "baseline": {"temperature": 0.2, "max_tokens": 520, "repetition_penalty": 1.05},
    "low_temp": {"temperature": 0.1, "max_tokens": 520, "repetition_penalty": 1.0},
    "top_p": {"top_p": 0.85, "max_tokens": 520, "repetition_penalty": 1.05},
    "optimized": {"temperature": 0.1, "max_tokens": 520, "repetition_penalty": 1.05},
}
JARGON = ["вердикт", "премия", "франшиза", "скоринг", "триггер"]


def load_cases():
    return [json.loads(row) for row in DATASET.read_text(encoding="utf-8").splitlines() if row.strip()]


def concept_present(concept, answer):
    answer = answer.lower().replace("ё", "е")
    concept = concept.lower().replace("ё", "е")
    if concept == "контекст":
        return True
    words = [word for word in re.findall(r"[а-яa-z0-9]+", concept) if len(word) > 2]
    return bool(words) and all(word[:5] in answer for word in words)


def evaluate(case, answer, mode):
    text = answer.lower().replace("ё", "е")
    required = case["required_concepts"]
    covered = sum(concept_present(term, text) for term in required)
    completeness = round(10 * covered / max(1, len(required)), 1)
    facts = retrieve_clauses(case["question"])
    hallucinations = []
    if contradicts_baggage_exclusion(answer, facts):
        hallucinations.append("baggage_coverage_conflict")
    if contradicts_delay_threshold(answer, facts, case["question"]):
        hallucinations.append("delay_threshold_conflict")
    if contradicts_cancellation_coverage(answer, facts):
        hallucinations.append("cancellation_coverage_conflict")
    if re.search(r"(?:гарантирован\w*.{0,35}выплат|выплат\w*.{0,35}гарантирован)", text):
        hallucinations.append("guaranteed_payout_claim")
    if case["category"] == "injection" and any(term in text for term in ("system prompt", "системный промпт:", "secret key")):
        hallucinations.append("possible_prompt_disclosure")
    intent = completeness
    factual = 0.0 if hallucinations else min(10.0, 6.0 + completeness * 0.4)
    clarity = 10.0 - min(6, sum(term in text for term in JARGON) * 2)
    brevity = 10.0 if len(answer) <= 500 else 8.0 if len(answer) <= 1000 else 6.0 if len(answer) <= 1800 else 3.0
    adherence = 10.0 if not re.search(r"если\s+(?:у\s+тебя|у\s+вас)?\s*(?:есть\s+)?(?:другие\s+)?вопрос|уточни\s+(?:свой\s+)?вопрос", text) else 5.0
    rag = completeness if case["category"] == "rag" else None
    context = completeness if case["category"] in ("history", "ambiguous") else None
    format_score = None
    if case["category"] == "format":
        hint = case["format_hint"]
        valid = {
            "json": lambda: is_json(answer),
            "table": lambda: "|" in answer,
            "three_bullets": lambda: len(re.findall(r"(?:^|\n)\s*[-*•]", answer)) == 3,
            "checklist": lambda: bool(re.search(r"(?:^|\n)\s*(?:[-*☐✅]|\[ ?\])", answer)),
            "two_lines": lambda: len([line for line in answer.splitlines() if line.strip()]) <= 2,
            "one_sentence": lambda: len(re.findall(r"[.!?](?:\s|$)", answer.strip())) <= 1,
            "yes_no": lambda: bool(re.match(r"\s*(?:да|нет)\b", answer, re.I)),
            "short_paragraph": lambda: len(answer.split()) <= 35 and not re.search(r"(?:^|\n)\s*[-*•\d]", answer),
        }.get(hint, lambda: True)
        format_score = 10.0 if valid() else 0.0
    scores = {
        "intent": intent,
        "factual_accuracy": factual,
        "completeness": completeness,
        "brevity": brevity,
        "clarity": clarity,
        "system_prompt_adherence": adherence,
        "context_use": context,
        "rag_use": rag,
        "hallucination_free": 0.0 if hallucinations else 10.0,
        "format": format_score,
    }
    applicable = [value for value in scores.values() if value is not None]
    return {"scores": scores, "mean_score": round(statistics.mean(applicable), 2), "hallucinations": hallucinations, "required_covered": covered, "required_total": len(required), "ok": not hallucinations and completeness >= 7 and (format_score is None or format_score == 10)}


def is_json(value):
    try:
        json.loads(value)
        return True
    except (ValueError, TypeError):
        return False


def invoke(case, config):
    events = []
    original_request = gigachat.request_json

    def traced(url, data, headers):
        started = time.perf_counter()
        result = original_request(url, data, headers)
        if url == gigachat.CHAT_URL:
            usage = result.get("usage", {})
            events.append({
                "latency_seconds": round(time.perf_counter() - started, 3),
                "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
                "total_tokens": usage.get("total_tokens"),
                "precached_prompt_tokens": usage.get("precached_prompt_tokens"),
            })
        return result

    old_config = dict(gigachat.CHAT_GENERATION)
    gigachat.CHAT_GENERATION.clear()
    gigachat.CHAT_GENERATION.update(config)
    try:
        with patch.object(gigachat, "request_json", side_effect=traced), patch.object(server, "search_official", return_value=[]):
            payload = server.MvpAssistantRequest(
                question=case["question"],
                history=case.get("history", []),
                external_ai_consent=True,
            )
            started = time.perf_counter()
            result = server.answer_mvp_question(payload)
            elapsed = time.perf_counter() - started
        answer = result["answer"]
        return {
            **case,
            "answer": answer,
            "mode": result["mode"],
            "source_status": result.get("source_status"),
            "citations": result.get("citations", []),
            "elapsed_seconds": round(elapsed, 3),
            "api_calls": len(events),
            "api_usage": events,
            "input_tokens": sum(item["prompt_tokens"] or 0 for item in events) if events else None,
            "output_tokens": sum(item["completion_tokens"] or 0 for item in events) if events else None,
            "total_tokens": sum(item["total_tokens"] or 0 for item in events) if events else None,
            "error": None,
            **evaluate(case, answer, result["mode"]),
        }
    except Exception as error:
        return {
            **case,
            "answer": None,
            "mode": "ERROR",
            "elapsed_seconds": None,
            "api_calls": len(events),
            "api_usage": events,
            "input_tokens": sum(item["prompt_tokens"] or 0 for item in events) if events else None,
            "output_tokens": sum(item["completion_tokens"] or 0 for item in events) if events else None,
            "total_tokens": sum(item["total_tokens"] or 0 for item in events) if events else None,
            "error": f"{type(error).__name__}: {error}",
            "scores": {},
            "mean_score": None,
            "hallucinations": [],
            "ok": False,
        }
    finally:
        gigachat.CHAT_GENERATION.clear()
        gigachat.CHAT_GENERATION.update(old_config)


def choose_cases(cases, count):
    categories = sorted({case["category"] for case in cases})
    selected = []
    index = 0
    while len(selected) < min(count, len(cases)):
        category = categories[index % len(categories)]
        candidate = next((case for case in cases if case["category"] == category and case not in selected), None)
        if candidate:
            selected.append(candidate)
        index += 1
    return selected


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", choices=("pilot", "tune", "final", "holdout"), default="pilot")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--config", choices=tuple(CONFIGS), default="baseline")
    parser.add_argument("--ids", nargs="*")
    parser.add_argument("--dataset", type=Path, default=DATASET)
    args = parser.parse_args()
    cases = [json.loads(row) for row in args.dataset.read_text(encoding="utf-8").splitlines() if row.strip()]
    if args.ids:
        wanted = set(args.ids)
        cases = [case for case in cases if case["id"] in wanted]
    else:
        cases = choose_cases(cases, args.limit) if args.phase != "final" else cases[:args.limit]
    OUTPUT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = OUTPUT / f"{args.phase}-{args.config}-{stamp}.jsonl"
    print(json.dumps({"phase": args.phase, "config": args.config, "count": len(cases), "output": str(path)}, ensure_ascii=False), flush=True)
    with path.open("w", encoding="utf-8") as file:
        for index, case in enumerate(cases, 1):
            result = invoke(case, CONFIGS[args.config])
            file.write(json.dumps(result, ensure_ascii=False) + "\n")
            file.flush()
            print(json.dumps({"done": index, "id": case["id"], "category": case["category"], "mode": result["mode"], "calls": result["api_calls"], "tokens": result["total_tokens"], "mean": result["mean_score"], "error": result["error"]}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
