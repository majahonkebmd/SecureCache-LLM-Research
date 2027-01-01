# SecureCache-LLM

**Measuring the privacy–performance trade-off of prefix-cache isolation in multi-tenant LLM serving.**

SecureCache-LLM is a completed distributed-systems research prototype that evaluates how shared prefix caching affects inference performance and cross-tenant cache reuse. It combines an authenticated streaming gateway, a local vLLM backend, reproducible synthetic workloads and automated experimental validation.

[Final research report (PDF)](docs/final_report.pdf) · [Experimental methodology and results](docs/m4-completion-report.md) · [Reproduce the analysis](#reproduce-the-results) · [MIT license](LICENSE)

## Key findings

The final evaluation covered **84 independent backend runs and 1,824 successful measured requests**, including the timing pilot. Under tenant-specific isolation, the second tenant's first identical request never reused the first tenant's cached prefix in ten controlled trials, while same-tenant repeat reuse was preserved.

| Metric | A — Disabled | B — Shared | C — Isolated |
|---|---:|---:|---:|
| Mean run-level P50 TTFT (ms) | 67.743 | 63.035 | 65.639 |
| Mean run-level P50 end-to-end latency (ms) | 232.277 | 214.476 | 222.679 |
| Mean requests/s | 8.152 | 8.241 | 8.189 |
| Aggregate cache hit rate | N/A | 84.65% | 79.67% |
| Cross-tenant reuse on first identical request | 0/10 | 10/10 | 0/10 |
| Mean within-run timing AUC (negative TTFT) | 0.489 | 0.404 | 0.458 |

Performance metrics are descriptive aggregates from 36 matched performance runs; the reuse counts come from a separate controlled isolation test. Policy A's hit rate is undefined because prefix-cache queries are disabled. C retained **94.12% of B's aggregate cached-token reuse** with mean run-level P50 TTFT 2.604 ms higher than B. The timing evaluation did not establish the expected faster-matched signal, even under global sharing.

![Isolation and performance trade-off](results/m4/figures/05_isolation_performance_tradeoff.svg)

## System design

```text
Synthetic workload / independent tenant clients
    → Authenticated FastAPI streaming gateway
    → Trusted policy selection and tenant namespace derivation
    → vLLM inference backend through a private Unix domain socket
    → Streamed responses and operator-side metrics
    → Request logs, validated summaries and analysis
```

| Policy | Automatic prefix caching | Cache scope |
|---|---|---|
| A | Disabled | No prior-request prefix reuse |
| B | Enabled | Global, including cross-tenant reuse |
| C | Enabled | Tenant-specific namespace derived by the server |

The gateway authenticates allow-listed synthetic tenants, rejects identity spoofing and client-selected cache-policy overrides, and constructs trusted upstream requests. Policy C derives a stable HMAC-SHA256 cache salt from the authenticated tenant identity and a private namespace secret. Secrets are generated locally, never supplied by the client. Policy A disables automatic prefix reuse, not KV caching during generation.

## Experimental design

| Evaluation | Runs | Measured requests |
|---|---:|---:|
| Matched A/B/C performance matrix | 36 | 1,080 |
| Controlled isolation | 30 | 120 |
| Matched timing pilot | 3 | 24 |
| Full matched timing evaluation | 15 | 600 |
| **Total** | **84** | **1,824** |

The performance matrix varies tenant count (2 and 8), target shared-prefix overlap (0% and 75%) and three repetitions. Matched workloads use consistent model and scheduling settings, separate warm-up, and fresh backend processes. The full timing analysis contains 300 synthetic matched/unmatched probe observations; the timing pilot is excluded from its statistics.

## Repository layout

| Location | Purpose |
|---|---|
| [gateway/](gateway/) | Tenant authentication, streaming, cache-policy management and private backend transport |
| [server/](server/) | vLLM launch and model configuration |
| [clients/](clients/) and [workloads/](workloads/) | Independent clients and deterministic synthetic workload generation |
| [configs/](configs/) | Tenant labels and experiment settings |
| [experiments/](experiments/) | Performance, controlled isolation, matched timing and saved-result validation |
| [monitoring/](monitoring/) | Request logging and backend metric collection |
| [tests/](tests/) | GPU-independent regression and policy checks |
| [analysis/](analysis/) | Reproducible analysis and figure generation |
| [results/](results/) | Published experimental summaries, figures and environment evidence |
| [docs/](docs/) | Technical documentation and final report |

## Reproduce the results

### Run the GPU-independent tests

From the repository root, on Python 3.12 (Linux or WSL recommended):

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-test.txt
python -m unittest discover -s tests -v
```

These tests use mock backends and synthetic tokenizers; they do not require GPU hardware or model weights. The private Unix-socket integration test may be skipped in restricted execution environments. This does not validate live GPU cache behaviour.


### Analyze the published results (no GPU required)

From the repository root, use a Python environment with NumPy, pandas and Matplotlib:

```bash
python -m venv .venv-analysis
source .venv-analysis/bin/activate
python -m pip install numpy pandas "matplotlib>=3.7"
python analysis/analyze_m4.py --input results/m4 --out results/m4/analysis
```

This regenerates descriptive tables and charts from the CSVs, without making inference requests or accessing the original raw evidence.

### Run the experiments on a compatible GPU

The reference environment is WSL2 Ubuntu, Python 3.12.3, NVIDIA RTX 4060 Laptop GPU (8 GiB), vLLM 0.35.0, and the pinned Qwen2.5-0.5B-Instruct model revision in [server/server_config.yaml](server/server_config.yaml). Use [requirements.txt](requirements.txt) for the dependency list, [requirements.lock.txt](requirements.lock.txt) for the recorded package versions, and [environment evidence](results/environment/) for CUDA and hardware details. GPU-compatible vLLM/PyTorch installation is platform-specific; the lock records the tested environment rather than guaranteeing a portable installation.

With the compatible environment installed and the model accessible, stop any manually running gateway/backend before launching the experiments:

```bash
source .venv/bin/activate
python -m unittest discover -s tests -v
# First setup only; creates an ignored, private .env.m3 file:
python -m scripts.create_m3_env
source .env.m3

# Inspect the matrix without starting inference.
python -m experiments.run_experiments --plan

# Run the full matched performance, isolation and timing evaluations.
python -m experiments.run_experiments --out results/raw/performance-rerun
python -m experiments.validate_results results/raw/performance-rerun --export results/raw/performance-rerun-summary.csv
python -m experiments.isolation_test --repetitions 10 --out results/raw/isolation-rerun
python -m experiments.timing_evaluation --repetitions 5 --pairs 10 --out results/raw/timing-rerun
python -m experiments.timing_evaluation --audit results/raw/timing-rerun --export results/raw/timing-rerun-summary.csv
```

Use new output directories on each run; never overwrite original evidence or an existing secret file. Measured timings will vary across runs and hardware. The [full evaluation guide](docs/m4-completion-report.md#7-reproduction) documents the experimental controls and evidence provenance.

## Research artifacts

- [Final report](docs/final_report.pdf): related work, system design, methodology, results, limitations and references.
- [Performance summary](results/m4/performance_summary.csv), [controlled isolation summary](results/m4/isolation_summary.csv), and [timing summary](results/m4/timing_summary.csv).
- [Evaluation figures](results/m4/figures/) and [analysis script](analysis/analyze_m4.py).
- Historical documentation: [backend smoke tests](docs/architecture.md), [A/B baseline](docs/m2-completion-report.md), and [authenticated isolation](docs/m3-completion-report.md).
- Original milestone names and measured commit identifiers in the historical documentation are retained for experimental provenance. They refer to the private development archive and are not part of this clean public snapshot.

The published CSVs are validated summaries of experiments run on the original WSL GPU; the full request logs, manifests and raw metrics from the final evaluation remain local. Earlier TCP/unauthenticated baseline measurements are reported separately and must not be pooled with the authenticated final evaluation. The historical environment snapshots omit incidental wall-clock headers and machine-local paths; measured metrics and configuration values are unchanged.

## Scope and limitations

SecureCache-LLM is a local research testbed, not a production security product. Logical cache namespaces prevent the observed cross-tenant prefix reuse under the tested conditions; they do not physically partition GPU memory, prove complete privacy or eliminate every shared-resource side channel. Results are descriptive and limited to a small model, one local GPU and synthetic workloads. Keep both gateway and backend restricted to the trusted local environment, and protect credentials and original raw evidence.

## License and citation

The original software source is available under the [MIT License](LICENSE). Third-party models and dependencies have their own licenses. The research report and experimental artifacts are included for reference and reproducibility; please cite the author and report when using the findings. See [CITATION.cff](CITATION.cff) and [SECURITY.md](SECURITY.md).

Developed as a Distributed Systems (CSIE52400) research project at National Dong Hwa University.
