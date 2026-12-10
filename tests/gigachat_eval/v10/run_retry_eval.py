import argparse
import csv
import hashlib
import json
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import backend.gigachat_client as gigachat
from tests.gigachat_eval.run_direct_eval import CONFIGS, balanced_sample, invoke, load_rows
from tests.gigachat_eval.v10 import token_budget


ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"


def summarize(rows):
    scores = [row["mean_score_v5"] for row in rows if row.get("mean_score_v5") is not None]
    categories = {}
    for row in rows:
        value = categories.setdefault(row["category"], {"count": 0, "strict_pass": 0})
        value["count"] += 1
        value["strict_pass"] += bool(row.get("ok_v5"))
    return {
        "count": len(rows),
        "strict_pass": sum(bool(row.get("ok_v5")) for row in rows),
        "strict_pass_percent": round(100 * sum(bool(row.get("ok_v5")) for row in rows) / max(1, len(rows)), 2),
        "mean_score": round(statistics.mean(scores), 3) if scores else None,
        "api_errors": sum(row.get("mode") == "ERROR" for row in rows),
        "fallbacks": sum(row.get("mode") == "FALLBACK" for row in rows),
        "api_calls": sum(row.get("api_calls", 0) for row in rows),
        "tokens": sum(row.get("total_tokens", 0) for row in rows),
        "mean_latency_seconds": round(statistics.mean([row.get("elapsed_seconds", 0) for row in rows]), 3) if rows else None,
        "finish_reason_length": sum(call.get("finish_reason") == "length" for row in rows for call in row.get("api_usage", [])),
        "by_category": categories,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=ROOT / "development-cohort-v3.jsonl")
    parser.add_argument("--count", type=int, default=80)
    parser.add_argument("--ids", nargs="*")
    parser.add_argument("--output-label", default="v10-retry-draft-paired")
    args = parser.parse_args()
    cases = load_rows(args.dataset)
    if args.ids:
        wanted = set(args.ids)
        cases = [case for case in cases if case["id"] in wanted]
        missing = wanted - {case["id"] for case in cases}
        if missing:
            raise ValueError(f"Unknown case IDs: {sorted(missing)}")
    else:
        cases = balanced_sample(cases, args.count)
    variants = {"without_draft": False, "with_draft": True}
    preflight_upper = len(cases) * len(variants) * 3 * (7500 + 1536)
    budget_before = token_budget.current_usage()
    if budget_before["total_upper_bound_tokens"] + preflight_upper > budget_before["development_limit_tokens"]:
        raise RuntimeError("Budget guard stopped this experiment before the final reserve could be affected.")
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    outputs = {name: RESULTS / f"{args.output_label}-{name}-{stamp}.jsonl" for name in variants}
    manifest_path = RESULTS / f"{args.output_label}-manifest-{stamp}.json"
    manifest = {
        "run_id": f"{args.output_label}-{stamp}",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "dataset": str(args.dataset),
        "dataset_sha256": hashlib.sha256(args.dataset.read_bytes()).hexdigest(),
        "case_ids": [case["id"] for case in cases],
        "variant_hashes": variants,
        "generation_config": CONFIGS["selected"],
        "single_factor": "include rejected model draft in validation retry prompt",
        "preflight_upper_bound_tokens": preflight_upper,
        "token_budget_before": budget_before,
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    handles = {name: path.open("w", encoding="utf-8") for name, path in outputs.items()}
    results = {name: [] for name in variants}
    try:
        for index, case in enumerate(cases, 1):
            order = ("without_draft", "with_draft") if index % 2 else ("with_draft", "without_draft")
            for name in order:
                with patch.object(gigachat, "RETRY_INCLUDE_DRAFT", variants[name]):
                    row = invoke(case, CONFIGS["selected"], f"{args.output_label}-{name}-{stamp}", name)
                row["retry_variant"] = name
                results[name].append(row)
                handles[name].write(json.dumps(row, ensure_ascii=False) + "\n")
                handles[name].flush()
                print(json.dumps({"pair": index, "variant": name, "id": row["id"], "ok": row.get("ok_v5"), "mode": row["mode"], "calls": row["api_calls"], "tokens": row["total_tokens"]}, ensure_ascii=False), flush=True)
    finally:
        for handle in handles.values():
            handle.close()
    by_id = {name: {row["id"]: row for row in rows} for name, rows in results.items()}
    pairs = []
    wins = {"without_draft": 0, "with_draft": 0, "ties": 0}
    for case_id in sorted(by_id["without_draft"]):
        old = by_id["without_draft"][case_id]
        new = by_id["with_draft"][case_id]
        if bool(old.get("ok_v5")) == bool(new.get("ok_v5")):
            wins["ties"] += 1
        else:
            wins["with_draft" if new.get("ok_v5") else "without_draft"] += 1
        pairs.append({
            "id": case_id,
            "category": old["category"],
            "question": old["question"],
            "without_mode": old["mode"],
            "without_answer": old.get("answer"),
            "without_pass": bool(old.get("ok_v5")),
            "without_tokens": old.get("total_tokens"),
            "without_error": old.get("generation_error") or old.get("error"),
            "with_mode": new["mode"],
            "with_answer": new.get("answer"),
            "with_pass": bool(new.get("ok_v5")),
            "with_tokens": new.get("total_tokens"),
            "with_error": new.get("generation_error") or new.get("error"),
        })
    comparison = {
        "count": len(pairs),
        "without_draft": summarize(results["without_draft"]),
        "with_draft": summarize(results["with_draft"]),
        "strict_pass_pair_outcomes": wins,
        "budget_before": budget_before,
        "budget_after": token_budget.current_usage(),
    }
    comparison_path = RESULTS / f"{args.output_label}-comparison-{stamp}.json"
    csv_path = RESULTS / f"{args.output_label}-comparison-{stamp}.csv"
    comparison_path.write_text(json.dumps(comparison, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(pairs[0]) if pairs else [])
        writer.writeheader()
        writer.writerows(pairs)
    manifest["completed_utc"] = datetime.now(timezone.utc).isoformat()
    manifest["comparison"] = str(comparison_path)
    manifest["token_budget_after"] = token_budget.current_usage()
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"comparison": str(comparison_path), "csv": str(csv_path), "summary": comparison}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
