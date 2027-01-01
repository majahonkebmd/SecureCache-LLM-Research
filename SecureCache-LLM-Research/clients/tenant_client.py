"""Single independent tenant; stream and measure first content and completion."""
import argparse
import asyncio
import json
import os
import time
import uuid

import httpx

GATEWAY = "http://127.0.0.1:8080"


async def send_request(client: httpx.AsyncClient, request: dict, max_tokens: int = 8,
                       on_content=None, *, credential=None) -> dict:
    row = {
        "request_id": request["request_id"], "tenant_id": request["tenant_id"],
        "prompt_id": request.get("prompt_id"),
        "expected_input_tokens": request.get("input_tokens"),
        "input_tokens": None, "output_tokens": None, "ttft_ms": None,
        "status": "failed", "http_status": None, "error_type": None,
    }
    payload = {k: request[k] for k in ("request_id", "tenant_id", "messages")}
    payload["max_tokens"] = max_tokens
    start = time.perf_counter()
    try:
        completed = False
        headers = {"Authorization": f"Bearer {credential}"} if credential is not None else {}
        async with client.stream("POST", "/v1/inference", json=payload, headers=headers) as response:
            row["http_status"] = response.status_code
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    completed = True
                    break
                event = json.loads(data)
                if event.get("error"):
                    raise ValueError("BackendErrorEvent")
                usage = event.get("usage")
                if usage is not None:
                    row["input_tokens"] = usage.get("prompt_tokens")
                    row["output_tokens"] = usage.get("completion_tokens")
                for choice in event.get("choices", []):
                    content = choice.get("delta", {}).get("content")
                    if isinstance(content, str) and content:
                        if row["ttft_ms"] is None:
                            row["ttft_ms"] = (time.perf_counter() - start) * 1000
                        if on_content:
                            on_content(content)
        if not completed or row["ttft_ms"] is None:
            raise ValueError("IncompleteStream")
        if not isinstance(row["input_tokens"], int) or not isinstance(row["output_tokens"], int):
            raise ValueError("MissingUsage")
        row["status"] = "ok"
    except httpx.TimeoutException:
        row["status"] = "timeout"
        row["error_type"] = "Timeout"
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        row["error_type"] = str(exc) if isinstance(exc, ValueError) and str(exc) in {
            "BackendErrorEvent", "IncompleteStream", "MissingUsage"
        } else type(exc).__name__
    row["latency_ms"] = (time.perf_counter() - start) * 1000
    for field in ("ttft_ms", "latency_ms"):
        if row[field] is not None:
            row[field] = round(row[field], 3)
    return row


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tenant", default="tenant-01")
    parser.add_argument("--prompt", default="Explain distributed caching in one sentence.")
    parser.add_argument("--gateway", default=GATEWAY)
    parser.add_argument("--max-tokens", type=int, default=8, choices=range(1, 65))
    args = parser.parse_args()
    credential = os.environ.get("SECURECACHE_TENANT_KEY")
    if not credential:
        parser.error("Set the individual SECURECACHE_TENANT_KEY environment variable")
    request = {
        "request_id": str(uuid.uuid4()), "tenant_id": args.tenant,
        "messages": [{"role": "user", "content": args.prompt}],
    }
    async with httpx.AsyncClient(base_url=args.gateway, timeout=httpx.Timeout(120, connect=10),
                                 trust_env=False) as client:
        row = await send_request(client, request, args.max_tokens,
                                 on_content=lambda text: print(text, end="", flush=True),
                                 credential=credential)
    print("\n" + json.dumps(row, indent=2))
    if row["status"] != "ok":
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
