# M3 implementation — authenticated cache isolation

> **Provenance note:** Historical milestone tags, commit hashes and private-archive checkout instructions below document the original experiment. The public repository is a clean snapshot, so those refs are not available here. Use the current README for a new reproducible run.

**Verification:** Live WSL GPU tests passed; evidence and the historical `m3-isolation` tag are published. M2 is frozen at `m2-baselines` (0d856f9). See the [M3 completion report](m3-completion-report.md) for actual results and provenance.

## Design

The gateway accepts a tenant bearer credential, resolves an allow-listed identity and compares the declared tenant label against that identity. It rejects missing/invalid/ambiguous credentials (401), impersonation (403), and unsupported client overrides such as cache_salt or policy (422). The request schema forbids arbitrary fields, and the gateway builds a fresh upstream payload. The tenant credential is never passed upstream. The backend uses a separate operator-only key.

| Policy | vLLM startup | Server-selected cache salt | Intended reuse |
|---|---|---|---|
| A | Prefix caching disabled | omitted | None |
| B | Prefix caching enabled | omitted (M2 global namespace) | Same- and cross-tenant |
| C | Prefix caching enabled | HMAC-SHA256(namespace secret, domain/version + authenticated tenant ID) | Same-tenant only |

C's namespace is deterministic for a fixed tenant and secret and differs across tenants. It is not a user-provided cache salt or physical memory partition. Changing the secret changes the namespace; fresh processes clear previous cache state. Prefix caching is not equivalent to KV caching during generation: A disables only reuse of prior request prefixes.

The model, tokenizer, output cap, block size and scheduling remain unchanged. The runner selects policies from trusted experiment configuration, launches a fresh vLLM backend and gateway for each run, checks the backend's cache mode and gateway policy, and uses the identical workload manifest across policies. The runner rotates A/B/C order over three repeats, validates metrics, and retains historical A/B audit support for M2 artifacts. M3's pilot consists of three runs of six measured requests each; the M4 matrix is 36 runs / 1,080 requests.

## Local network boundary

The existing recorded vLLM help file advertises `--uds` (when set, host/port are ignored). M3 launches the backend on a Unix domain socket inside a short operator-owned directory with mode 0700, created separately for each run. The gateway and metrics collector connect via HTTP over this socket. There is no backend TCP listener. The gateway binds to 127.0.0.1:8080. The private environment is generated locally with mode 0600 using cryptographically random keys; it is ignored by Git. Only the trusted operator should have the credential map, namespace secret and backend key. Individual tenants should receive only their own bearer credential. The runner checks that direct unauthenticated /v1/models access on the socket is rejected and the authenticated request succeeds. It also checks for an unexpected legacy TCP backend at port 8000.

The socket prevents other OS users from connecting through its private directory; it does not defend against a malicious process running as the same trusted OS user, root/admin, a compromised gateway, resource contention, or every possible timing channel. Do not make the gateway/backend public. vLLM's API key covers only selected endpoints; the private socket is the actual backend network boundary. See [vLLM security guidance](https://docs.vllm.ai/en/stable/usage/security/). Production deployments require a dedicated service identity, TLS, network isolation, secure secret management, authorization, and additional hardening.

## Reproduce in a compatible WSL environment

Use the existing M1 virtual environment and cached model. Stop any previously running manual gateway/backend on 8080/8000. The M3 runner starts both services itself. Do not use M2's historical manual TCP launch instructions with the authenticated implementation.

```bash
source .venv/bin/activate
python -m unittest discover -s tests -v
python -m scripts.create_m3_env
source .env.m3
python -m experiments.run_experiments --pilot --plan
```

Create the private environment only once; the script refuses to overwrite an existing secret file. Never paste credentials into reports/chat or commit them. In subsequent shells, source the existing file. If a previous .env.m3 exists, inspect ownership locally and do not overwrite it.

### Gate 1: controlled isolation experiment

```bash
python -m experiments.isolation_test --out results/raw/m3-isolation
```

This launches three independent backend/gateway pairs (one per condition) using only synthetic prompts. Each condition rejects missing/invalid credentials, a tenant mismatch, salt override and policy override. The experiment confirms rejected requests do not alter backend counters. After a separate short warmup, it executes four sequential identical long-prompt requests through the gateway, collecting before/after cache counters and each request's timings. It requires exactly one completed request and no backend error for each stage.

| Request | A expected cache hit | B expected cache hit | C expected cache hit |
|---|---|---|---|
| Tenant 01 first | No | No | No |
| Tenant 01 repeat | No | Yes | Yes |
| Tenant 02 first | No | Yes | No |
| Tenant 02 repeat | No | Yes | Yes |

This table defines the expected behavior. The original WSL GPU execution matched all 12 cases; the observed cached-token counts are in [isolation_summary.csv](../results/m3/isolation_summary.csv). The script writes raw Prometheus snapshots, status checks, observed hit counts and summary.csv. It fails rather than reporting PASS if observed reuse differs. Use a new output path for retries; preserve all evidence.

### Gate 2: authenticated A/B/C pilot

```bash
python -m experiments.run_experiments --pilot --out results/raw/m3-pilot
python -m experiments.validate_results results/raw/m3-pilot --export results/m3/pilot_summary.csv
```

The original WSL run passed the validator for 3 runs and 18 measured requests; see [pilot_summary.csv](../results/m3/pilot_summary.csv). Save the unit and live test outputs and small validated summaries; retain raw files in a private local backup. Both technical gates passed; the `m3-isolation` tag preserves their historical snapshot. The later full matrix is a separate experiment.

## Verification and provenance

- Initial development sandbox: 24/25 tests passed; one Unix-socket integration test skipped because the sandbox could not create sockets. Python compile, shell syntax and A/B/C plan generation passed.
- Original WSL GPU host: **25/25 tests passed**, including the previously skipped real Unix transport test (mock HTTP backend, not GPU cache evidence). See [unit-tests.txt](../results/m3/unit-tests.txt).
- Separate live vLLM test: **12/12** isolation requests passed. The runner checked unauthorized-rejection cases and backend mode on startup. B reused 768 tokens across tenants; C's first request in the second tenant's namespace reused zero and its repeat reused 768.
- Live A/B/C pilot: **18/18 successful measured requests**, all three runs passed; saved-results validation checked original local raw artifacts. Published summaries were separately checked for consistency.
- Measured commit `1fa882794615d9051ba112a76d04e2cb69e40553`; validated evidence committed at `29e3d5190e13ee05bd4fe2f901b3663d7e091002`. Existing M1 and M2 tags and results were not altered.

See [M3 completion report](m3-completion-report.md) for metrics and limitations. The [completed final evaluation](m4-completion-report.md) reports the full repeated experiments. Neither mock tests nor the small GPU experiment prove comprehensive privacy or statistical significance.
