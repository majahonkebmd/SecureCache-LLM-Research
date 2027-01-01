"""GPU-independent M2 checks: fake tokenization and mock HTTP, not vLLM evidence."""
import asyncio
import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path

import httpx

from clients.concurrent_client import replay
from clients.tenant_client import send_request
from experiments.performance_test import summarize
from experiments.run_experiments import plan, write_summary
from experiments.validate_results import audit
from gateway.main import create_app
from gateway.authentication import configured_tenants
from monitoring.metrics_collector import snapshot, delta
from monitoring.request_logger import FIELDS, write_requests
from workloads.generator import build_manifest, load_config

MODEL = "Qwen/Qwen2.5-0.5B-Instruct"
TEST_KEYS = {t: f"test_key_{i:02d}_" + "X"*32 for i, t in enumerate(configured_tenants())}
TEST_HEADERS = {"Authorization": f"Bearer {TEST_KEYS['tenant-01']}"}


def mock_app(transport):
    return create_app(transport, credentials=TEST_KEYS, policy="B",
                      namespace_secret="N"*43, backend_key="K"*43)


class FakeTokenizer:
    def apply_chat_template(self, messages, **kwargs):
        return re.findall(r"\w+|[^\w\s]", " ".join(
            m["role"] + " " + m["content"] for m in messages) + " assistant")


def stream_response(prompt_tokens=10, completion_tokens=2, done=True):
    events = [{"choices": [{"delta": {"role": "assistant"}}]},
              {"choices": [{"delta": {"content": "hello"}}]},
              {"choices": [], "usage": {"prompt_tokens": prompt_tokens,
                                         "completion_tokens": completion_tokens}}]
    data = "".join("data: "+json.dumps(e)+"\n\n" for e in events)
    if done:
        data += "data: [DONE]\n\n"
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=data)


def request(i=1):
    return {"request_id": f"q{i}", "tenant_id": "tenant-01", "input_tokens": 10,
            "scheduled_offset_s": 0, "messages": [{"role": "user", "content": "test"}]}


def metrics_text(hits=0, queries=0, completed=0, enabled=True, error=0):
    return "\n".join([
        f'vllm:cache_config_info{{enable_prefix_caching="{enabled}",block_size="64"}} 1',
        f'vllm:prefix_cache_hits_total{{model_name="{MODEL}"}} {hits}',
        f'vllm:prefix_cache_queries_total{{model_name="{MODEL}"}} {queries}',
        f'vllm:request_success_total{{model_name="{MODEL}",finished_reason="stop"}} {completed}',
        f'vllm:request_success_total{{model_name="{MODEL}",finished_reason="error"}} {error}',
    ])


class WorkloadTests(unittest.TestCase):
    def test_reproducible_manifest(self):
        cfg = load_config()
        one = build_manifest(cfg, FakeTokenizer(), 2, 75, 42)
        two = build_manifest(cfg, FakeTokenizer(), 2, 75, 42)
        self.assertEqual(one, two)
        self.assertNotEqual(one, build_manifest(cfg, FakeTokenizer(), 2, 75, 43))
        self.assertEqual(len(one["requests"]), 30)
        self.assertAlmostEqual(one["actual_cross_tenant_prefix_tokens_min"], 768, delta=64)
        self.assertEqual(len({r["request_id"] for r in one["requests"]}), 30)

    def test_zero_overlap_and_matrix(self):
        cfg = load_config()
        manifest = build_manifest(cfg, FakeTokenizer(), 8, 0, 42)
        self.assertEqual(manifest["cacheable_shared_blocks_min"], 0)
        self.assertEqual(len({r["tenant_id"] for r in manifest["requests"]}), 8)
        self.assertEqual(sum(len(item[-1]) for item in plan(cfg)), 36)
        self.assertEqual(sum(len(item[-1]) for item in plan({k:v for k,v in cfg.items() if k != "policies"})), 24)
        self.assertEqual(sum(len(item[-1]) for item in plan(cfg, True)), 3)


