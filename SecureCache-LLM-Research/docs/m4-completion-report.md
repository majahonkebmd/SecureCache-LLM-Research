# M4 completion report — experimental evaluation

> **Provenance note:** Historical milestone tags, commit hashes and private-archive checkout instructions below document the original experiment. The public repository is a clean snapshot, so those refs are not available here. Use the current README for a new reproducible run.

**Project:** SecureCache-LLM · Distributed Systems (CSIE52400)  
**Verification:** All experimental validation gates passed. The published evaluation is consolidated in the [final research report](final_report.pdf).

## 1. Research questions and methodology

We evaluate secure prefix-cache sharing on the existing WSL2 local GPU testbed (RTX 4060 Laptop GPU, 8 GB; pinned Qwen/Qwen2.5-0.5B-Instruct, vLLM environment from M1/M3). The M4 performance runner uses the same authenticated FastAPI gateway, private Unix socket to vLLM, model revision, cache block size (64 tokens), 8-output-token limit and configuration across all three policies. The three policies are A (automatic prefix caching disabled), B (global shared prefix cache), and C (server-derived tenant-specific namespace). Prefix caching disabled is distinct from disabling autoregressive KV caching during generation.

RQ1: How much performance benefit does shared caching provide? RQ2: What cost does tenant isolation introduce? RQ3: Does isolation prevent observed cross-tenant prefix reuse, and does TTFT distinguish the controlled matching condition? RQ4: How do tenant count and shared-prefix overlap influence these effects?

### Experiment designs

| Experiment | Independent backend runs | Measured requests |
|---|---:|---:|
| Matched performance (3 policies × 2 tenant counts × 2 overlaps × 3 repetitions) | 36 | 1,080 |
| Controlled sequential isolation (3 policies × 10 repetitions × 4 requests) | 30 | 120 |
| Matched timing pilot (3 policies × 1 repetition × 2 control pairs × 4 requests) | 3 | 24 |
| Full matched timing evaluation (3 policies × 5 repetitions × 10 control pairs × 4 requests) | 15 | 600 |
| **Total** | **84** | **1,824** |

All measured requests passed their respective gates. The full timing evaluation includes 300 probe observations (100 per policy, 50 matched and 50 unmatched); the other 300 requests prime the synthetic cache. Warm-ups and rejected authentication checks are excluded from the measured counts. The 24-request pilot is excluded from full timing statistics.

Performance settings: tenant counts 2/8; target shared-prefix overlap 0%/75%; 30 measured requests per run; seeds 42, 43, 44; 8 requests/s configured Poisson arrivals, concurrency 2/8. Identical manifests are replayed across policies, with a fresh backend and gateway per run, separate warm-up and rotating A/B/C execution order. Actual prefix overlap includes chat template tokens. Do not combine M2 baseline timings with M4: M2 used a different TCP/unauthenticated path.

Timing experiment: two trusted synthetic tenants; each pair contains one matched and one unmatched case. Primer and probe have the same token count (854 or 855, depending on repeat). Unique initial cache blocks prevent incidental reuse across different synthetic prompts, and matched/unmatched order is balanced and randomized. Backend counters establish the expected cache behavior of each request. The recorded score was defined in advance as negative TTFT; AUC above 0.5 indicates faster matched probes, not necessarily attack success against a real service. No private prompts or external targets were used.

## 2. Validation and evidence provenance

- WSL regression suite: 25/25 existing tests passed before M4 performance evaluation. Four additional timing-module tests passed in the development sandbox with a synthetic tokenizer; a new combined WSL test transcript was not supplied.
- Full performance independent raw-artifact audit returned: PASS: 36 runs, 1080 requests, matched manifests, CSV schema, timing and raw cache counter deltas verified.
- Repeated sequential isolation runner returned: PASS: 120 measured sequential requests across A/B/C.
- Timing pilot and full experiment passed; the full saved-artifacts audit returned: PASS: 600 measured requests; 300 timing probes.
- The student executed the live GPU experiments and raw-artifact audits on WSL. The three small exported CSVs were supplied for independent summary-level consistency checks and descriptive analysis. Original raw manifests, per-request timing rows, metrics and logs remain local; they were not fetched or re-run remotely. Preserve them with their environment and commit metadata.
- Performance measured commit: `5f2ee62e131e781798e2e744dfdb43f16bc1615c` (recorded in every performance CSV row). The timing implementation and test additions were published at `4800c925cb410fd1c204a290e6e0eec567e09c85` and `0604cf32e8db75d2b426c1ce48e99dd8fc4dd624`. The precise timing and repeated-isolation execution commits are recorded in their local environment.json files; those files were not supplied for independent verification.

