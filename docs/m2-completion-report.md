# M2 completion report — reproducible A/B baselines

> **Provenance note:** Historical milestone tags, commit hashes and private-archive checkout instructions below document the original experiment. The public repository is a clean snapshot, so those refs are not available here. Use the current README for a new reproducible run.

**Status:** Technical gate passed; original results and implementation merged in the original private development archive (PR #1).  
**Measured implementation commit:** `bcf40bd19654e6725870292e5776ace37750438d`  
**Data source:** Locally executed WSL GPU experiments and the student's successful `experiments.validate_results` terminal outputs; validated summary CSVs are retained in [results/m2](../results/m2/). No live GPU run was independently repeated by the documentation author. After PR #1 merged, the uploaded summary CSV rows were independently rechecked for counts, policy labels, exact tested commit, success/error flags, cache ratios and matched manifest hashes (one pilot pair and twelve baseline pairs). Raw snapshots and full manifests remain on the student's machine; the student-side validator is the evidence for raw-data consistency.

## Purpose and implementation

M2 extends the verified M1 vLLM backend with an asynchronous FastAPI streaming gateway, a standalone tenant client, a deterministic synthetic workload generator, a bounded-concurrency client, request-level CSV logging, Prometheus counter delta collection, a fresh-backend experiment runner and a separate saved-results validator. The server/model configuration from M1 is unchanged. The gateway and backend are loopback-only; tenant labels are not authenticated identities yet. M2 establishes baseline A (automatic prefix caching disabled at server startup) and baseline B (global prefix caching enabled, no tenant salts); it does not implement or prove tenant isolation.

## Live verification

- Gateway health returned HTTP 200 and the expected Qwen2.5-0.5B-Instruct model.
- Tenant-01 and tenant-02 produced streamed outputs and real token usage (34 prompt tokens and 8 generated tokens for each demonstration request). Two independent concurrent client processes completed successfully. Console output interleaving was not evidence of model-response mixing.
- The real tokenizer produced 30 requests for 2 tenants at 75% target overlap. Realized shared prefix: 771 tokens; at 64 tokens/block this permits 12 complete shared prefix blocks.
- GPU-independent implementation tests passed before publication (11/11). These tests complement, rather than replace, the GPU validation.

## Experimental design and controls

| Parameter | Value |
|---|---|
| Model | Qwen/Qwen2.5-0.5B-Instruct, pinned M1 revision |
| GPU and environment | Recorded M1 WSL2/Ubuntu setup, RTX 4060 Laptop GPU (8 GB), vLLM 0.35.0 |
| Context limit / cache block size | 4,096 / 64 tokens |
| Policies | A: no automatic prefix caching; B: global prefix caching |
| Tenant counts / concurrency limits | 2 and 8 |
| Target common-prefix overlap | 0%, 75% |
| Realized common-prefix length | 9 tokens at 0%; 771 tokens at 75% |
| Target input / maximum generated tokens | 1,024 / 8 |
| Arrival schedule | Seeded Poisson, configured rate 8 requests/s |
| Repeated baseline | 30 measured requests/run; 3 repetitions (seeds 42, 43, 44); 24 runs total |
| Pilot | 2 tenants, 75% overlap, 6 measured requests per policy; 2 runs |
| Controls | Fresh backend per independent run, separate warm-up, matched A/B manifest and seed, alternating policy order, same gateway/model/settings |

The workload generator records actual chat-template token lengths and accounts for complete cache blocks. Each run has its own request CSV, run summary, configuration, manifest, before/after raw Prometheus snapshots and environment metadata. The audit validates request counts, matched manifest hashes, token counts, timing, cache configuration, cache-counter deltas, and the recorded CSV/JSON summaries. Raw evidence remains local and must be backed up, including logs and manifests; the checked-in CSVs are the small validated summaries.

## A/B pilot

| Metric | A | B |
|---|---:|---:|
| Runs passed | 1/1 | 1/1 |
| Measured requests successful | 6/6 | 6/6 |
| Cached / queried tokens | 0 / 0 | 4,608 / 6,150 |
| Token cache hit rate | N/A | 74.93% |
| TTFT P50 / P95 / P99 (ms) | 69.145 / 166.676 / 174.918 | 77.133 / 158.578 / 160.719 |
| End-to-end latency P50 / P95 / P99 (ms) | 210.560 / 313.142 / 314.250 | 241.252 / 321.507 / 322.692 |

The student's validator reported PASS for 2 runs and 12 measured requests. The pilot confirms functionality and controlled evidence; it is too small for a performance conclusion.

## Repeated baseline results

The student's validator reported PASS for all 24 runs and 720 measured requests, with matched manifests, consistent CSV schema, timing and raw cache counter deltas. All 360 requests per policy succeeded; no backend abort/error was recorded. This excludes the 12 separate pilot requests and model warm-up requests.

| Metric | A | B | Relative B vs A |
|---|---:|---:|---:|
| Successful requests | 360/360 | 360/360 | — |
| Cached tokens | 0 | 313,280 | — |
| Queried tokens | 0 | 370,080 | — |
| Token cache hit rate | N/A | 84.65% | — |
| TTFT P50 (ms) | 62.95 | 58.90 | 6.42% lower |
| TTFT P95 (ms) | 115.37 | 101.46 | 12.05% lower |
| TTFT P99 (ms) | 143.55 | 127.78 | 10.99% lower |
| E2E latency P50 (ms) | 210.62 | 197.58 | 6.19% lower |
| E2E latency P95 (ms) | 282.74 | 254.34 | 10.04% lower |
| E2E latency P99 (ms) | 301.79 | 275.19 | 8.81% lower |
| Request throughput (req/s) | 8.208 | 8.402 | 2.37% higher |

The percentile values are equally weighted arithmetic means of the 12 per-run percentiles for each policy (three repeats per configuration), not percentiles pooled over request-level observations. Throughput values are arithmetic means of measured per-run rates at the configured arrival workload, not saturation throughput. Relative changes use unrounded group means. The B token cache rate is the ratio of summed hits to summed queried tokens, 313,280 / 370,080 = 84.65197%. The A denominator is zero, so its hit rate is undefined (not 0%).

### Breakdown by workload

| Tenants | Target overlap | B cached / queried tokens (3 runs) | B hit rate | A / B mean run-P50 TTFT (ms) | A / B mean run-P50 latency (ms) |
|---:|---:|---:|---:|---:|---:|
| 2 | 0% | 85,248 / 92,790 | 91.87% | 64.59 / 59.80 | 219.19 / 199.03 |
| 2 | 75% | 82,944 / 92,250 | 89.91% | 62.06 / 59.15 | 205.84 / 194.34 |
| 8 | 0% | 65,600 / 92,790 | 70.70% | 62.96 / 56.84 | 212.68 / 193.51 |
| 8 | 75% | 79,488 / 92,250 | 86.17% | 62.18 / 59.83 | 204.78 / 203.44 |

A high global cache hit rate at 0% cross-tenant overlap is expected because each tenant repeats its own private document prefix. At 8 tenants, 75% target overlap is associated with a 15.47 percentage-point higher hit rate than 0%. At 2 tenants, the 75% overlap hit rate is slightly lower than the 0% rate: do not assume increasing shared overlap always raises overall hit rate; actual realized token lengths, full-block eligibility and scheduling differ by workload. Aggregate global-cache performance improves under these tested configurations, but individual repetitions can regress.

## Limitations and subsequent evaluation

This is a single-GPU testbed using a small pretrained model and artificial prompts, with only three matched repetitions per workload configuration and eight output tokens per request. The results do not constitute a statistically significant or generalizable performance guarantee; no confidence intervals or hypothesis tests were performed. Actual per-request pooled quantiles should be calculated from the locally retained request CSVs during the final evaluation if required. Hits are aggregate prompt-token reuse and cannot distinguish same-tenant and cross-tenant hits on their own. The baseline does not yet measure security protection or timing-channel distinguishability.

The subsequent [authenticated isolation implementation](m3-implementation.md) introduced trusted tenant identities, server-selected cache namespaces and Condition C (per-tenant isolation). The [final evaluation](m4-completion-report.md) compared all three policies under matched controls. Do not expose the M2 gateway/backend to untrusted users.

## Version control and publication

- M1 tag: `m1-backend` (preserved).
- Tested M2 implementation commit: `bcf40bd19654e6725870292e5776ace37750438d`.
- Validated CSV publication merged in PR #1, commit `954f2fa894945be5e3261d942d56e9abba91f0e9`.
- M2 tag: `m2-baselines` (published historical baseline).

## Reproduction

Use a separate historical checkout at `m2-baselines`. With that revision's gateway running on loopback and manual backend stopped, use distinct unused output folders for reruns:

```bash
python -m experiments.run_experiments --pilot --out results/raw/m2-pilot-rerun
python -m experiments.validate_results results/raw/m2-pilot-rerun --export results/m2/pilot_rerun_summary.csv
python -m experiments.run_experiments --out results/raw/m2-baseline-rerun
python -m experiments.validate_results results/raw/m2-baseline-rerun --export results/m2/baseline_rerun_summary.csv
```

The original measured implementation revision is retained in each exported row, and the M1 tag remains unchanged.