class MetricsTests(unittest.TestCase):
    def test_enabled_and_disabled(self):
        before = snapshot(metrics_text(0, 10, 1), MODEL)
        after = snapshot(metrics_text(64, 110, 3), MODEL)
        result = delta(before, after, "B", 64)
        self.assertEqual(result["cache_hit_rate"], .64)
        self.assertEqual(result["backend_completed"], 2)
        before = snapshot(metrics_text(0, 0, 1, False), MODEL)
        after = snapshot(metrics_text(0, 0, 2, False), MODEL)
        self.assertIsNone(delta(before, after, "A", 64)["cache_hit_rate"])

    def test_wrong_mode_and_reset(self):
        before = snapshot(metrics_text(10, 20, 1), MODEL)
        after = snapshot(metrics_text(5, 10, 2), MODEL)
        with self.assertRaises(ValueError):
            delta(before, after, "B", 64)
        with self.assertRaises(ValueError):
            delta(before, after, "A", 64)

    def test_logger_and_summary_gate(self):
        row = {"request_id":"q1", "status":"ok", "input_tokens":10,
               "expected_input_tokens":10, "output_tokens":2, "ttft_ms":1, "latency_ms":2}
        metrics = {"backend_completed":1, "backend_aborted_or_error":0,
                   "cached_tokens":0, "queried_tokens":0, "cache_hit_rate":None}
        self.assertTrue(summarize([row], 1, metrics, [request()], "A")["valid"])
        self.assertFalse(summarize([{**row, "status":"failed"}], 1, metrics, [request()], "A")["valid"])
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"requests.csv"
            write_requests(path, [row])
            self.assertEqual(path.read_text().splitlines()[0], ",".join(FIELDS))


    def test_audit_matched_pair_and_tampering(self):
        cfg = load_config()
        cfg["requests_per_run"] = 6
        cfg.pop("policies", None)  # Original M2 A/B evidence must still audit.
        manifest = build_manifest(cfg, FakeTokenizer(), 2, 75, 42)
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            (base/"experiment_config.json").write_text(json.dumps(cfg))
            (base/"environment.json").write_text(json.dumps({"pilot": True, "commit":"mock"}))
            (base/"manifests").mkdir()
            scenario = "n2-o75-r0"
            (base/"manifests"/f"{scenario}.json").write_text(json.dumps(manifest))
            manifest_hash = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
            summaries = []
            for condition in ("A", "B"):
                enabled = condition == "B"
                run_id = f"{scenario}-{condition}"
                path = base/run_id
                path.mkdir()
                before_text = metrics_text(0, 0, 0, enabled)
                after_text = metrics_text(64 if enabled else 0, 128 if enabled else 0, 6, enabled)
                (path/"metrics_before.txt").write_text(before_text)
                (path/"metrics_after.txt").write_text(after_text)
                rows = [
                    {"run_id":run_id, "condition":condition, "seed":42, "tenant_count":2,
                     "request_id":r["request_id"], "tenant_id":r["tenant_id"],
                     "status":"ok", "expected_input_tokens":r["input_tokens"],
                     "input_tokens":r["input_tokens"], "output_tokens":2,
                     "ttft_ms":1, "latency_ms":2} for r in manifest["requests"]
                ]
                write_requests(path/"requests.csv", rows)
                result = summarize(rows, 1, delta(snapshot(before_text, MODEL),
                                   snapshot(after_text, MODEL), condition, 64),
                                   manifest["requests"], condition)
                result.update(run_id=run_id, manifest_sha256=manifest_hash)
                (path/"summary.json").write_text(json.dumps(result))
                summaries.append(result)
            write_summary(base/"summary.csv", summaries)
            self.assertEqual(len(audit(base)[0]), 2)
            (base/f"{scenario}-B"/"metrics_after.txt").write_text(metrics_text(0, 128, 6, True))
            with self.assertRaises(ValueError):
                audit(base)


class AsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_client_stream(self):
        async with httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(
                lambda req: stream_response())) as client:
            result = await send_request(client, request())
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["input_tokens"], 10)
        self.assertLessEqual(result["ttft_ms"], result["latency_ms"])

    async def test_incomplete_and_backend_errors(self):
        async with httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(
                lambda req: stream_response(done=False))) as client:
            result = await send_request(client, request())
        self.assertEqual(result["error_type"], "IncompleteStream")
        async with httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(
                lambda req: httpx.Response(502))) as client:
            result = await send_request(client, request())
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["http_status"], 502)

    async def test_bounded_concurrency(self):
        active = 0
        peak = 0

        async def backend(req):
            nonlocal active, peak
            active += 1
            peak = max(active, peak)
            await asyncio.sleep(.01)
            active -= 1
            return stream_response()
        rows, _ = await replay([request(i) for i in range(6)], "http://test", 2, 8,
                                transport=httpx.MockTransport(backend))
        self.assertEqual(peak, 2)
        self.assertTrue(all(row["status"] == "ok" for row in rows))

    async def test_gateway_validation_and_forwarding(self):
        received = []

        def backend(req):
            if req.url.path == "/health":
                return httpx.Response(200)
            received.append(json.loads(req.content))
            return stream_response()

        app = mock_app(httpx.MockTransport(backend))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(base_url="http://gateway",
                                        transport=httpx.ASGITransport(app=app)) as client:
                self.assertEqual((await client.get("/health")).status_code, 200)
                payload = {k: request()[k] for k in ("request_id", "tenant_id", "messages")}
                result = await client.post("/v1/inference", json=payload, headers=TEST_HEADERS)
                self.assertEqual(result.status_code, 200)
                self.assertIn("[DONE]", result.text)
                self.assertEqual(result.headers["x-request-id"], "q1")
                self.assertEqual((await client.post("/v1/inference",
                    json={**payload, "cache_salt":"other"}, headers=TEST_HEADERS)).status_code, 422)
                self.assertEqual((await client.post("/v1/inference",
                    json={**payload, "max_tokens":999}, headers=TEST_HEADERS)).status_code, 422)
        self.assertEqual(len(received), 1)
        self.assertNotIn("tenant_id", received[0])
        self.assertNotIn("cache_salt", received[0])
        self.assertTrue(received[0]["stream_options"]["include_usage"])

    async def test_gateway_backend_failure(self):
        app = mock_app(httpx.MockTransport(lambda req: httpx.Response(503)))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(base_url="http://gateway",
                        transport=httpx.ASGITransport(app=app)) as client:
                payload = {k: request()[k] for k in ("request_id", "tenant_id", "messages")}
                self.assertEqual((await client.post("/v1/inference", json=payload, headers=TEST_HEADERS)).status_code, 503)
                self.assertEqual((await client.get("/health")).status_code, 503)


if __name__ == "__main__":
    unittest.main()
