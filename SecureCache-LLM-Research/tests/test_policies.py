"""Verify namespace policy, startup modes, Unix boundary, and mock HTTP routing."""
import json
import os
from pathlib import Path
import tempfile
import unittest

import httpx

from experiments.isolation_test import expected_reuse
from gateway.main import create_app
from gateway.policy_manager import PolicyManager, backend_mode
from gateway.private_backend import socket_path
from monitoring.metrics_collector import verify_mode
from test_authentication import KEYS, HEADERS, PAYLOAD


class PolicyTests(unittest.TestCase):
    def test_a_is_disabled_and_b_global(self):
        for policy in ("A", "B"):
            manager = PolicyManager(policy, "N"*43)
            self.assertIsNone(manager.salt("tenant-01"))
            self.assertIsNone(manager.salt("tenant-02"))
        self.assertEqual(backend_mode("A"), "off")
        self.assertEqual(backend_mode("B"), "on")
        self.assertEqual(backend_mode("C"), "on")

    def test_c_stable_distinct_and_keyed(self):
        first = PolicyManager("C", "N"*43)
        second = PolicyManager("C", "N"*43)
        self.assertEqual(first.salt("tenant-01"), second.salt("tenant-01"))
        self.assertNotEqual(first.salt("tenant-01"), first.salt("tenant-02"))
        self.assertNotEqual(first.salt("tenant-01"), PolicyManager("C", "M"*43).salt("tenant-01"))

    def test_invalid_policy_and_mode_mismatch(self):
        for policy in ("D", "", None):
            with self.assertRaises(ValueError):
                PolicyManager(policy, "N"*43)
        with self.assertRaises(ValueError):
            PolicyManager("C", "short")
        for policy in ("A", "B", "C"):
            cache = {"cache_config": [{"enable_prefix_caching": str(policy != "A").lower(),
                                       "block_size": "64"}]}
            verify_mode(cache, policy, 64)
            cache["cache_config"][0]["enable_prefix_caching"] = str(policy == "A").lower()
            with self.assertRaises(ValueError):
                verify_mode(cache, policy, 64)

    def test_socket_path_requires_private_owner_directory(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"backend.sock"
            env = {"SECURECACHE_SOCKET": str(path)}
            self.assertEqual(socket_path(env), path)
            os.chmod(d, 0o755)
            with self.assertRaises(ValueError):
                socket_path(env)
            os.chmod(d, 0o700)
            path.symlink_to("/tmp")
            with self.assertRaises(ValueError):
                socket_path(env)

    def test_isolation_expectations(self):
        self.assertFalse(expected_reuse("A", "tenant1_repeat"))
        self.assertTrue(expected_reuse("B", "tenant2_first"))
        self.assertFalse(expected_reuse("C", "tenant2_first"))
        self.assertTrue(expected_reuse("C", "tenant2_repeat"))


class PolicyGatewayTests(unittest.IsolatedAsyncioTestCase):
    async def test_forwarded_salts_and_streams(self):
        for policy in ("A", "B", "C"):
            received = []
            def backend(req):
                received.append(json.loads(req.content))
                return httpx.Response(200, headers={"content-type":"text/event-stream"},
                                      content="data: [DONE]\n\n")
            app = create_app(httpx.MockTransport(backend), credentials=KEYS, policy=policy,
                             namespace_secret="N"*43, backend_key="K"*43)
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(base_url="http://gateway",
                    transport=httpx.ASGITransport(app=app)) as client:
                    for tenant in ("tenant-01", "tenant-01", "tenant-02"):
                        res = await client.post("/v1/inference", json={**PAYLOAD,"tenant_id":tenant},
                            headers={"Authorization": f"Bearer {KEYS[tenant]}"})
                        self.assertEqual(res.status_code, 200)
                        self.assertIn("[DONE]", res.text)
            if policy == "C":
                self.assertEqual(received[0]["cache_salt"], received[1]["cache_salt"])
                self.assertNotEqual(received[0]["cache_salt"], received[2]["cache_salt"])
            else:
                self.assertTrue(all("cache_salt" not in r for r in received))

    async def test_fail_closed_without_configuration(self):
        from unittest.mock import patch
        with patch.dict(os.environ, {}, clear=True):
            app = create_app(httpx.MockTransport(lambda req: httpx.Response(500)))
            with self.assertRaises(ValueError):
                async with app.router.lifespan_context(app):
                    self.fail("Misconfigured gateway started")



    async def test_real_unix_transport_with_mock_backend(self):
        """Exercise the genuine private socket and production startup check, not GPU cache."""
        import asyncio
        from unittest.mock import patch
        from monitoring.metrics_collector import CONFIG
        calls = []
        async def serve(reader, writer):
            try:
                header = await reader.readuntil(b"\r\n\r\n")
                lines = header.decode().split("\r\n")
                path = lines[0].split()[1]
                headers = dict(line.split(": ", 1) for line in lines[1:] if ": " in line)
                headers = {k.lower(): v for k, v in headers.items()}
                length = int(headers.get("content-length", 0))
                body = await reader.readexactly(length) if length else b""
                calls.append((path, headers.get("authorization"), body))
                content_type = "text/plain"
                if path == "/metrics":
                    result = f'{CONFIG}{{enable_prefix_caching="true",block_size="64"}} 1\n'.encode()
                elif path == "/v1/chat/completions":
                    content_type = "text/event-stream"
                    result = b"data: [DONE]\n\n"
                else:
                    result = b"ok"
                writer.write(f"HTTP/1.1 200 OK\r\nContent-Type: {content_type}\r\n"
                             f"Content-Length: {len(result)}\r\nConnection: close\r\n\r\n".encode()+result)
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"backend.sock"
            try:
                server = await asyncio.start_unix_server(serve, path)
            except PermissionError:
                self.skipTest("Execution sandbox prohibits creating Unix sockets; run on the WSL host")
            try:
                with patch.dict(os.environ, {"SECURECACHE_SOCKET":str(path)}):
                    app = create_app(credentials=KEYS, policy="C",
                                     namespace_secret="N"*43, backend_key="K"*43)
                    async with app.router.lifespan_context(app):
                        async with httpx.AsyncClient(base_url="http://gateway",
                            transport=httpx.ASGITransport(app=app)) as client:
                            res = await client.post("/v1/inference", json=PAYLOAD, headers=HEADERS)
                            self.assertEqual(res.status_code, 200)
                            self.assertIn("[DONE]", res.text)
                    self.assertEqual(calls[-1][0], "/v1/chat/completions")
                    self.assertEqual(calls[-1][1], "Bearer "+"K"*43)
                    self.assertIn("cache_salt", json.loads(calls[-1][2]))
                    wrong = create_app(credentials=KEYS, policy="A",
                                       namespace_secret="N"*43, backend_key="K"*43)
                    with self.assertRaises(ValueError):
                        async with wrong.router.lifespan_context(wrong):
                            self.fail("Gateway accepted cache-on backend for policy A")
            finally:
                server.close()
                await server.wait_closed()


if __name__ == "__main__":
    unittest.main()
