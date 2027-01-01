"""Generate deterministic synthetic workloads, measured with the pinned chat tokenizer."""
import argparse
from collections.abc import Mapping
import itertools
import json
import random
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def load_config(path=ROOT / "configs/experiment_config.yaml"):
    config = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError("Expected experiment configuration mapping")
    server = yaml.safe_load((ROOT / "server/server_config.yaml").read_text())
    if config["model"] != server["model"] or config["model_revision"] != server["revision"]:
        raise ValueError("Experiment model/revision must match the existing server configuration")
    if config["backend_url"] != "http://127.0.0.1:8000" or config["gateway_url"] != "http://127.0.0.1:8080":
        raise ValueError("M2 runner is intentionally restricted to the local backend and gateway")
    integer_positive = ("context_limit", "block_size", "input_tokens", "max_output_tokens",
                        "requests_per_run", "repetitions", "max_concurrency", "warmup_requests",
                        "startup_timeout_s", "metrics_timeout_s")
    for key in integer_positive:
        if type(config[key]) is not int or config[key] < 1:
            raise ValueError(f"{key} must be a positive integer")
    if config["context_limit"] != 4096 or config["block_size"] != 64:
        raise ValueError("M2 must match M1 context and cache-block configuration")
    if config["input_tokens"] < 128 or config["input_tokens"] + config["max_output_tokens"] + 16 > 4096:
        raise ValueError("Input budget must leave room for output and token-length tolerance")
    if config["max_output_tokens"] > 64 or config["max_concurrency"] > 16:
        raise ValueError("Exceeds M2 gateway/backend output or concurrency limit")
    if type(config["seed"]) is not int:
        raise ValueError("seed must be an integer")
    if config["arrival_pattern"] not in ("poisson", "fixed") or config["requests_per_second"] <= 0:
        raise ValueError("Invalid arrival pattern/rate")
    policies = config.get("policies", ["A", "B"])
    if policies not in (["A", "B"], ["A", "B", "C"]):
        raise ValueError("Policies must be [A, B] or [A, B, C]")
    counts = config["tenant_counts"]
    overlaps = config["shared_prefix_percentages"]
    if not counts or len(counts) != len(set(counts)) or any(
        type(n) is not int or not 2 <= n <= min(8, config["requests_per_run"]) for n in counts
    ):
        raise ValueError("Tenant counts must be distinct and between 2 and requests_per_run")
    if not overlaps or len(overlaps) != len(set(overlaps)) or any(
        type(p) is not int or not 0 <= p <= 90 for p in overlaps
    ):
        raise ValueError("Overlap percentages must be distinct integers from 0 to 90")
    return config


def load_tokenizer(config):
    from transformers import AutoTokenizer
    return AutoTokenizer.from_pretrained(config["model"], revision=config["model_revision"],
                                         local_files_only=True, trust_remote_code=False)


def token_ids(tokenizer, messages):
    # Explicitly tokenize the exact chat template served by the pinned model.
    ids = tokenizer.apply_chat_template(messages, tokenize=True, add_generation_prompt=True, return_dict=False)
    if isinstance(ids, Mapping):
        ids = ids["input_ids"]
    if hasattr(ids, "tolist"):
        ids = ids.tolist()
    if ids and isinstance(ids[0], list):
        ids = ids[0]
    return list(ids)


def lcp(left, right):
    return next((i for i, (a, b) in enumerate(zip(left, right)) if a != b),
                min(len(left), len(right)))


def closest_repetitions(score, target, upper):
    """Find a near-target repetition count using monotonic approximate search."""
    low, high = 0, upper
    while low < high:
        middle = (low + high) // 2
        if score(middle) < target:
            low = middle + 1
        else:
            high = middle
    candidates = range(max(0, low-2), min(upper, low+2)+1)
    return min(candidates, key=lambda n: (abs(score(n)-target), n))


