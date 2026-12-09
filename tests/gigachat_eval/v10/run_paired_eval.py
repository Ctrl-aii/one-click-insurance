import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from tests.gigachat_eval.run_direct_eval import CONFIGS, EVAL_ROOT, balanced_sample, invoke, load_rows, token_budget


ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=EVAL_ROOT / "cases.jsonl")
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--config-a", choices=tuple(CONFIGS), default="selected")
    parser.add_argument("--config-b", choices=tuple(CONFIGS), default="top_p_07")
    parser.add_argument("--output-label", default="v10-paired-pilot")
    parser.add_argument("--ids", nargs="*")
    args = parser.parse_args()
    cases = load_rows(args.dataset)
    if args.ids:
        wanted = set(args.ids)
        cases = [case for case in cases if case["id"] in wanted]
    else:
        cases = balanced_sample(cases, args.count)
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    outputs = {
        name: RESULTS / f"{args.output_label}-{name}-{stamp}.jsonl"
        for name in (args.config_a, args.config_b)
    }
    run_ids = {name: f"{args.output_label}-{name}-{stamp}" for name in outputs}
    metadata = {
        "run_id": f"{args.output_label}-{stamp}",
        "dataset": str(args.dataset),
        "case_ids": [case["id"] for case in cases],
        "configs": {name: CONFIGS[name] for name in outputs},
        "order": "alternating",
        "token_budget_before": token_budget.current_usage(),
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    manifest_path = RESULTS / f"{args.output_label}-manifest-{stamp}.json"
    manifest_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"count": len(cases), "configs": list(outputs), "manifest": str(manifest_path), "token_budget": metadata["token_budget_before"]}, ensure_ascii=False), flush=True)
    files = {name: path.open("w", encoding="utf-8") for name, path in outputs.items()}
    try:
        for index, case in enumerate(cases, 1):
            order = (args.config_a, args.config_b) if index % 2 else (args.config_b, args.config_a)
            for config_name in order:
                row = invoke(case, CONFIGS[config_name], run_ids[config_name], config_name)
                row["experiment_config"] = config_name
                files[config_name].write(json.dumps(row, ensure_ascii=False) + "\n")
                files[config_name].flush()
                print(json.dumps({"pair": index, "config": config_name, "id": row["id"], "calls": row["api_calls"], "tokens": row["total_tokens"], "score": row.get("mean_score_v5"), "ok": row.get("ok_v5"), "mode": row["mode"], "error": row.get("error")}, ensure_ascii=False), flush=True)
    finally:
        for file in files.values():
            file.close()
    metadata["token_budget_after"] = token_budget.current_usage()
    metadata["completed_at_utc"] = datetime.now(timezone.utc).isoformat()
    manifest_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"outputs": {name: str(path) for name, path in outputs.items()}, "token_budget": metadata["token_budget_after"]}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
