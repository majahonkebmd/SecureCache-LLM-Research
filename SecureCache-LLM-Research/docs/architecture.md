# Inference backend architecture and smoke tests

> **Provenance note:** Historical milestone tags, commit hashes and private-archive checkout instructions below document the original experiment. The public repository is a clean snapshot, so those refs are not available here. Use the current README for a new reproducible run.

> Historical M1 backend verification. The completed prototype uses authenticated gateway requests and private Unix-socket transport; see the [final system design](m3-implementation.md).

## 1. Implementation Overview

SecureCache-LLM uses vLLM as its inference backend.
The backend exposes an OpenAI-compatible HTTP API
and runs locally within WSL2 Ubuntu.

The system supports configurable automatic prefix
caching and logical cache namespace isolation using
the cache_salt request field.

## 2. Experimental Environment

- Operating environment: WSL2 Ubuntu
- GPU: NVIDIA GeForce RTX 4060 Laptop GPU
- GPU memory: 8 GiB
- Compute capability: 8.9
- NVIDIA driver: 592.00
- Driver-reported CUDA version: 13.1
- PyTorch CUDA build: 13.2
- Python: 3.12.3
- PyTorch: 2.14.0+cu132
- vLLM: 0.35.0
- Transformers: 5.25.1
- Tokenizers: 0.23.3

GPU matrix multiplication was successfully verified
before launching the inference engine.

## 3. Model Configuration

- Model: Qwen/Qwen2.5-0.5B-Instruct
- Model revision: 7ae557604adf67be50417f59c2c2f167def9a775
- Tokenizer revision: same as model revision
- Tokenizer: Qwen2Tokenizer
- Vocabulary size: 151665
- Configured precision: float16
- Configured maximum sequence length: 4096
- Tensor parallel size: 1
- Random seed: 42

## 4. Backend Configuration

- Host: 127.0.0.1
- Port: 8000
- GPU memory utilization: 0.70
- Configured maximum concurrent sequences: 16
- Configured eager execution: enabled
- Prefix caching: configurable ON/OFF
- Prefix hashing algorithm: SHA-256

Observed runtime cache configuration:

- Cache block size: 64 tokens
- GPU cache blocks: 5696
- KV-cache capacity: 364544 tokens
- Estimated cache-capacity concurrency: 89.0

At M1, the backend was restricted to loopback access. The final system replaced this backend TCP listener with a private Unix domain socket.

## 5. Namespace Isolation

The cache_salt request field provides logical
separation of prefix-cache keys.

Three cache-sharing scenarios were verified:

1. Global namespace without a salt.
2. Isolated namespace A.
3. Isolated namespace B.

Requests with the same salt can reuse matching
prefix blocks. Requests with different salts did
not reuse each other's prefix blocks in the
controlled smoke test.

This is logical cache isolation, not physical
GPU memory partitioning.

## 6. Smoke Test Methodology

The model was warmed up before measured requests.

The controlled workload used synthetic text and
identical prompts across namespace conditions.

The generation limit was eight tokens, and the
temperature was set to zero.

Cache reuse was verified using before-and-after
differences in the following Prometheus counters:

- vllm:prefix_cache_queries_total
- vllm:prefix_cache_hits_total

The runtime caching configuration was verified
using vllm:cache_config_info.

## 7. Experimental Results

### Caching Enabled

| Test | TTFT (ms) | Queried | Cached | Result |
|---|---:|---:|---:|---|
| Global cold | 55.042 | 955 | 0 | PASS |
| Global warm | 47.781 | 955 | 896 | PASS |
| Namespace A cold | 44.106 | 955 | 0 | PASS |
| Namespace A warm | 47.830 | 955 | 896 | PASS |
| Namespace B cold | 47.359 | 955 | 0 | PASS |
| Namespace B warm | 44.722 | 955 | 896 | PASS |

### Caching Disabled

| Test | TTFT (ms) | Latency (ms) | Cached | Result |
|---|---:|---:|---:|---|
| First request | 198.568 | 321.484 | 0 | PASS |
| Repeated request | 54.953 | 181.139 | 0 | PASS |

All eight smoke tests passed.

## 8. Findings

The warm requests reused 896 out of 955 queried
tokens, corresponding to a cache hit rate of 93.82%.

This is consistent with the reuse of fourteen
complete 64-token cache blocks.

Different namespace salts prevented cross-namespace
prefix reuse in the tested scenarios while
preserving same-namespace reuse.

Latency improvements were not consistent across
all requests. Consequently, cache-hit counters
were used as the primary evidence of cache reuse.

## 9. Implementation Issues and Deviations

- Windows CRLF line endings initially prevented
  execution of the Bash launch script.
- Line endings were converted to Linux LF.
- FlashInfer reported unavailable optional kernels,
  but model inference successfully completed.
- The driver-reported CUDA version differs from
  the PyTorch CUDA build version. GPU computation
  and inference nevertheless succeeded.
- The observed cache block size was 64 tokens.
- Connection errors occurred when the backend
  was stopped. Restarting it resolved the issue.

## 10. Limitations

These experiments are functional smoke tests,
not statistically representative benchmarks.

The results do not establish comprehensive
tenant security or protection against every
possible shared-resource side channel.

The subsequent [authenticated gateway](m3-implementation.md) assigns namespace salts and rejects unauthorized overrides. The later [matched evaluation](m4-completion-report.md) quantifies the privacy–performance trade-off. These historical smoke tests remain separate from that final evaluation.

## 11. Reproducibility

Use the historical `m1-backend` tag in a separate checkout for these TCP-based smoke tests. The current launch script uses a private Unix socket.

Launch with caching enabled:

    bash server/launch.sh on

Execute the smoke test:

    python experiments/smoke_test.py --mode on

Launch with caching disabled:

    bash server/launch.sh off

Execute the baseline test:

    python experiments/smoke_test.py --mode off

Experimental evidence:

- results/environment/
- results/smoke/on_e548ee054d17/
- results/smoke/off_8c57d0278952/
- results/smoke/initial-metrics.txt

## 12. References

- vLLM 0.35.0 Engine Arguments:
  https://docs.vllm.ai/en/v0.35.0/configuration/engine_args/

- vLLM 0.35.0 Server Arguments:
  https://docs.vllm.ai/en/v0.35.0/configuration/serve_args/

- vLLM 0.35.0 Automatic Prefix Caching:
  https://docs.vllm.ai/en/v0.35.0/design/prefix_caching/

- vLLM 0.35.0 Production Metrics:
  https://docs.vllm.ai/en/v0.35.0/usage/metrics/

- vLLM 0.35.0 Security:
  https://docs.vllm.ai/en/v0.35.0/usage/security/
