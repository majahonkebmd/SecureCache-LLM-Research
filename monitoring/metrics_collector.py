"""Backend metrics snapshots and strict run-level counter accounting."""
import math
import re

import httpx

from gateway.policy_manager import backend_mode
from gateway.private_backend import backend_transport

HITS = "vllm:prefix_cache_hits_total"
QUERIES = "vllm:prefix_cache_queries_total"
SUCCESS = "vllm:request_success_total"
CONFIG = "vllm:cache_config_info"
COUNTERS = (HITS, QUERIES, SUCCESS)
_SAMPLE = re.compile(r'^([\w:]+)(?:\{(.*)\})?\s+(\S+)(?:\s+\S+)?$')
_LABEL = re.compile(r'([\w]+)="((?:\\.|[^"\\])*)"')


def samples(text: str, name: str):
    result = []
    for line in text.splitlines():
        if not (line.startswith(name + "{") or line.startswith(name + " ")):
            continue
        match = _SAMPLE.fullmatch(line)
        if not match or match.group(1) != name:
            raise ValueError(f"Cannot parse metric {name}")
        labels = dict(_LABEL.findall(match.group(2) or ""))
        value = float(match.group(3))
        if not math.isfinite(value):
            raise ValueError(f"Non-finite metric {name}")
        result.append((labels, value))
    return result


def snapshot(text: str, model: str, *, allow_uninitialized=False):
    entries = samples(text, CONFIG)
    if not entries:
        raise ValueError("Cache configuration metric missing")
    configs = [labels for labels, _ in entries]
    counters = {}
    for name in COUNTERS:
        matching = [(labels, value) for labels, value in samples(text, name)
                    if labels.get("model_name") == model]
        if not matching and not allow_uninitialized:
            raise ValueError(f"Missing backend metric {name} for {model}")
        counters[name] = sum(value for _, value in matching)
        if name == SUCCESS:
            counters["aborted_or_error"] = sum(value for labels, value in matching
                                               if labels.get("finished_reason") in ("abort", "error"))
    return {"counters": counters, "cache_config": configs}


def verify_mode(snap, condition, block_size):
    expected = str(backend_mode(condition) == "on").lower()
    for config in snap["cache_config"]:
        if config.get("enable_prefix_caching", "").lower() != expected:
            raise ValueError("Backend cache configuration does not match condition")
        if int(config.get("block_size", 0)) != block_size:
            raise ValueError("Backend cache block size differs from M1")


def delta(before, after, condition, block_size):
    verify_mode(before, condition, block_size)
    verify_mode(after, condition, block_size)
    if before["cache_config"] != after["cache_config"]:
        raise ValueError("Backend configuration changed during the run")
    values = {}
    for key, start in before["counters"].items():
        difference = after["counters"][key] - start
        if difference < 0 or not float(difference).is_integer():
            raise ValueError(f"Invalid or reset counter: {key}")
        values[key] = int(difference)
    hits, queries = values[HITS], values[QUERIES]
    if hits > queries or (condition == "A" and hits != 0):
        raise ValueError("Invalid prefix-cache hit count")
    if condition in ("B", "C") and queries == 0:
        raise ValueError("Caching enabled but no prefix-cache queries")
    return {
        "queried_tokens": queries, "cached_tokens": hits,
        "cache_hit_rate": hits/queries if queries else None,
        "backend_completed": values[SUCCESS], "backend_aborted_or_error": values["aborted_or_error"],
    }


async def fetch_metrics(backend_url: str, model: str, *, allow_uninitialized=False):
    async with httpx.AsyncClient(base_url=backend_url, timeout=10, trust_env=False,
                                 transport=backend_transport()) as client:
        response = await client.get("/metrics")
        response.raise_for_status()
        return response.text, snapshot(response.text, model, allow_uninitialized=allow_uninitialized)