Published evidence:
- [Performance summary](../results/m4/performance_summary.csv)
- [Repeated isolation summary](../results/m4/isolation_summary.csv)
- [Full timing summary](../results/m4/timing_summary.csv)
- [Timing evaluation runner](../experiments/timing_evaluation.py)
- [Reproducible analysis](../analysis/analyze_m4.py)
- [Figures](../results/m4/figures/)

## 3. Performance evaluation (RQ1, RQ2, RQ4)

The following statistics are arithmetic means of the 12 per-run metrics per policy, except the cache hit rate, which is the ratio of total cached tokens to total queried tokens (undefined for A). They are not pooled request-level quantiles. Throughput is measured over each workload's run duration and is not maximum saturated capacity.

| Metric | A disabled | B shared | C isolated |
|---|---:|---:|---:|
| Successful requests | 360/360 | 360/360 | 360/360 |
| P50 TTFT (ms) | 67.743 | 63.035 | 65.639 |
| P95 TTFT (ms) | 116.923 | 89.538 | 99.980 |
| P99 TTFT (ms) | 139.424 | 101.006 | 115.155 |
| P50 end-to-end latency (ms) | 232.277 | 214.476 | 222.679 |
| P95 end-to-end latency (ms) | 302.337 | 261.381 | 272.854 |
| P99 end-to-end latency (ms) | 317.704 | 271.657 | 285.721 |
| Requests/s | 8.152 | 8.241 | 8.189 |
| Output tokens/s | 65.218 | 65.927 | 65.514 |
| Queried tokens | 0 | 370,080 | 370,080 |
| Cached tokens | 0 | 313,280 | 294,848 |
| Aggregate cache hit rate | N/A | 84.65% | 79.67% |

Policy B had the lowest overall mean TTFT and end-to-end latency. C retained 94.12% of B's aggregate cached tokens while reducing the overall mean P50 TTFT by 3.11% relative to A. Relative to B, C's ratio of overall mean P50 TTFT was 4.13% higher; mean throughput was 0.63% lower. For the 12 matched scenario/seed pairs, the **mean of pairwise relative differences** was +4.68% P50 TTFT, +14.85% P95 TTFT, +18.64% P99 TTFT, +4.11% P50 end-to-end latency and -0.56% requests/s. These are different estimands from ratios of overall means. The paired absolute P50 TTFT difference averaged +2.604 ms (sample SD 7.439 ms); C was faster than B in 5/12 runs. Inference about statistical significance is not warranted from these descriptive observations.

![Performance by workload, mean and sample SD](../results/m4/figures/01_performance_by_workload.svg)

| Tenants | Target overlap | B hit rate | C hit rate | Reduction in cached tokens from B to C |
|---:|---:|---:|---:|---:|
| 2 | 0% | 91.87% | 91.87% | 0% |
| 2 | 75% | 89.91% | 87.41% | 2.78% |
| 8 | 0% | 70.70% | 70.70% | 0% |
| 8 | 75% | 86.17% | 68.68% | 20.29% |

The largest reuse cost was eight tenants with 75% target overlap; no loss was observed in the 0% overlap scenarios. Aggregate counter hits cannot identify the originating tenant on their own.

![Cache hit rate](../results/m4/figures/02_cache_hit_rate.svg)

## 4. Controlled isolation (RQ3)

Each of the following observations occurred consistently across all ten independent trials per policy (830 input tokens; 768 reused tokens represent 12 complete cache blocks).

