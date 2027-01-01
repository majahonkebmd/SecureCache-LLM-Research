"""Independent audit of saved M2 experiment artifacts; never invent missing results."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

from experiments.run_experiments import plan
from experiments.performance_test import summarize
from monitoring.metrics_collector import snapshot, delta
from monitoring.request_logger import FIELDS


def audit(directory: Path):
    config = json.loads((directory/"experiment_config.json").read_text())
    env = json.loads((directory/"environment.json").read_text())
    with (directory/"summary.csv").open(newline="") as f:
        summaries = list(csv.DictReader(f))
    planned = {
        f"n{n}-o{o}-r{r}-{c}" for n, o, r, _, conditions in plan(config, env["pilot"])
        for c in conditions
    }
    ids = [row["run_id"] for row in summaries]
    if set(ids) != planned or len(ids) != len(planned):
        raise ValueError("Experiment matrix is incomplete or has duplicate runs")
    audits = []
    for run_id in sorted(planned):
        scenario, condition = run_id.rsplit("-", 1)
        run_dir = directory/run_id
        manifest = json.loads((directory/"manifests"/f"{scenario}.json").read_text())
        expected_hash = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
        recorded = json.loads((run_dir/"summary.json").read_text())
        if recorded["manifest_sha256"] != expected_hash:
            raise ValueError(f"Manifest changed: {run_id}")
        before = snapshot((run_dir/"metrics_before.txt").read_text(), config["model"])
        after = snapshot((run_dir/"metrics_after.txt").read_text(), config["model"])
        metrics = delta(before, after, condition, config["block_size"])
        with (run_dir/"requests.csv").open(newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames != FIELDS:
                raise ValueError(f"Wrong request CSV schema: {run_id}")
            rows = list(reader)
        for row in rows:
            if (row["run_id"] != run_id or row["condition"] != condition
                    or int(row["seed"]) != manifest["seed"]
                    or int(row["tenant_count"]) != manifest["tenant_count"]):
                raise ValueError(f"Request metadata mismatch: {run_id}")
            for key in ("input_tokens", "output_tokens", "expected_input_tokens"):
                row[key] = int(row[key]) if row[key] else None
            for key in ("ttft_ms", "latency_ms"):
                row[key] = float(row[key]) if row[key] else None
        expected = {r["request_id"]: r for r in manifest["requests"]}
        for row in rows:
            req = expected.get(row["request_id"])
            if (req is None or row["tenant_id"] != req["tenant_id"]
                    or row["expected_input_tokens"] != req["input_tokens"]):
                raise ValueError(f"Request does not match manifest: {run_id}")
        measured = summarize(rows, recorded["elapsed_s"], metrics, manifest["requests"], condition)
        if not measured["valid"] or not recorded["valid"]:
            raise ValueError(f"Validation failed for {run_id}: {measured['validation_errors']}")
        # Recheck exact counts/metrics; elapsed time stored rounded to 6 decimal places.
        for key in ("attempted_requests", "successful_requests", "failed_requests",
                    "queried_tokens", "cached_tokens", "cache_hit_rate", "backend_completed",
                    "backend_aborted_or_error", "ttft_ms_p50", "ttft_ms_p95", "ttft_ms_p99",
                    "latency_ms_p50", "latency_ms_p95", "latency_ms_p99"):
            if recorded[key] != measured[key]:
                raise ValueError(f"Recorded {key} differs from evidence: {run_id}")
        csv_row = next(r for r in summaries if r["run_id"] == run_id)
        if any(csv_row.get(key, "") != ("" if value is None else str(value))
               for key, value in recorded.items()):
            raise ValueError(f"Summary CSV differs from run summary JSON: {run_id}")
        audits.append(recorded)
    return audits, env


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--export", type=Path, help="Optional small, validated summary CSV")
    args = parser.parse_args()
    audits, env = audit(args.directory)
    if args.export:
        args.export.parent.mkdir(parents=True, exist_ok=True)
        with args.export.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(audits[0])+["git_commit", "pilot"])
            writer.writeheader()
            writer.writerows({**row, "git_commit": env["commit"], "pilot": env["pilot"]} for row in audits)
    print(f"PASS: {len(audits)} runs, {sum(r['attempted_requests'] for r in audits)} requests, "
          "matched manifests, CSV schema, timing and raw cache counter deltas verified.")


if __name__ == "__main__":
    main()
