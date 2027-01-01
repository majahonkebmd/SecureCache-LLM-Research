# M3 completion report — authenticated cache isolation

> **Provenance note:** Historical milestone tags, commit hashes and private-archive checkout instructions below document the original experiment. The public repository is a clean snapshot, so those refs are not available here. Use the current README for a new reproducible run.

**Status:** Technical verification passed on the original WSL GPU host; validated summaries are published and the historical `m3-isolation` tag is available.  
**Measured implementation:** `1fa882794615d9051ba112a76d04e2cb69e40553`  
**Published evidence commit:** `29e3d5190e13ee05bd4fe2f901b3663d7e091002`  
**Evidence:** [WSL unit suite](../results/m3/unit-tests.txt), [controlled isolation summary](../results/m3/isolation_summary.csv), [validated A/B/C pilot](../results/m3/pilot_summary.csv). The student executed and validated the original raw artifacts locally. Published CSV rows were independently checked for run/request counts, policy labels, expected reuse, matching manifest hash, exact measured revision, success/error flags, timing consistency and cache ratios. The original raw metrics and workload manifests remain on the student's machine and were not independently fetched or re-executed by the documentation author.

## Objective and implementation

M3 extends M2 with authenticated tenant identities and trusted server-controlled cache policies while retaining the pinned M1 inference model, GPU and cache-block configuration. The gateway maps a bearer credential to an allow-listed tenant identity, verifies the declared tenant label, rejects missing/invalid credentials (401), impersonation (403), and unsupported client namespace/policy overrides (422). It constructs the upstream payload itself and does not pass the tenant credential to vLLM. Policy selection is trusted process configuration, not an inference request field.

| Policy | Prefix caching | Namespace | Intended reuse |
|---|---|---|---|
| A | Disabled at backend startup | No salt | No prior-request prefix reuse |
| B | Enabled | Unsalted global namespace | Same- and cross-tenant |
| C | Enabled | Stable tenant-specific HMAC-SHA256 salt | Same-tenant only |

For C, the server derives the salt from a private namespace secret, a domain/version identifier and the authenticated tenant ID. The same tenant and secret produce a stable salt; distinct tenants produce distinct namespaces. This is logical prefix-cache key separation, not physical GPU memory partitioning. A disables reuse of prior request prefixes, not all KV caching during decoding.

The backend runs on a Unix domain socket in an operator-owned 0700 directory rather than TCP port 8000. The gateway and metrics collector use the private socket; the gateway is loopback-only on port 8080. The managed runner launches a fresh backend and gateway per condition, checks mode, verifies backend API-key enforcement on /v1/models, and checks that no legacy backend occupies port 8000. All credentials and namespace secrets are generated privately and ignored by Git. This is local development isolation under a trusted operator; it is not production-grade multi-user security. A compromised gateway, same-OS-user process, administrator, shared-GPU resource contention or other timing channels may still undermine privacy.

## Validation summary

| Gate | Result | Evidence |
|---|---|---|
| WSL unit/regression suite | 25/25 passed, no skips | [unit-tests.txt](../results/m3/unit-tests.txt) |
| Controlled A/B/C isolation | 12/12 measured sequential GPU requests; all expected outcomes valid | [isolation_summary.csv](../results/m3/isolation_summary.csv) |
| Matched A/B/C performance pilot | 3/3 runs, 18/18 measured requests, no failures or backend abort/errors | [pilot_summary.csv](../results/m3/pilot_summary.csv) |
| Saved pilot validation | PASS: matched manifests, CSV schema, timing and raw cache-counter deltas | Student's WSL validator output and published export |

The initial implementation sandbox had 24 passing unit tests and one Unix-socket integration test skipped; the WSL rerun passed all 25. The Unix-socket unit test uses a mock HTTP backend and is not itself GPU cache evidence. The separate live experiment provides actual GPU evidence.

## Controlled isolation experiment

One independent fresh backend/gateway per policy. After separate warmup, two synthetic tenants send identical 830-token prompts sequentially. Two requests are sent per tenant in order (tenant 01 first, repeat; tenant 02 first, repeat). Each stage is attributed to exactly one completed measured request via before/after backend counter deltas, with no errors. The runner also checks rejection of missing/invalid credentials, identity mismatch, cache-salt override and policy override; rejected requests must not change backend counters.

| Stage | A cached tokens | B cached tokens | C cached tokens |
|---|---:|---:|---:|
| Tenant 01 first (cold) | 0 | 0 | 0 |
| Tenant 01 repeat | 0 | 768 | 768 |
| Tenant 02 first (identical prompt) | 0 | 768 | 0 |
| Tenant 02 repeat | 0 | 768 | 768 |

A's cache query denominator is zero, so its hit rate is undefined. A warm hit of 768/830 tokens equals 92.53% (12 complete 64-token blocks). B provides the global sharing positive control: tenant 02's first identical prompt reuses 768 tokens. Under C, this stage has zero cached tokens, while each tenant's own repeat reuses 768. This is evidence that the tested namespace isolation works while retaining local reuse.

### Observed client timings (ms)

