"""Execute and validate one controlled A, B or C workload run."""
import asyncio
import hashlib
import json
import math
import time
from pathlib import Path

import httpx

from clients.concurrent_client import replay
from clients.tenant_client import send_request
from monitoring.metrics_collector import SUCCESS, fetch_metrics, verify_mode, delta
from monitoring.request_logger import write_requests


def percentile(numbers, p):
    values = sorted(numbers)
    if not values:
        return None
    index = (len(values)-1)*p
    low, high = math.floor(index), math.ceil(index)
    return round(values[low] + (values[high]-values[low])*(index-low), 3)


def summarize(rows, elapsed, metrics, expected, condition):
    successful = [r for r in rows if r["status"] == "ok"]
    if len(rows) != len(expected) or len({r["request_id"] for r in rows}) != len(rows):
        raise ValueError("Missing or duplicate request rows")
    if {r["request_id"] for r in rows} != {r["request_id"] for r in expected}:
        raise ValueError("Request IDs differ from workload manifest")
    errors = []
    if len(successful) != len(rows):
        errors.append("Failed or timed-out requests")
    if any(r["input_tokens"] != r["expected_input_tokens"] for r in successful):
        errors.append("Backend input lengths differ from tokenizer manifest")
    if any(r["ttft_ms"] is None or not 0 <= r["ttft_ms"] <= r["latency_ms"]
           for r in successful):
        errors.append("Invalid request timings")
    if metrics["backend_completed"] != len(rows) or metrics["backend_aborted_or_error"] != 0:
        errors.append("Backend completion/error counters do not match measured workload")
    if condition == "B" and metrics["cached_tokens"] == 0:
        errors.append("No prefix reuse observed in repeated synthetic workload")
    summary = {
        "attempted_requests": len(rows), "successful_requests": len(successful),
        "failed_requests": len(rows)-len(successful),
        "success_rate": len(successful)/len(rows),
        "elapsed_s": round(elapsed, 6),
        "requests_per_second": len(successful)/elapsed,
        "output_tokens_per_second": sum(r["output_tokens"] for r in successful)/elapsed,
        **metrics,
        "valid": not errors, "validation_errors": "; ".join(errors),
    }
    for metric in ("ttft_ms", "latency_ms"):
        for name, p in (("p50", .5), ("p95", .95), ("p99", .99)):
            summary[f"{metric}_{name}"] = percentile([r[metric] for r in successful], p)
    return summary


async def wait_counter(config, previous, count):
    deadline = time.monotonic() + config["metrics_timeout_s"]
    while True:
        raw, snap = await fetch_metrics(config["backend_url"], config["model"])
        current = snap["counters"][SUCCESS] - previous
        if current == count:
            return raw, snap
        if current < 0 or current > count:
            raise ValueError("Server restart or unrelated requests interfered with counters")
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Backend completion metrics did not settle: {current}/{count}")
        await asyncio.sleep(.25)


async def run(config, manifest, condition, repeat, directory: Path, run_id, credentials):
    """Backend and gateway must be live and dedicated to this run."""
    directory.mkdir(parents=True, exist_ok=True)
    raw, initial = await fetch_metrics(config["backend_url"], config["model"], allow_uninitialized=True)
    verify_mode(initial, condition, config["block_size"])
    (directory / "metrics_initial.txt").write_text(raw)
    async with httpx.AsyncClient(base_url=config["gateway_url"], timeout=120,
                                 trust_env=False) as client:
        for i in range(config["warmup_requests"]):
            warm = {"request_id": f"{run_id}-warm-{i}", "tenant_id": "warmup",
                    "messages": [{"role": "user", "content": f"Warm-up {run_id} {i}: say hello."}]}
            record = await send_request(client, warm, config["max_output_tokens"],
                                        credential=credentials["warmup"])
            if record["status"] != "ok":
                raise RuntimeError(f"Model warm-up failed: {record['error_type']}")
    before_raw, before = await wait_counter(config, initial["counters"][SUCCESS],
                                            config["warmup_requests"])
    (directory / "metrics_before.txt").write_text(before_raw)
    verify_mode(before, condition, config["block_size"])
    concurrency = min(manifest["tenant_count"], config["max_concurrency"])
    requests = manifest["requests"]
    rows, elapsed = await replay(requests, config["gateway_url"], concurrency,
                                 config["max_output_tokens"], credentials=credentials)
    for row in rows:
        row.update(run_id=run_id, condition=condition, seed=manifest["seed"],
                   tenant_count=manifest["tenant_count"], concurrency=concurrency,
                   shared_prefix_pct=manifest["shared_prefix_pct"], repeat=repeat)
    write_requests(directory / "requests.csv", rows)
    try:
        after_raw, after = await wait_counter(config, before["counters"][SUCCESS], len(rows))
        (directory / "metrics_after.txt").write_text(after_raw)
        metrics = delta(before, after, condition, config["block_size"])
        summary = summarize(rows, elapsed, metrics, requests, condition)
    except Exception as exc:
        # Preserve evidence, including rows and last available metrics, on a failed gate.
        try:
            last_raw, _ = await fetch_metrics(config["backend_url"], config["model"])
            (directory / "metrics_after_failed.txt").write_text(last_raw)
        except Exception:
            pass
        (directory / "validation_error.json").write_text(json.dumps({"error": str(exc)}, indent=2))
        raise
    serialized = json.dumps(manifest, sort_keys=True).encode()
    summary.update(
        run_id=run_id, condition=condition, repeat=repeat, seed=manifest["seed"],
        tenant_count=manifest["tenant_count"], concurrency=concurrency,
        shared_prefix_pct=manifest["shared_prefix_pct"],
        actual_cross_tenant_prefix_tokens_min=manifest["actual_cross_tenant_prefix_tokens_min"],
        actual_cross_tenant_prefix_tokens_max=manifest["actual_cross_tenant_prefix_tokens_max"],
        manifest_sha256=hashlib.sha256(serialized).hexdigest(),
    )
    (directory / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary
