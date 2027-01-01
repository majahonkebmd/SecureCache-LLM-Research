"""Authenticated local gateway with server-selected cache isolation."""
from contextlib import asynccontextmanager
import os
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from gateway.inference_client import BackendError, open_stream, relay
from gateway.authentication import (AuthenticationError, Authenticator, configured_tenants,
                                    load_credentials, validate_credentials, validate_secret)
from gateway.policy_manager import PolicyManager
from gateway.private_backend import backend_transport
from monitoring.metrics_collector import snapshot, verify_mode

MODEL = "Qwen/Qwen2.5-0.5B-Instruct"
BACKEND = "http://127.0.0.1:8000"


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["system", "user"]
    content: str = Field(min_length=1, max_length=24000)


class InferenceRequest(BaseModel):
    # Explicitly reject cache_salt, model, policy and other untrusted overrides.
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")
    tenant_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    messages: list[Message] = Field(min_length=1, max_length=2)
    max_tokens: int = Field(default=8, ge=1, le=64)


def create_app(transport=None, *, credentials=None, policy=None, namespace_secret=None,
               backend_key=None):
    # Explicit arguments are used by tests; production settings are loaded at startup.
    @asynccontextmanager
    async def lifespan(app):
        keys = (load_credentials() if credentials is None else
                validate_credentials(credentials, configured_tenants()))
        manager = PolicyManager(policy if policy is not None else os.getenv("SECURECACHE_POLICY"),
                                namespace_secret if namespace_secret is not None else
                                os.getenv("SECURECACHE_NAMESPACE_SECRET"))
        upstream_key = validate_secret(backend_key if backend_key is not None else
                                       os.getenv("VLLM_API_KEY"), "Backend key")
        if (upstream_key in keys.values() or manager.namespace_secret in keys.values()
                or upstream_key == manager.namespace_secret):
            raise ValueError("Backend, namespace and tenant secrets must be distinct")
        app.state.auth = Authenticator(keys)
        app.state.policy = manager
        # This project intentionally binds both services to the trusted loopback host.
        if os.getenv("SECURECACHE_BACKEND_URL", BACKEND) != BACKEND:
            raise ValueError("M3 requires the private loopback backend")
        # User-provided requests never control this internal URL.
        async with httpx.AsyncClient(
            base_url=BACKEND,
            headers={"Authorization": f"Bearer {upstream_key}"},
            timeout=httpx.Timeout(120, connect=10),
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
            trust_env=False,
            transport=transport if transport is not None else backend_transport(),
        ) as backend:
            if transport is None:
                result = await backend.get("/metrics", timeout=10)
                result.raise_for_status()
                verify_mode(snapshot(result.text, MODEL, allow_uninitialized=True), manager.policy, 64)
            app.state.backend = backend
            yield

    app = FastAPI(title="SecureCache-LLM M3 local gateway", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    async def health():
        try:
            result = await app.state.backend.get("/health", timeout=5)
            result.raise_for_status()
        except httpx.HTTPError as exc:
            raise HTTPException(503, "Inference backend not ready") from exc
        return {"status": "ok", "model": MODEL, "stage": "M3-local", "policy": app.state.policy.policy}

    @app.post("/v1/inference")
    async def inference(body: InferenceRequest, request: Request):
        authorization = request.headers.getlist("authorization")
        try:
            tenant = app.state.auth.authenticate(authorization[0] if len(authorization) == 1 else None)
        except AuthenticationError as exc:
            raise HTTPException(401, "Invalid or missing credentials",
                                headers={"WWW-Authenticate": "Bearer"}) from exc
        if body.tenant_id != tenant:
            raise HTTPException(403, "Tenant identity does not match credential")
        roles = [m.role for m in body.messages]
        if roles not in (["user"], ["system", "user"]):
            raise HTTPException(422, "Expected user or system followed by user")
        payload = {
            "model": MODEL,
            "messages": [m.model_dump() for m in body.messages],
            "temperature": 0,
            "max_tokens": body.max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        salt = app.state.policy.salt(tenant)
        if salt is not None:
            payload["cache_salt"] = salt
        try:
            upstream = await open_stream(app.state.backend, payload)
        except BackendError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        return StreamingResponse(
            relay(upstream),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "X-Request-ID": body.request_id,
            },
        )

    return app


app = create_app()
