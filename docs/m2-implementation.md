# Historical A/B baseline — workload generation and clients

> **Provenance note:** Historical milestone tags, commit hashes and private-archive checkout instructions below document the original experiment. The public repository is a clean snapshot, so those refs are not available here. Use the current README for a new reproducible run.

This describes the M2 baseline at the `m2-baselines` tag. The current implementation adds authenticated per-tenant isolation and compares all three policies.

## Implementation map

| File | Responsibility |
|---|---|
| `gateway/main.py` | Strict local inference endpoint, health, bounded output and trusted request payload |
| `gateway/inference_client.py` | Async HTTP streaming relay, timeout and upstream error handling |
| `clients/tenant_client.py` | Independent client, first content TTFT, total latency, real streamed usage and failure handling |
| `clients/concurrent_client.py` | Bounded concurrency, seeded scheduled arrivals and recorded dispatch delay |
| `workloads/generator.py` | Reproducible synthetic prompt generation using the pinned model chat tokenizer |
| `workloads/synthetic_prompts.json` | Artificial shared text, private document content and query pattern |
| `configs/experiment_config.yaml` | Explicit A/B workload and experiment controls |
| `configs/tenants.yaml` | Synthetic tenant label prefix (not credentials) |
| `monitoring/request_logger.py` | CSV schema with one row for every attempted measured request |
| `monitoring/metrics_collector.py` | Before/after backend counters, exact model selection and mode verification |
| `experiments/performance_test.py` | Warm-up exclusion, actual execution and run-level validation |
| `experiments/run_experiments.py` | Matched A/B manifest, fresh backend process for each condition/repetition, metadata and run summary |
| `experiments/validate_results.py` | Independent audit of saved CSV, JSON, manifest and raw metrics; small summary export |
| `tests/test_m2.py` | GPU-independent checks (mock HTTP and synthetic test tokenizer) |

## Verification status

- Tested module compilation and the 24-run baseline/2-run pilot matrix.
- 11 GPU-independent tests verify deterministic manifest construction, zero complete shared cache blocks for 0% target overlap, bounded concurrency, request streaming parsing, gateway validation, error propagation, counter resets/mode mismatch, CSV and summary logic, and reject tampered mock run evidence.
- Metrics parser was checked against real M1 saved Prometheus snapshots: B global warm = 896/955 cached/queried tokens (93.82%); A repeated = zero cached and zero queried, rate undefined.
- **Live WSL verification passed:** gateway health and single/concurrent tenant clients, real model-tokenized workload overlap (771 shared tokens for 75% target), streaming usage, and backend lifecycle during the repeated experiments.
- Student-side A/B pilot passed (2 runs, 12/12 successful requests); repeated baseline passed (24 runs, 720/720 successful requests, zero errors). Separate saved-results validator reported PASS for both groups, including matched manifests, CSV schema, timing and raw cache counter deltas.
- See [M2 completion report](m2-completion-report.md) and the [validated summary CSVs](../results/m2/). These were executed by the student on the WSL GPU; the documentation author did not independently rerun the GPU. The previous M1 evidence is unchanged.

## Experimental controls and limitations

The model, model revision, hardware, inference flags and context length remain those of M1. The default baseline selects only A and B. Tenant IDs in M2 are client-provided synthetic labels, and the gateway rejects unknown fields including `cache_salt` and `policy`. This is not authentication, and M2 is not a multi-tenant security boundary. Use loopback only. The subsequent [M3 implementation](m3-implementation.md) authenticates tenants, assigns namespaces server-side and prevents direct backend TCP access.

Cache hit counters refer to reused prompt tokens and query tokens, not per-request Boolean hits. Hits can include same-tenant reuse even in the 0% shared-prefix workload. Input length is targeted within a small integer tolerance and verified against actual streamed usage; realized prefix overlap is reported in tokens and complete cache blocks. An experiment with failures, a cache mode mismatch, excessive/negative counter deltas, missing token usage, or zero hits in the repeated B workload fails validation rather than being presented as success. Because cold/warm cache timings vary, the full repeated matrix measures performance distributions rather than extrapolating M1's smoke timings.

Follow the [historical baseline reproduction instructions](m2-completion-report.md#reproduction) in a separate checkout. The technical gate has passed; retain the raw experimental artifacts locally and preserve the measured commit when documenting the milestone.
