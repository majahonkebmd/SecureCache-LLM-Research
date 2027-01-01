"""Write a row for every request attempt, without prompt or credential contents."""
import csv
from pathlib import Path

FIELDS = [
    "run_id", "request_id", "tenant_id", "prompt_id", "condition", "seed",
    "tenant_count", "concurrency", "shared_prefix_pct", "repeat",
    "scheduled_offset_s", "dispatch_delay_ms", "expected_input_tokens",
    "input_tokens", "output_tokens", "ttft_ms", "latency_ms",
    "status", "http_status", "error_type",
]


def write_requests(path: Path, rows: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows({field: row.get(field) for field in FIELDS} for row in rows)