def build_manifest(config, tokenizer, tenant_count, overlap_pct, seed, *,
                   prompts=None, tenant_prefix=None):
    if tenant_count > config["requests_per_run"] or tenant_count < 2:
        raise ValueError("Tenant count must fit the request count")
    if prompts is None:
        prompts = json.loads((ROOT / "workloads/synthetic_prompts.json").read_text())
    if tenant_prefix is None:
        tenant_prefix = yaml.safe_load((ROOT / "configs/tenants.yaml").read_text())["tenant_id_prefix"]
    desired = config["input_tokens"]
    shared_target = round(desired * overlap_pct / 100)
    tenants = [f"{tenant_prefix}-{i+1:02d}" for i in range(tenant_count)]

    def messages(common, tenant, private, query_id):
        return [
            {"role": "system", "content": common + f"\nPrivate synthetic document {tenant}.\n" + private},
            {"role": "user", "content": prompts["query_template"].format(query_id=query_id)},
        ]

    def shared_score(n):
        common = prompts["shared_sentence"] * n
        return lcp(token_ids(tokenizer, messages(common, tenants[0], "", "000000")),
                   token_ids(tokenizer, messages(common, tenants[1], "", "000000")))

    n_shared = 0 if overlap_pct == 0 else closest_repetitions(shared_score, shared_target, desired)
    common = prompts["shared_sentence"] * n_shared
    private_docs = {}
    for tenant in tenants:
        def private_score(n):
            return len(token_ids(tokenizer, messages(common, tenant,
                       prompts["private_sentence"] * n, "000000")))
        n_private = closest_repetitions(private_score, desired, desired)
        private_docs[tenant] = prompts["private_sentence"] * n_private

    rng = random.Random(seed)
    order = list(itertools.islice(itertools.cycle(tenants), config["requests_per_run"]))
    rng.shuffle(order)
    offset = 0.0
    records = []
    first_tokens = {}
    for i, tenant in enumerate(order):
        if i:
            rate = config["requests_per_second"]
            offset += rng.expovariate(rate) if config["arrival_pattern"] == "poisson" else 1/rate
        qid = f"{i:06d}"
        prompt = messages(common, tenant, private_docs[tenant], qid)
        ids = token_ids(tokenizer, prompt)
        if len(ids) + config["max_output_tokens"] > config["context_limit"]:
            raise ValueError("Generated prompt exceeds context limit")
        if abs(len(ids) - desired) > max(16, round(desired * 0.03)):
            raise ValueError(f"Generated length {len(ids)} is too far from target {desired}")
        first_tokens.setdefault(tenant, ids)
        records.append({
            "request_id": f"s{seed}-n{tenant_count}-o{overlap_pct}-q{qid}",
            "prompt_id": f"{tenant}-{qid}", "tenant_id": tenant,
            "scheduled_offset_s": round(offset, 6), "input_tokens": len(ids),
            "messages": prompt,
        })
    overlaps = [lcp(a, b) for a, b in itertools.combinations(first_tokens.values(), 2)]
    if overlap_pct == 0 and max(overlaps) >= config["block_size"]:
        raise ValueError("Zero-overlap workload unexpectedly shares a full cache block")
    if overlap_pct and abs(min(overlaps) - shared_target) > config["block_size"]:
        raise ValueError("Realized common prefix differs from target by more than a cache block")
    return {
        "schema_version": 1, "model": config["model"], "model_revision": config["model_revision"],
        "seed": seed, "tenant_count": tenant_count, "shared_prefix_pct": overlap_pct,
        "target_input_tokens": desired, "max_output_tokens": config["max_output_tokens"],
        "arrival_pattern": config["arrival_pattern"], "requests_per_second": config["requests_per_second"],
        "actual_cross_tenant_prefix_tokens_min": min(overlaps),
        "actual_cross_tenant_prefix_tokens_max": max(overlaps),
        "actual_cross_tenant_prefix_pct_min": round(100*min(overlaps)/desired, 3),
        "cacheable_shared_blocks_min": min(overlaps)//config["block_size"],
        "requests": records,
    }


def save_manifest(path: Path, manifest):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=ROOT/"configs/experiment_config.yaml")
    parser.add_argument("--tenants", type=int, default=2)
    parser.add_argument("--overlap", type=int, default=75)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    config = load_config(args.config)
    manifest = build_manifest(config, load_tokenizer(config), args.tenants, args.overlap,
                              config["seed"] if args.seed is None else args.seed)
    save_manifest(args.out, manifest)
    print(f"Saved {len(manifest['requests'])} requests to {args.out}")
    print("Actual cross-tenant shared prefix (tokens):",
          manifest["actual_cross_tenant_prefix_tokens_min"], "to",
          manifest["actual_cross_tenant_prefix_tokens_max"])


if __name__ == "__main__":
    main()
