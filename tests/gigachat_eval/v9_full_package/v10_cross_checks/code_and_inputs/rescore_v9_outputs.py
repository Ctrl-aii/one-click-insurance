import argparse
import json
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tests.gigachat_eval.v10.scoring_v9 import evaluate_v9

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"

def wilson(successes, count, z=1.96):
    if not count:
        return None
    p = successes / count
    denominator = 1 + z*z/count
    center = (p + z*z/(2*count)) / denominator
    margin = z * ((p*(1-p)/count + z*z/(4*count*count)) ** 0.5) / denominator
    return [round(100*(center-margin), 2), round(100*(center+margin), 2)]

def rescore(source, output_label=None):
    rows = [json.loads(line) for line in source.read_text(encoding="utf-8").splitlines() if line.strip()]
    for row in rows:
        row.update(evaluate_v9(row, row.get("answer"), row.get("mode", "GIGACHAT")))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    label = output_label or source.stem
    output = RESULTS / f"{label}-rescored-v9-{stamp}.jsonl"
    output.write_text("".join(json.dumps(row, ensure_ascii=False)+"\n" for row in rows), encoding="utf-8")
    pass_count = sum(bool(row.get("ok_v9")) for row in rows)
    categories = defaultdict(list)
    for row in rows:
        categories[row.get("category", "unknown")].append(row)
    scores = [row["mean_score_v9"] for row in rows if row.get("mean_score_v9") is not None]
    summary = {
        "source": str(source), "rescored_output": str(output), "scorer": "v9",
        "count": len(rows), "strict_pass": pass_count,
        "strict_pass_percent": round(100*pass_count/max(1,len(rows)),2),
        "strict_pass_wilson_95_percent": wilson(pass_count,len(rows)),
        "mean_score": round(statistics.mean(scores),3) if scores else None,
        "api_errors": sum(row.get("mode")=="ERROR" for row in rows),
        "fallbacks": sum(row.get("mode")=="FALLBACK" for row in rows),
        "api_calls": sum(row.get("api_calls",0) for row in rows),
        "tokens": sum(row.get("total_tokens",0) for row in rows),
        "issue_counts": dict(Counter(issue for row in rows for issue in row.get("issues_v9",[]))),
        "by_category": {key:{"count":len(items),"strict_pass":sum(bool(row.get("ok_v9")) for row in items),"pass_percent":round(100*sum(bool(row.get("ok_v9")) for row in items)/len(items),2),"mean_score":round(statistics.mean([x["mean_score_v9"] for x in items if x.get("mean_score_v9") is not None]),3) if any(x.get("mean_score_v9") is not None for x in items) else None} for key,items in sorted(categories.items())}
    }
    summary_path = output.with_suffix(".summary.json")
    summary_path.write_text(json.dumps(summary,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(summary,ensure_ascii=False))
    return summary

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("inputs",nargs="+",type=Path)
    parser.add_argument("--labels",nargs="*")
    args=parser.parse_args()
    RESULTS.mkdir(parents=True,exist_ok=True)
    labels=args.labels or [None]*len(args.inputs)
    if len(labels)!=len(args.inputs):
        raise SystemExit("The number of labels must match the number of inputs")
    for source,label in zip(args.inputs,labels):
        rescore(source,label)

if __name__=="__main__":
    main()
