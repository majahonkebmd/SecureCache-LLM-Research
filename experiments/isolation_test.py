"""Defensive A/B/C isolation check on the dedicated local synthetic testbed."""
import argparse
import asyncio
import csv
import datetime
import json
from pathlib import Path

import httpx

from clients.tenant_client import send_request
from experiments.performance_test import wait_counter
from experiments.run_experiments import fresh_backend, git_metadata
from gateway.authentication import load_credentials
from monitoring.metrics_collector import delta, fetch_metrics, SUCCESS
from workloads.generator import ROOT, load_config

# Identical artificial prompt; long enough for several full prefix-cache blocks.
PROMPT = " ".join(["Synthetic benchmark document about fruit, gardens and weather."] * 80)
TENANTS = ("tenant-01", "tenant-02")
STAGES = (("tenant1_cold", TENANTS[0]), ("tenant1_repeat", TENANTS[0]),
          ("tenant2_first", TENANTS[1]), ("tenant2_repeat", TENANTS[1]))


def expected_reuse(condition, stage):
    if condition == "A":
        return False
    if condition == "B":
        return stage != "tenant1_cold"
    if condition == "C":
        return stage in ("tenant1_repeat", "tenant2_repeat")
    raise ValueError("Invalid isolation policy")


async def run_condition(config, condition, directory, keys, repeat):
    observations = []
    async with fresh_backend(config, condition, directory):
        async with httpx.AsyncClient(base_url=config["gateway_url"], timeout=120,
                                     trust_env=False) as client:
            payload = {"request_id": "auth-check", "tenant_id": TENANTS[0],
                       "messages": [{"role": "user", "content": "Synthetic check"}]}
            auth = {"Authorization": f"Bearer {keys[TENANTS[0]]}"}
            checks = [
                ("missing", payload, {}, 401),
                ("invalid", payload, {"Authorization": "Bearer invalid"}, 401),
                ("spoof", {**payload, "tenant_id": TENANTS[1]}, auth, 403),
                ("salt_override", {**payload, "cache_salt": "client-value"}, auth, 422),
                ("policy_override", {**payload, "policy": "B"}, auth, 422),
            ]
            raw, before_checks = await fetch_metrics(config["backend_url"], config["model"],
                                                     allow_uninitialized=True)
            (directory/"auth_before.txt").write_text(raw)
            statuses = {}
            for name, body, headers, expected in checks:
                response = await client.post("/v1/inference", json=body, headers=headers)
                statuses[name] = response.status_code
                if response.status_code != expected:
                    raise RuntimeError(f"Authorization check failed: {name} ({response.status_code})")
            raw, initial = await fetch_metrics(config["backend_url"], config["model"],
                                               allow_uninitialized=True)
            (directory/"auth_after.txt").write_text(raw)
            (directory/"auth_status.json").write_text(json.dumps(statuses, indent=2))
            if initial["counters"] != before_checks["counters"]:
                raise RuntimeError("Rejected gateway requests changed backend counters")
            warm = {"request_id": "warmup", "tenant_id": "warmup",
                    "messages": [{"role": "user", "content": "Say hello."}]}
            record = await send_request(client, warm, config["max_output_tokens"],
                                        credential=keys["warmup"])
            if record["status"] != "ok":
                raise RuntimeError("Warm-up failed")
            before_raw, before = await wait_counter(config, initial["counters"][SUCCESS], 1)
            for stage, tenant in STAGES:
                (directory/f"{stage}_before.txt").write_text(before_raw)
                request = {"request_id": f"{condition}-{repeat}-{stage}", "tenant_id": tenant,
                           "messages": [{"role": "user", "content": PROMPT}]}
                row = await send_request(client, request, config["max_output_tokens"],
                                         credential=keys[tenant])
                if row["status"] != "ok" or row["input_tokens"] < 3*config["block_size"]:
                    raise RuntimeError(f"Request failed or prompt too short: {stage}")
                after_raw, after = await wait_counter(config, before["counters"][SUCCESS], 1)
                (directory/f"{stage}_after.txt").write_text(after_raw)
                counts = delta(before, after, condition, config["block_size"])
                reuse = counts["cached_tokens"] > 0
                expected = expected_reuse(condition, stage)
                valid = (reuse == expected and counts["backend_completed"] == 1
                         and counts["backend_aborted_or_error"] == 0)
                observations.append({"condition": condition, "repeat": repeat, "stage": stage,
                                     "tenant_id": tenant, "input_tokens": row["input_tokens"],
                                     "ttft_ms": row["ttft_ms"], "latency_ms": row["latency_ms"],
                                     **counts, "expected_reuse": expected, "valid": valid})
                (directory/"observations.json").write_text(json.dumps(observations, indent=2))
                print(f"{condition} repeat={repeat} {stage}: hits={counts['cached_tokens']}, "
                      f"expected_reuse={expected}, valid={valid}", flush=True)
                if not valid:
                    raise RuntimeError(f"Isolation validation failed: {condition} {stage}")
                before_raw, before = after_raw, after
    return observations


async def execute(config, out, repetitions):
    keys = load_credentials()
    out.mkdir(parents=True, exist_ok=False)
    (out/"environment.json").write_text(json.dumps(
        {"utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
         "repetitions": repetitions, **git_metadata()}, indent=2))
    (out/"experiment_config.json").write_text(json.dumps(config, indent=2))
    (out/"synthetic_prompt.json").write_text(json.dumps({"prompt": PROMPT}, indent=2))
    observations = []
    for repeat in range(repetitions):
        for condition in ("A", "B", "C"):
            observations.extend(await run_condition(config, condition,
                                                   out/f"{condition}-r{repeat}", keys, repeat))
    with (out/"summary.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(observations[0]))
        writer.writeheader()
        writer.writerows(observations)
    print(f"PASS: {len(observations)} measured sequential requests across A/B/C")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=ROOT/"configs/experiment_config.yaml")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repetitions", type=int, default=1, choices=range(1, 11))
    args = parser.parse_args()
    asyncio.run(execute(load_config(args.config), args.out, args.repetitions))


if __name__ == "__main__":
    main()
