"""Smoke test experiment."""

"""Controlled KV-cache smoke test for SecureCache-LLM."""

import argparse
import csv
import json
import time
import uuid
from pathlib import Path

import requests
from prometheus_client.parser import text_string_to_metric_families


BASE_URL = "http://127.0.0.1:8000"
MODEL = "Qwen/Qwen2.5-0.5B-Instruct"

HITS = "vllm:prefix_cache_hits_total"
QUERIES = "vllm:prefix_cache_queries_total"
SUCCESS = "vllm:request_success_total"


def get_metrics():
    """Retrieve metrics from the local inference server."""

    response = requests.get(
        f"{BASE_URL}/metrics",
        timeout=10
    )
    response.raise_for_status()

    samples = [
        sample
        for family in text_string_to_metric_families(response.text)
        for sample in family.samples
    ]

    return response.text, samples


def metric_value(samples, name):
    """Extract a metric counter for the selected model."""

    values = [
        sample.value
        for sample in samples
        if sample.name == name
        and sample.labels.get("model_name") == MODEL
    ]

    if not values:
        raise RuntimeError(f"Missing metric: {name}")

    return sum(values)


def generate(prompt, salt=None):
    """Generate a streamed response and measure latency."""

    payload = {
        "model": MODEL,
        "messages": [
            {
                "role": "system",
                "content": prompt
            },
            {
                "role": "user",
                "content": "Summarize the document in one sentence."
            }
        ],
        "temperature": 0,
        "max_tokens": 8,
        "stream": True
    }

    if salt is not None:
        payload["cache_salt"] = salt

    first_token = None
    completed = False
    output = []

    start = time.perf_counter()

    with requests.post(
        f"{BASE_URL}/v1/chat/completions",
        json=payload,
        stream=True,
        timeout=(10, 120)
    ) as response:

        response.raise_for_status()

        for line in response.iter_lines(chunk_size=1):

            if not line.startswith(b"data: "):
                continue

            data = line[6:]

            if data == b"[DONE]":
                completed = True
                break

            event = json.loads(data)

            if "error" in event:
                raise RuntimeError(event["error"])

            choices = event.get("choices", [])

            if not choices:
                continue

            content = choices[0].get("delta", {}).get("content")

            if content:
                if first_token is None:
                    first_token = time.perf_counter()

                output.append(content)

    end = time.perf_counter()

    if first_token is None or not completed:
        raise RuntimeError("Incomplete streaming response")

    return {
        "ttft_ms": (first_token - start) * 1000,
        "latency_ms": (end - start) * 1000,
        "output": "".join(output)
    }


def run_test(name, prompt, salt, expect_hit, mode, directory):

    raw_before, before = get_metrics()

    (directory / f"{name}_before.txt").write_text(raw_before)

    result = generate(prompt, salt)

    # Allow asynchronous metrics updates to arrive.
    previous_count = metric_value(before, SUCCESS)
    deadline = time.monotonic() + 15

    while True:

        raw_after, after = get_metrics()

        completed = metric_value(after, SUCCESS) - previous_count

        if completed == 1:
            break

        if completed < 0 or completed > 1:
            raise RuntimeError(
                "Server restarted or another request interfered"
            )

        if time.monotonic() >= deadline:
            raise RuntimeError("Metrics update timed out")

        time.sleep(0.2)

    (directory / f"{name}_after.txt").write_text(raw_after)

    hits = (
        metric_value(after, HITS)
        - metric_value(before, HITS)
    )

    queries = (
        metric_value(after, QUERIES)
        - metric_value(before, QUERIES)
    )

    if hits < 0 or queries < 0 or hits > queries:
        raise RuntimeError("Invalid cache counter changes")

    hit_rate = hits / queries if queries > 0 else None

    if expect_hit:
        passed = hits > 0 and queries > 0
    else:
        passed = hits == 0 and (
            queries > 0 or mode == "off"
        )

    row = {
        "test": name,
        "cache_mode": mode,
        "expected_hit": expect_hit,
        "ttft_ms": round(result["ttft_ms"], 3),
        "latency_ms": round(result["latency_ms"], 3),
        "queried_tokens": int(queries),
        "cached_tokens": int(hits),
        "hit_rate": round(hit_rate, 6) if hit_rate is not None else None,
        "passed": passed
    }

    print(
        f"{name:20s} | "
        f"TTFT: {row['ttft_ms']:8.3f} ms | "
        f"Hits: {int(hits):5d} | "
        f"Queries: {int(queries):5d} | "
        f"{'PASS' if passed else 'FAIL'}"
    )

    return row


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--mode",
        choices=["on", "off"],
        required=True
    )

    args = parser.parse_args()

    run_id = uuid.uuid4().hex

    directory = (
        Path("results/smoke")
        / f"{args.mode}_{run_id[:12]}"
    )

    directory.mkdir(parents=True, exist_ok=False)

    raw, samples = get_metrics()

    configs = [
        sample.labels
        for sample in samples
        if sample.name == "vllm:cache_config_info"
    ]

    if not configs:
        raise RuntimeError("Cache configuration metric unavailable")

    expected_setting = str(args.mode == "on")

    if any(
        config.get("enable_prefix_caching") != expected_setting
        for config in configs
    ):
        raise RuntimeError(
            "Actual server cache mode does not match test mode"
        )

    (directory / "cache_config.json").write_text(
        json.dumps(configs, indent=2)
    )

    # Warm up the model separately from measured requests.
    print("Warming up the inference engine...")

    generate(
        "Synthetic warm-up document. " * 150
        + "Warm-up complete."
    )

    time.sleep(2)

    # Fresh synthetic prompt for each test execution.
    # The unique identifier prevents reuse from earlier runs.
    prompt = (
        f"Document identifier: {run_id}\n"
        + (
            "Distributed systems coordinate independent "
            "computers through message passing. "
        ) * 100
    )

    salt_a = f"namespace-a-{run_id}"
    salt_b = f"namespace-b-{run_id}"

    if args.mode == "on":

        tests = [
            ("global_cold", None, False),
            ("global_warm", None, True),
            ("namespace_a_cold", salt_a, False),
            ("namespace_a_warm", salt_a, True),
            ("namespace_b_cold", salt_b, False),
            ("namespace_b_warm", salt_b, True)
        ]

    else:

        tests = [
            ("no_cache_first", None, False),
            ("no_cache_repeat", None, False)
        ]

    print("\nStarting controlled smoke test\n")

    rows = []

    for name, salt, expected in tests:

        row = run_test(
            name,
            prompt,
            salt,
            expected,
            args.mode,
            directory
        )

        rows.append(row)

        with (directory / "summary.csv").open(
            "w", newline=""
        ) as file:

            writer = csv.DictWriter(
                file,
                fieldnames=list(row.keys())
            )

            writer.writeheader()
            writer.writerows(rows)

    print("\nResults directory:", directory)

    if all(row["passed"] for row in rows):
        print("SMOKE TEST PASSED")
    else:
        raise SystemExit("SMOKE TEST FAILED")


if __name__ == "__main__":
    main()