| Stage | A cached tokens | B cached tokens | C cached tokens |
|---|---:|---:|---:|
| Tenant 01 first | 0 | 0 | 0 |
| Tenant 01 repeat | 0 | 768 | 768 |
| Tenant 02 first identical request | 0 | 768 | 0 |
| Tenant 02 repeat | 0 | 768 | 768 |

Positive cross-tenant reuse on tenant 02's first request occurred in 10/10 B trials and 0/10 C trials; both tenants' same-tenant repeat requests reused 768 tokens under C (20/20). This is direct evidence of logical isolation under the tested synthetic conditions.

![Controlled cache reuse](../results/m4/figures/03_controlled_isolation.svg)

## 5. Timing distinguishability (RQ3)

| Metric | A | B | C |
|---|---:|---:|---:|
| Mean within-run AUC (negative TTFT score) | 0.489 | 0.404 | 0.458 |
| Sample SD across runs | 0.117 | 0.085 | 0.068 |
| Range | 0.340–0.640 | 0.330–0.500 | 0.400–0.570 |
| Median of per-run paired median differences (unmatched minus matched, ms) | -0.141 | -1.260 | -0.337 |

The pre-specified faster-matched direction was not supported even under global sharing, despite expected cache-counter reuse. AUC below 0.5 may indicate a reverse association: retrospectively reversing the score yields mean AUC of 0.596 for B and 0.542 for C. These are exploratory descriptions, not held-out attack classification scores. The matched timing test is limited to one relatively small model, five runs per policy and local synthetic idle conditions. TTFT alone did not establish a reliable timing channel in the tested direction, and the results do not establish absence of leakage. The provided timing CSV contains run-level statistics, not individual probe times; no request-level ROC curve, classifier threshold accuracy or attack-success rate is claimed.

![Timing results across repetitions](../results/m4/figures/04_timing_distinguishability.svg)

## 6. Privacy–performance trade-off

The controlled cross-tenant reuse observation and aggregate performance measurements answer different questions. The main trade-off figure links them without treating cache-hit counters as attack success probability.

![Isolation and performance trade-off](../results/m4/figures/05_isolation_performance_tradeoff.svg)

In the measured workloads, logical per-tenant isolation blocked observed cross-tenant reuse while retaining 94.12% of shared cached-token reuse, with a mean P50 TTFT 2.604 ms higher than B. The cost varied with tenant count and prefix overlap. The timing evidence is inconclusive about the expected side channel; as discussed in the final report.

Limitations: one local GPU, small model, short outputs, synthetic request arrivals, three independent performance repetitions per scenario, five within-run timing repetitions, no production adversary or load sweep for matched timing, logical cache namespaces rather than physical memory partitioning. Shared scheduler/GPU resources may retain additional timing signals. Gateway authentication is for a trusted local research deployment. No claim is made about production-grade security, complete privacy, or generalizable statistical significance.

## 7. Reproduction

Run on the existing pinned WSL environment with all manually launched services stopped. Source the private local environment without committing secrets. Never overwrite existing results folders.

```bash
source .venv/bin/activate
source .env.m3
python -m unittest discover -s tests -v
python -m experiments.run_experiments --plan
python -m experiments.run_experiments --out results/raw/m4-performance-rerun
python -m experiments.validate_results results/raw/m4-performance-rerun --export results/m4-rerun/performance_summary.csv
python -m experiments.isolation_test --repetitions 10 --out results/raw/m4-isolation-rerun
cp results/raw/m4-isolation-rerun/summary.csv results/m4-rerun/isolation_summary.csv
python -m experiments.timing_evaluation --repetitions 5 --pairs 10 --out results/raw/m4-timing-rerun
python -m experiments.timing_evaluation --audit results/raw/m4-timing-rerun --export results/m4-rerun/timing_summary.csv
```

Reproduce figures and summary tables directly from published CSVs (requires pandas, numpy, matplotlib >= 3.7):

```bash
python analysis/analyze_m4.py --input results/m4 --out results/m4/analysis
```

Use the measured revision for exact performance replays and retain local raw artifacts and metadata for every rerun. New timings are not expected to be byte-identical. The historical `m4-evaluation` tag preserves the published evaluation. The final research report consolidates the literature review, results, limitations and reproducibility instructions.
