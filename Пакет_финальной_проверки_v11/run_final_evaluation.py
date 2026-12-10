import contextlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[3]
EVAL = ROOT / "tests/gigachat_eval"
OUT = Path(__file__).resolve().parent
RESULTS = EVAL / "results"
LIMIT = 2_000_000
sys.path.insert(0, str(ROOT))

from backend import gigachat_client
from tests.gigachat_eval import run_conversation_eval, run_http_integration


class FinalBudgetExceeded(BaseException):
    def __init__(self, reserved):
        super().__init__("Final GigaChat token limit reached before the next request.")
        self.reserved = reserved


class BudgetGuard:
    def __init__(self, original):
        self.original = original
        self.events = []
        self.counted_tokens = 0
        self.unknown_upper_tokens = 0

    def __call__(self, url, data, headers):
        if url != gigachat_client.CHAT_URL:
            return self.original(url, data, headers)
        raw = data if isinstance(data, bytes) else str(data).encode("utf-8")
        payload = json.loads(raw.decode("utf-8"))
        reserved = len(raw) + int(payload.get("max_tokens", 1536))
        if self.counted_tokens + reserved > LIMIT:
            raise FinalBudgetExceeded(reserved)
        started = time.perf_counter()
        try:
            response = self.original(url, data, headers)
        except Exception as error:
            self.counted_tokens += reserved
            self.unknown_upper_tokens += reserved
            self.events.append({
                "status": "error_usage_unknown",
                "reserved_upper_tokens": reserved,
                "latency_seconds": round(time.perf_counter() - started, 3),
                "error_type": type(error).__name__,
            })
            raise
        usage = response.get("usage", {})
        prompt = usage.get("prompt_tokens") if isinstance(usage, dict) else None
        completion = usage.get("completion_tokens") if isinstance(usage, dict) else None
        total = usage.get("total_tokens") if isinstance(usage, dict) else None
        if isinstance(prompt, int) and isinstance(completion, int):
            counted = prompt + completion
            method = "api_prompt_plus_completion"
        elif isinstance(total, int):
            counted = total
            method = "api_total"
        else:
            counted = reserved
            method = "conservative_request_upper_bound"
            self.unknown_upper_tokens += reserved
        self.counted_tokens += counted
        choices = response.get("choices", [])
        self.events.append({
            "status": "ok",
            "usage_method": method,
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": total,
            "counted_tokens": counted,
            "reserved_upper_tokens": reserved,
            "latency_seconds": round(time.perf_counter() - started, 3),
            "finish_reason": choices[0].get("finish_reason") if choices else None,
        })
        return response


def load_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def completed_counts(paths):
    result = {}
    for label, path in paths.items():
        result[label] = len(load_rows(path)) if path and path.exists() else 0
    return result


def write_state(guard, state, status, stage, paths, local_http=None, http_integration=None):
    content = {
        "status": status,
        "stage": stage,
        "updated_utc": datetime.now(timezone.utc).isoformat(),
        "expected": {"main": 500, "independent_control": 300, "naturalness": 30},
        "completed": completed_counts(paths),
        "gigachat_api_calls": len(guard.events),
        "known_api_tokens": sum(event.get("counted_tokens", 0) for event in guard.events if event.get("usage_method", "").startswith("api_")),
        "unknown_usage_upper_bound_tokens": guard.unknown_upper_tokens,
        "budget_counted_tokens": guard.counted_tokens,
        "budget_limit_tokens": LIMIT,
        "remaining_budget_tokens": max(0, LIMIT - guard.counted_tokens),
        "local_http_status": local_http,
        "http_integration": http_integration,
        "budget_events": guard.events,
    }
    state.write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class ProgressWriter:
    def __init__(self, log, stage, total, on_progress):
        self.log = log
        self.stage = stage
        self.total = total
        self.on_progress = on_progress
        self.pending = ""

    def emit(self, record):
        sys.__stdout__.write(json.dumps(record, ensure_ascii=False) + "\n")
        sys.__stdout__.flush()

    def write(self, text):
        self.pending += text
        while "\n" in self.pending:
            line, self.pending = self.pending.split("\n", 1)
            if not line:
                continue
            self.log.write(json.dumps({"stage": self.stage, "raw": line}, ensure_ascii=False) + "\n")
            self.log.flush()
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "output" in record and "count" in record:
                self.on_progress(self.stage, record["output"])
                self.emit({"stage": self.stage, "count": record["count"], "output": record["output"]})
            elif "done" in record:
                if record["done"] % 25 == 0 or record["done"] == self.total:
                    self.emit({"stage": self.stage, **record})
            elif "result" in record and "completed" in record:
                self.emit({"stage_summary": self.stage, **record})

    def flush(self):
        self.log.flush()


