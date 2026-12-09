import json
import uuid
from pathlib import Path


ROOT = Path(__file__).resolve().parent
LEDGER = ROOT / "results" / "token-usage.jsonl"
STATUS = ROOT / "results" / "token-budget.json"
TOTAL_LIMIT = 100_000_000
DEVELOPMENT_LIMIT = 90_000_000
FINAL_RESERVE = TOTAL_LIMIT - DEVELOPMENT_LIMIT
PRIOR_ARTIFACT_UPPER_BOUND = 5_268_881
PRIOR_UNCERTAINTY_BUFFER = 731_119
STARTING_UPPER_BOUND = PRIOR_ARTIFACT_UPPER_BOUND + PRIOR_UNCERTAINTY_BUFFER


def _read_events():
    latest = {}
    if LEDGER.exists():
        for line in LEDGER.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            latest[event["call_id"]] = event
    return latest


def current_usage():
    latest = _read_events()
    new_tokens = sum(int(event["counted_tokens"]) for event in latest.values())
    return {
        "historical_upper_bound_tokens": STARTING_UPPER_BOUND,
        "newly_tracked_tokens": new_tokens,
        "total_upper_bound_tokens": STARTING_UPPER_BOUND + new_tokens,
        "development_limit_tokens": DEVELOPMENT_LIMIT,
        "final_reserve_tokens": FINAL_RESERVE,
        "remaining_before_development_stop": max(0, DEVELOPMENT_LIMIT - STARTING_UPPER_BOUND - new_tokens),
    }


def _append(event):
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER.open("a", encoding="utf-8") as file:
        file.write(json.dumps(event, ensure_ascii=False) + "\n")
        file.flush()
    STATUS.write_text(json.dumps(current_usage(), ensure_ascii=False, indent=2), encoding="utf-8")


def reserve(run_id, case_id, config_name, payload):
    if isinstance(payload, bytes):
        payload = json.loads(payload.decode("utf-8"))
    elif isinstance(payload, str):
        payload = json.loads(payload)
    if not isinstance(payload, dict):
        raise TypeError("GigaChat request payload must be a JSON object.")
    max_output = int(payload.get("max_tokens", 1536))
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    input_upper = max(1, len(serialized))
    upper = input_upper + max_output
    state = current_usage()
    if state["total_upper_bound_tokens"] + upper > DEVELOPMENT_LIMIT:
        raise RuntimeError("Budget guard stopped this GigaChat request to preserve the final-evaluation reserve.")
    call_id = uuid.uuid4().hex
    _append({
        "call_id": call_id,
        "run_id": run_id,
        "case_id": case_id,
        "config": config_name,
        "state": "reserved",
        "input_upper_bound_tokens": input_upper,
        "output_upper_bound_tokens": max_output,
        "counted_tokens": upper,
    })
    return call_id


def settle(call_id, usage, response_text):
    current = _read_events().get(call_id, {})
    usage = usage if isinstance(usage, dict) else {}
    prompt = usage.get("prompt_tokens")
    completion = usage.get("completion_tokens")
    total = usage.get("total_tokens")
    if isinstance(prompt, int) and isinstance(completion, int):
        counted = prompt + completion
        method = "api_usage_prompt_plus_completion"
    elif isinstance(total, int):
        counted = total
        method = "api_usage_total"
    else:
        counted = int(current.get("input_upper_bound_tokens", 0)) + max(
            int(current.get("output_upper_bound_tokens", 0)), len(str(response_text or ""))
        )
        method = "conservative_estimate_missing_usage"
    _append({
        **current,
        "call_id": call_id,
        "state": "settled",
        "usage_method": method,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "api_total_tokens": total,
        "counted_tokens": counted,
    })


def settle_unknown(call_id, error):
    current = _read_events().get(call_id, {})
    _append({
        **current,
        "call_id": call_id,
        "state": "settled_unknown_usage",
        "usage_method": "conservative_estimate_request_failed",
        "error_type": type(error).__name__,
    })
