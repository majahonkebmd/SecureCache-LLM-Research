"""HTTP authorization tests with mock upstream, never real credentials."""
import json
import unittest

import httpx

from gateway.authentication import Authenticator, AuthenticationError, configured_tenants, validate_credentials
from gateway.main import create_app

KEYS = {tenant: f"test_key_{i:02d}_" + "X"*32 for i, tenant in enumerate(configured_tenants())}
HEADERS = {"Authorization": f"Bearer {KEYS['tenant-01']}"}
PAYLOAD = {"request_id": "id-1", "tenant_id": "tenant-01",
           "messages": [{"role": "user", "content": "Synthetic"}]}


class CredentialTests(unittest.TestCase):
    def test_mapping(self):
        auth = Authenticator(KEYS)
        self.assertEqual(auth.authenticate(HEADERS["Authorization"]), "tenant-01")
        self.assertEqual(auth.authenticate(f"Bearer {KEYS['tenant-02']}"), "tenant-02")
        for bad in (None, "", "Basic fake", "Bearer " + "Z"*43, "Bearer bad"):
            with self.subTest(bad=bad), self.assertRaises(AuthenticationError):
                auth.authenticate(bad)

    def test_config_rejects_missing_duplicate_and_invalid(self):
        for credentials in ({}, {t: "A"*43 for t in KEYS},
                            {**KEYS, "tenant-01": "short"}):
            with self.assertRaises(ValueError):
                validate_credentials(credentials, configured_tenants())


class GatewayAuthTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.received = []
        def backend(req):
            self.received.append((json.loads(req.content), req.headers.get("authorization")))
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  content="data: [DONE]\n\n")
        self.app = create_app(httpx.MockTransport(backend), credentials=KEYS, policy="C",
                              namespace_secret="N"*43, backend_key="K"*43)
        self.lifespan = self.app.router.lifespan_context(self.app)
        await self.lifespan.__aenter__()
        self.client = httpx.AsyncClient(base_url="http://gateway",
                                       transport=httpx.ASGITransport(app=self.app))

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.lifespan.__aexit__(None, None, None)

    async def test_valid_and_upstream_credential(self):
        response = await self.client.post("/v1/inference", json=PAYLOAD, headers=HEADERS)
        self.assertEqual(response.status_code, 200)
        self.assertIn("[DONE]", response.text)
        payload, auth = self.received[0]
        self.assertEqual(auth, "Bearer " + "K"*43)
        self.assertNotIn("tenant_id", payload)
        self.assertEqual(len(payload["cache_salt"]), 64)
        self.assertNotIn("cache_salt", response.text)

    async def test_missing_invalid_and_duplicate_authorization(self):
        for headers in ({}, {"Authorization": "Bearer " + "Z"*43},
                        [("Authorization", HEADERS["Authorization"])]*2):
            response = await self.client.post("/v1/inference", json=PAYLOAD, headers=headers)
            self.assertEqual(response.status_code, 401)
        self.assertEqual(self.received, [])

    async def test_tenant_spoof(self):
        response = await self.client.post("/v1/inference",
            json={**PAYLOAD, "tenant_id": "tenant-02"}, headers=HEADERS)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.received, [])

    async def test_reject_client_overrides(self):
        for extra in ({"cache_salt": "other"}, {"policy": "B"}, {"model": "other"},
                      {"tenant": "tenant-02"}, {"namespace": "other"}):
            response = await self.client.post("/v1/inference", json={**PAYLOAD, **extra}, headers=HEADERS)
            self.assertEqual(response.status_code, 422)
        self.assertEqual(self.received, [])


if __name__ == "__main__":
    unittest.main()