| Stage | A TTFT / E2E | B TTFT / E2E | C TTFT / E2E |
|---|---:|---:|---:|
| Tenant 01 first | 70.874 / 196.560 | 148.615 / 310.028 | 161.017 / 324.480 |
| Tenant 01 repeat | 52.781 / 187.765 | 64.768 / 222.617 | 48.543 / 180.853 |
| Tenant 02 first | 50.445 / 175.638 | 49.933 / 168.621 | 81.978 / 211.837 |
| Tenant 02 repeat | 50.638 / 174.843 | 55.402 / 189.115 | 56.921 / 201.379 |

These are individual observations, not timing distributions or a measurement of attack success. Startup, runtime variability, scheduling and contention may affect latency independently of cache reuse.

## Matched A/B/C pilot

The pilot used the original WSL2/Ubuntu testbed, RTX 4060 Laptop GPU (8 GB), pinned Qwen/Qwen2.5-0.5B-Instruct model revision and recorded vLLM 0.35.0 environment. Configuration: 2 tenants, concurrency 2, 75% target common-prefix overlap (771 realized shared tokens), seed 42, 6 measured requests per policy, maximum 8 generated tokens, independent fresh backend and gateway per condition, separate warmup. All three policies share manifest SHA-256 `ded9df8ab54c7f95f358e90ea3355f2dae4843063db434b845abd445aef1b60a`. All rows record the same measured implementation commit.

| Metric | A | B | C |
|---|---:|---:|---:|
| Measured requests | 6 | 6 | 6 |
| Successful / failed | 6 / 0 | 6 / 0 | 6 / 0 |
| Backend completed / abort or error | 6 / 0 | 6 / 0 | 6 / 0 |
| Measured duration (s) | 0.711742 | 0.889085 | 0.721849 |
| Requests/s | 8.430 | 6.749 | 8.312 |
| Output tokens/s | 67.440 | 53.988 | 66.496 |
| Queried tokens | 0 | 6,150 | 6,150 |
| Cached tokens | 0 | 4,608 | 3,840 |
| Token cache hit rate | N/A | 74.93% | 62.44% |
| TTFT P50 (ms) | 74.214 | 71.019 | 76.713 |
| TTFT P95 (ms) | 102.563 | 187.190 | 93.353 |
| TTFT P99 (ms) | 107.120 | 191.258 | 95.434 |
| E2E latency P50 (ms) | 222.537 | 251.430 | 233.478 |
| E2E latency P95 (ms) | 254.584 | 368.973 | 261.036 |
| E2E latency P99 (ms) | 255.466 | 371.923 | 264.180 |

TTFT measures client dispatch to first nonempty content; end-to-end latency measures dispatch through stream completion. Throughput is measured over the run duration and is not saturation capacity. Hit rate is cached tokens divided by queried tokens using counter deltas, undefined when the denominator is zero.

C retains 3,840/4,608 = 83.33% of B's observed cached tokens in this pilot, a hit-rate difference of 12.49 percentage points. Aggregate hit counters do not identify which tenant's prior request produced a hit; use the sequential experiment for controlled attribution. C's median TTFT was slightly higher than B's, while C had lower median E2E latency and higher measured request throughput in this particular pilot. These mixed observations establish that all three policies run through the same authenticated framework; they are not sufficient to conclude that isolation is faster or slower. Only six requests per policy and one matched pilot repetition were executed, making tail metrics especially unstable.

## Limitations and subsequent evaluation

- The isolation check covers two tenants, one identical artificial prompt, one independent trial per policy and one local GPU. It validates logical cache reuse behavior in those conditions, not all workloads or complete privacy.
- The model is small, output lengths are short, and workload overlap/arrivals are synthetic. Shared resources can still create timing variation; production authentication, TLS, authorization and separate service identities require further hardening.
- The pilot is not a significance test and has no confidence intervals. Do not infer generalizable overhead or timing-channel distinguishability from individual timings or six-request percentiles.
- M2 used a different transport/authentication path (TCP and unauthenticated synthetic labels). The final evaluation re-ran A, B and C under the same authenticated environment. Do not pool the historical M2 and M3 runs as if all controls were identical.
- The [final experimental evaluation](m4-completion-report.md) completed the matched 36-run / 1,080-request performance matrix, repeated controlled isolation trials and matched timing experiment. Original raw CSVs, manifests, metrics, environment metadata and logs remain local.

## Reproduction and version control

See [M3 implementation guide](m3-implementation.md). Use the existing pinned virtual environment and cached model, generate local secrets once, then source the private environment in each new shell. Stop any previously manually launched gateway/backend and use new output directories; do not overwrite the original evidence.

```bash
source .venv/bin/activate
python -m unittest discover -s tests -v
# Only if credentials do not already exist: python -m scripts.create_m3_env
source .env.m3
python -m experiments.isolation_test --out results/raw/m3-isolation-rerun
python -m experiments.run_experiments --pilot --out results/raw/m3-pilot-rerun
python -m experiments.validate_results results/raw/m3-pilot-rerun --export results/m3/pilot_rerun_summary.csv
```

Preserve the existing `m1-backend` and `m2-baselines` tags. The measured M3 implementation and evidence commit are recorded above. The reviewed implementation and documentation are merged, with `m3-isolation` available as the historical snapshot. The measured data commit remains unchanged.