def main():
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    state_path = OUT / f"run-state-{stamp}.json"
    log_path = OUT / f"runner-log-{stamp}.jsonl"
    guard = BudgetGuard(gigachat_client.request_json)
    gigachat_client.request_json = guard
    paths = {"main": None, "independent_control": None, "naturalness": None}
    local_http = None
    http_integration = None
    status = "running"
    stage = "local_http_status"
    try:
        try:
            with urlopen("http://127.0.0.1:8767/api/mvp/assistant/status", timeout=10) as response:
                local_http = {"status": response.status, "body": json.loads(response.read().decode("utf-8"))}
        except Exception as error:
            local_http = {"error_type": type(error).__name__, "message": str(error)}
        with log_path.open("w", encoding="utf-8") as log:
            scenarios = [
                ("main", EVAL / "cases.jsonl", 500),
                ("independent_control", OUT / "independent-control-v11-300.jsonl", 300),
                ("naturalness", EVAL / "manual_naturalness_v1.jsonl", 30),
            ]
            for label, dataset, total in scenarios:
                stage = label
                prior = {item.name for item in RESULTS.glob(f"v11-final-{label}-selected-*.jsonl")}
                sys.argv = [
                    "run_conversation_eval.py",
                    "--dataset", str(dataset),
                    "--config", "selected",
                    "--limit", str(total),
                    "--output-label", f"v11-final-{label}",
                    "--rubric", "v11",
                ]
                writer = ProgressWriter(log, label, total, lambda name, path: paths.__setitem__(name, Path(path)))
                with contextlib.redirect_stdout(writer):
                    run_conversation_eval.main()
                if paths[label] is None:
                    created = [item for item in RESULTS.glob(f"v11-final-{label}-selected-*.jsonl") if item.name not in prior]
                    if created:
                        paths[label] = max(created, key=lambda item: item.stat().st_mtime)
                write_state(guard, state_path, "running", stage, paths, local_http, http_integration)
            stage = "http_integration"
            try:
                run_http_integration.main()
                http_integration = {"status": "completed"}
            except SystemExit as error:
                http_integration = {"status": "failed", "exit_code": error.code}
                status = "http_integration_failed"
            write_state(guard, state_path, status, stage, paths, local_http, http_integration)
        if status == "running":
            status = "complete"
    except FinalBudgetExceeded as error:
        status = "stopped_token_limit"
        stage = f"{stage}:next_request_reserved_{error.reserved}"
    except BaseException as error:
        status = "interrupted_or_failed"
        stage = f"{stage}:{type(error).__name__}"
        if not isinstance(error, (KeyboardInterrupt, SystemExit)):
            print(f"Evaluation stopped: {type(error).__name__}: {error}", flush=True)
    finally:
        gigachat_client.request_json = guard.original
        write_state(guard, state_path, status, stage, paths, local_http, http_integration)
        final = {
            "status": status,
            "state": str(state_path),
            "log": str(log_path),
            "completed": completed_counts(paths),
            "gigachat_api_calls": len(guard.events),
            "budget_counted_tokens": guard.counted_tokens,
            "unknown_usage_upper_bound_tokens": guard.unknown_upper_tokens,
            "remaining_budget_tokens": max(0, LIMIT - guard.counted_tokens),
            "local_http_status": local_http,
            "http_integration": http_integration,
        }
        print(json.dumps(final, ensure_ascii=False), flush=True)
    if status != "complete":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
