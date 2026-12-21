# Model Catalog (production inference hosts)

The model registry role ships a **curated, advisory catalog** of candidate
models, quantizations, and tensor-parallel sizes for the dual-Intel Arc Pro B65
hosts. It is **not desired state**: `model_registry_models` remains empty on
production (`features.model_registry: false`) until a reviewed change pins a
model to an exact revision with per-artifact SHA256 hashes (downloads are
sha256-enforced). The catalog is the reviewed starting point for that pinning.
The live production model and route truth is the authoritative specification
`spec/aihost-system.spec.yml` (also covering the MS-S1 HRX Loom peer).

Source of truth: `roles/model_registry/files/model-catalog.yml`, validated at
runtime by `roles/model_registry/tasks/catalog.yml` and by
`tests/test_model_registry_contract.py`.

## Per-device sizing rule

The two B65 cards form a **multi-device memory pool** (2 × 32 GiB independent
buffers), not a single transparent 64 GiB device. Every catalog variant must
fit its per-device share plus a reserve (default 6 GiB for KV cache and
runtime/scheduler overhead) inside **one** card's 32 GiB pool:

```
size_gib / recommended_tensor_parallel + model_catalog_kv_cache_reserve_gib
    <= model_catalog_per_device_vram_gib
```

## Active Production Serving Models

The authoritative machine-readable list, including exact artifact digests, routes, aliases, concurrency envelopes, and qualification evidence, is [`spec/aihost-system.spec.yml`](../spec/aihost-system.spec.yml) (rendered at [`docs/system-spec.md`](system-spec.md)). Current active production serving (per `spec/aihost-system.spec.yml`):

| Host / Pool | Worker | Model Identifier | Engine | Quantization | Target | Endpoint | Context / Concurrency / Reasoning | Notes |
|---|---|---|---|---|---|---|---|---|
| **ai-5820-01 / ornith15** | `b0-live-ornith15-gpu0` | `Ornith-1.5-35B-Q4_K_M` | llama.cpp SYCL | Q4_K_M | GPU 0 | `127.0.0.1:8002` | 65536 context / 1 slot / concurrency 1 / reasoning 4096 | Source `ornith-ai/Ornith-1.5-35B-A3B-GGUF` rev `12393612…`; artifact `sha256:42739874…`; aliases `engineering/ornith15`, `engineering/fast`; `engineering/auto` default pool; `output_contract_compliance` verified fail |
| **ai-5820-01 / deep** | `b0-live-strata-deep-worker` | `qwen3.8-flash-next-coder-iq1_m` | Strata | IQ1_M | GPU 1 | `127.0.0.1:8001` | 65536 / 1 / 4096 | Artifact `sha256:93558718…`; aliases `engineering/deep`, `engineering/reason` |
| **ai-ms-s1-max-01 / loom** | `ms-s1-hrx-loom-qwen4` (5820 peer `ms-s1-hrx-loom-qwen4-peer`) | `Qwen/Qwen4-35B-A3B` | HRX Loom | Q4_K_M + BF16 mmproj + Q8_0 MTP | MS-S1 integrated GPU | `https://10.0.8.6:8443` (local `127.0.0.1:18080`) | 131072 served (1048576 advertised) / max_concurrency 8 / 4096 | Artifact `sha256:ed973b19…`; aliases `engineering/qwen4-loom`, `engineering/lead`, `engineering/long`, `engineering/lead-reasoning` |

**Retired / rollback-only entries** (must remain stopped and are not active production routes):
- `Qwen3.8-27B-INT4` on vLLM XPU (`b0-live-vllm-worker1`, GPU 0 rollback).
- `Qwen3.8-27B-UD-Q4_K_M` on Gufo / `llama.cpp` HIP rollback records (`ms-s1-hip-qwen38-27b`).
- `Qwen3.6-35B-A3B-MTP-UD-Q4_K_M` on `llama.cpp` Vulkan trial (`ms-s1-vulkan-qwen36-mtp`).

## Curated Advisory Catalog (HF Hub Starting Points)

| Model | Quant | Est. size | TP | Per-device fit | Notes |
|---|---|---|---|---|---|
| Llama-3.1-8B-Instruct (`gated`) | bf16 | 16 GiB | 1 | 22 ≤ 32 | default small serving model |
| Llama-3.1-8B-Instruct (`gated`) | fp8 | 8.5 GiB | 1 | 14.5 ≤ 32 | longer-context headroom |
| Qwen2.5-32B-Instruct | q4_k_m | 20 GiB | 1 | 26 ≤ 32 | single-device 32B-class |
| Qwen2.5-32B-Instruct | fp8 | 34 GiB | 2 | 23 ≤ 32/dev | multi-device span |
| Qwen2.5-32B-Instruct | bf16 | 64 GiB | — | excluded | 38 GiB/dev > 32 |
| Llama-3.3-70B-Instruct (`gated`) | q4_k_m | 40 GiB | 2 | 26 ≤ 32/dev | top-tier reasoning on pool |
| Llama-3.3-70B-Instruct (`gated`) | fp8 | 70 GiB | — | excluded | 41 GiB/dev > 32 |
| Phi-4 (`gated`) | fp8 | 14 GiB | 1 | 20 ≤ 32 | compact reasoning/code |
| Phi-4 (`gated`) | bf16 | 28 GiB | 2 | 20 ≤ 32/dev | spans both cards |

Variants listed with `TP —` (null `recommended_tensor_parallel`) are sized and
excluded for honesty: their per-device share exceeds the pool even at TP=2,
so they are not deployable on this hardware.

## Using the catalog

1. Pick an entry (and variant) whose fit you accept for the workload.
2. At commissioning, resolve the repository's exact **tag/commit** (never
   `main`/`master`/`HEAD`), enumerate every artifact, and verify real SHA256
   hashes.
3. Record the pin in `model_registry_models` for the host (or a `host_vars`
   file) as desired state — this is a Git commit with evidence, exactly like
   any other declared component.
4. Set `model_registry_enabled: true` and enable `features.model_registry` for
   the host only after the storage mount exists and the disk budget passes.

Gated repos (`gated` above, e.g. `meta-llama/*`, `microsoft/*`) require an HF
token retrieved via `model_registry_hf_token_secret_path` from Vault.