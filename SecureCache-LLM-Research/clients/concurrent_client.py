"""Replay a fixed workload with Poisson or fixed arrivals and bounded concurrency."""
import asyncio
import time

import httpx

from clients.tenant_client import send_request


async def replay(requests: list[dict], gateway: str, concurrency: int, max_tokens: int,
                 *, transport=None, credentials=None) -> tuple[list[dict], float]:
    if concurrency < 1:
        raise ValueError("Concurrency must be positive")
    if credentials is not None and any(r["tenant_id"] not in credentials for r in requests):
        raise ValueError("Workload includes tenants without credentials")
    limit = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(
        base_url=gateway, timeout=httpx.Timeout(120, connect=10), trust_env=False,
        limits=httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency),
        transport=transport,
    ) as client:
        origin = time.perf_counter()

        async def execute(request):
            scheduled = request["scheduled_offset_s"]
            await asyncio.sleep(max(0, origin + scheduled - time.perf_counter()))
            async with limit:
                dispatched = time.perf_counter()
                result = await send_request(client, request, max_tokens, credential=(
                    credentials[request["tenant_id"]] if credentials is not None else None))
                result["scheduled_offset_s"] = scheduled
                result["dispatch_delay_ms"] = round(max(0, dispatched-origin-scheduled)*1000, 3)
                return result

        rows = await asyncio.gather(*(execute(request) for request in requests))
        elapsed = time.perf_counter() - origin
    return rows, elapsed
