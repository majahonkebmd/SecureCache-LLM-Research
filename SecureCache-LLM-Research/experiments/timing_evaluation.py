"""Matched, synthetic timing evaluation restricted to the dedicated local testbed.

An operator schedules equal-length artificial prompts using two authenticated
test tenants. No external endpoints, real prompts, or secret inference.
"""
import argparse
import asyncio
import csv
import datetime
import json
import math
from pathlib import Path
import random
import statistics

import httpx

from clients.tenant_client import send_request
from experiments.performance_test import wait_counter
from experiments.run_experiments import fresh_backend, git_metadata
from gateway.authentication import load_credentials
from monitoring.metrics_collector import delta, fetch_metrics, snapshot, SUCCESS
from workloads.generator import ROOT, load_config, load_tokenizer, token_ids

POLICIES = ("A", "B", "C")
WORDS = "apple pear peach plum grape lemon lime melon berry kiwi garden meadow river pond leaf tree cloud rain snow wind stone sand grass hill ocean lake field flower bird fish seed fruit".split()
BODY = " Synthetic benchmark document about fruit, gardens and weather." * 80


def build_plan(config, tokenizer, repeat, pairs):
    """Use unique first cache blocks; exact equal chat-token lengths in each run."""
    rng = random.Random(config["seed"] + repeat)
    seen = set()
    length = None

    def new_prompt():
        nonlocal length
        for _ in range(2000):
            prefix = " ".join(rng.choices(WORDS, k=24))
            messages = [{"role": "user", "content": prefix + BODY}]
            ids = token_ids(tokenizer, messages)
            if not (3 * config["block_size"] <= len(ids)
                    <= config["context_limit"] - config["max_output_tokens"]):
                raise ValueError("Synthetic prompt outside context budget")
            block = tuple(ids[:config["block_size"]])
            if block in seen or (length is not None and len(ids) != length):
                continue
            length = len(ids)
            seen.add(block)
            return messages
        raise ValueError("Unable to generate an equal-length unique synthetic prefix")

    def request(identifier, tenant, messages):
        return {"request_id": f"r{repeat}-{identifier}", "tenant_id": tenant,
                "input_tokens": len(token_ids(tokenizer, messages)), "messages": messages}

    warmups = [request(f"warm-{i}", "warmup", new_prompt())
               for i in range(config["warmup_requests"])]
    order = [True] * (pairs // 2) + [False] * (pairs - pairs // 2)
    rng.shuffle(order)
    trials = []
    for pair, matched_first in enumerate(order):
        for position, matched in enumerate((matched_first, not matched_first)):
            target = new_prompt()
            primer = target if matched else new_prompt()
            ident = f"p{pair}-s{position}"
            trials.append({"pair": pair, "position": position, "matched": matched,
                           "prime": request(ident + "-prime", "tenant-01", primer),
                           "probe": request(ident + "-probe", "tenant-02", target)})
    return {"repeat": repeat, "seed": config["seed"] + repeat,
            "input_tokens": length, "warmups": warmups, "trials": trials}


def expected_hit(policy, matched, role):
    return policy == "B" and matched and role == "probe"


def valid_observation(row, request, counts, policy, matched, role):
    return (row["status"] == "ok" and row["input_tokens"] == request["input_tokens"]
            and isinstance(row["ttft_ms"], (float, int))
            and math.isfinite(row["ttft_ms"]) and math.isfinite(row["latency_ms"])
            and 0 <= row["ttft_ms"] <= row["latency_ms"]
            and counts["backend_completed"] == 1
            and counts["backend_aborted_or_error"] == 0
            and (counts["cached_tokens"] > 0) == expected_hit(policy, matched, role))


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


async def run_condition(config, plan, policy, directory, keys):
    rows = []
    async with fresh_backend(config, policy, directory):
        async with httpx.AsyncClient(base_url=config["gateway_url"], timeout=120,
                                     trust_env=False) as client:
            raw, before = await fetch_metrics(config["backend_url"], config["model"],
                                              allow_uninitialized=True)
            for request in plan["warmups"]:
                row = await send_request(client, request, config["max_output_tokens"],
                                         credential=keys["warmup"])
                if row["status"] != "ok" or row["input_tokens"] != request["input_tokens"]:
                    raise RuntimeError("Synthetic long-prompt warm-up failed")
                raw, before = await wait_counter(config, before["counters"][SUCCESS], 1)
            for trial in plan["trials"]:
                for role in ("prime", "probe"):
                    request = trial[role]
                    name = request["request_id"]
                    (directory / f"{name}-before.txt").write_text(raw)
                    row = await send_request(client, request, config["max_output_tokens"],
                                             credential=keys[request["tenant_id"]])
                    if row["status"] != "ok":
                        dump(directory / "failed_request.json", row)
                        raise RuntimeError(f"Failed request: {name}")
                    after_raw, after = await wait_counter(config, before["counters"][SUCCESS], 1)
                    (directory / f"{name}-after.txt").write_text(after_raw)
                    counts = delta(before, after, policy, config["block_size"])
                    valid = valid_observation(row, request, counts, policy, trial["matched"], role)
                    rows.append({"policy": policy, "repeat": plan["repeat"],
                                 "pair": trial["pair"], "position": trial["position"],
                                 "matched": trial["matched"], "role": role,
                                 **row, **counts, "valid": valid})
                    dump(directory / "observations.json", rows)
                    if not valid:
                        raise RuntimeError(f"Invalid synthetic control: {policy} {name}")
                    raw, before = after_raw, after
    return rows


def auc_matched_faster(matched, unmatched):
    """AUC for the pre-specified score -TTFT; ties count as half."""
    if not matched or not unmatched:
        raise ValueError("Both synthetic control groups are required")
    return sum((m < u) + 0.5 * (m == u) for m in matched for u in unmatched) / (
        len(matched) * len(unmatched))


def summarize(rows):
    per_run = []
    for policy in POLICIES:
        repeats = sorted({r["repeat"] for r in rows if r["policy"] == policy})
        for repeat in repeats:
            probes = [r for r in rows if r["policy"] == policy and r["repeat"] == repeat
                      and r["role"] == "probe"]
            matched = {r["pair"]: r["ttft_ms"] for r in probes if r["matched"]}
            unmatched = {r["pair"]: r["ttft_ms"] for r in probes if not r["matched"]}
            if not matched or matched.keys() != unmatched.keys():
                raise ValueError("Incomplete paired timing observations")
            diff = [unmatched[p] - matched[p] for p in matched]
            per_run.append({"policy": policy, "repeat": repeat, "pairs": len(diff),
                            "matched_ttft_median_ms": statistics.median(matched.values()),
                            "unmatched_ttft_median_ms": statistics.median(unmatched.values()),
                            "paired_ttft_difference_median_ms": statistics.median(diff),
                            "auc_matched_faster": auc_matched_faster(
                                list(matched.values()), list(unmatched.values()))})
    return per_run


def audit(directory):
    """Recheck archived row identity, time validity and raw counter deltas."""
    meta = json.loads((directory / "environment.json").read_text())
    config = json.loads((directory / "experiment_config.json").read_text())
    rows = []
    for repeat in range(meta["repetitions"]):
        plan = json.loads((directory / f"plan-r{repeat}.json").read_text())
        if plan["repeat"] != repeat or len(plan["trials"]) != 2 * meta["pairs"]:
            raise ValueError("Incomplete experiment plan")
        for pair in range(meta["pairs"]):
            trials = [t for t in plan["trials"] if t["pair"] == pair]
            if len(trials) != 2 or {t["matched"] for t in trials} != {False, True}:
                raise ValueError("Missing paired synthetic control")
        for policy in POLICIES:
            run = directory / f"{policy}-r{repeat}"
            observations = json.loads((run / "observations.json").read_text())
            expected = [(t, role) for t in plan["trials"] for role in ("prime", "probe")]
            if len(observations) != len(expected):
                raise ValueError(f"Incomplete run {run.name}")
            for row, (trial, role) in zip(observations, expected):
                request = trial[role]
                keys = {"policy": policy, "repeat": repeat, "pair": trial["pair"],
                        "position": trial["position"], "matched": trial["matched"],
                        "role": role, "request_id": request["request_id"],
                        "tenant_id": request["tenant_id"]}
                if any(row[k] != v for k, v in keys.items()):
                    raise ValueError("Observation metadata does not match plan")
                name = request["request_id"]
                before = snapshot((run / f"{name}-before.txt").read_text(), config["model"])
                after = snapshot((run / f"{name}-after.txt").read_text(), config["model"])
                counts = delta(before, after, policy, config["block_size"])
                if any(row[k] != v for k, v in counts.items()) or not row["valid"] or not valid_observation(
                        row, request, counts, policy, trial["matched"], role):
                    raise ValueError("Invalid saved observation")
                rows.append(row)
    return rows


async def execute(config, plans, out, pairs):
    keys = load_credentials()
    out.mkdir(parents=True, exist_ok=False)
    dump(out / "environment.json", {
        "utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "repetitions": len(plans), "pairs": pairs, **git_metadata()})
    dump(out / "experiment_config.json", config)
    for plan in plans:
        repeat = plan["repeat"]
        dump(out / f"plan-r{repeat}.json", plan)
        shift = repeat % len(POLICIES)
        for policy in POLICIES[shift:] + POLICIES[:shift]:
            rows = await run_condition(config, plan, policy, out / f"{policy}-r{repeat}", keys)
            print(f"{policy}-r{repeat}: {len(rows)} valid measured requests", flush=True)
    rows = audit(out)
    write_csv(out / "observations.csv", rows)
    write_csv(out / "timing_summary.csv", summarize(rows))
    print(f"PASS: {len(rows)} measured requests; {len(rows)//2} timing probes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "configs/experiment_config.yaml")
    parser.add_argument("--repetitions", type=int, default=5, choices=range(1, 11))
    parser.add_argument("--pairs", type=int, default=10, choices=range(2, 21, 2))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--audit", type=Path)
    parser.add_argument("--export", type=Path)
    args = parser.parse_args()
    if args.audit:
        rows = audit(args.audit)
        summaries = summarize(rows)
        if args.export:
            write_csv(args.export, summaries)
        for policy in POLICIES:
            values = [r["auc_matched_faster"] for r in summaries if r["policy"] == policy]
            effects = [r["paired_ttft_difference_median_ms"] for r in summaries
                       if r["policy"] == policy]
            print(f"{policy}: mean within-run AUC={statistics.mean(values):.4f}; "
                  f"median paired TTFT difference across runs={statistics.median(effects):.3f} ms")
        print(f"PASS: {len(rows)} measured requests; {len(rows)//2} timing probes")
        return
    if not args.plan and args.out is None:
        parser.error("--out is required for a live run")
    config = load_config(args.config)
    tokenizer = load_tokenizer(config)
    plans = [build_plan(config, tokenizer, r, args.pairs) for r in range(args.repetitions)]
    for plan in plans:
        print(f"Repeat {plan['repeat']}: {plan['input_tokens']} input tokens, "
              f"{len(plan['trials'])} matched/unmatched trials per policy")
    if not args.plan:
        asyncio.run(execute(config, plans, args.out, args.pairs))


if __name__ == "__main__":
    main()
