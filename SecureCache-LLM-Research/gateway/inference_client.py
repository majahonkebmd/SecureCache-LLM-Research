"""Async, unbuffered transport to the private inference backend."""
import httpx


class BackendError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


async def open_stream(client: httpx.AsyncClient, payload: dict) -> httpx.Response:
    try:
        request = client.build_request("POST", "/v1/chat/completions", json=payload)
        response = await client.send(request, stream=True)
    except httpx.TimeoutException as exc:
        raise BackendError(504, "Inference backend timed out") from exc
    except httpx.HTTPError as exc:
        raise BackendError(502, "Inference backend unavailable") from exc
    if response.status_code != 200:
        status = 503 if response.status_code == 503 else 502
        await response.aclose()
        raise BackendError(status, "Inference backend rejected the request")
    if "text/event-stream" not in response.headers.get("content-type", "").lower():
        await response.aclose()
        raise BackendError(502, "Inference backend did not return an event stream")
    return response


async def relay(response: httpx.Response):
    """Relay bytes without buffering the completion; close on disconnect."""
    try:
        async for chunk in response.aiter_bytes():
            yield chunk
    except httpx.HTTPError:
        # Headers have already been sent. An incomplete SSE stream is a failure.
        raise
    finally:
        await response.aclose()
