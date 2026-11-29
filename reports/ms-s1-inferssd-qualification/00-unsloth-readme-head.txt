---
license: other
license_name: qwen-community-1.0
license_link: LICENSE
pipeline_tag: image-text-to-text
base_model:
- Qwen/Qwen3.8-Flash-Next
tags:
- unsloth
- Qwen
---
# Read our How to [Run Qwen3.8-Flash-Next Guide!](https://unsloth.ai/docs/models/qwen3.8-next)
<div>
  <p style="margin: 0 0 0px 0; margin-top: 0px;">
    <em><a href="https://unsloth.ai/docs/basics/dynamic-3.0-ggufs">Unsloth Dynamic v3.1</a> achieves superior accuracy & outperforms other leading quants.</em>
  </p>
  <div style="display: flex; gap: 5px; align-items: center; margin-bottom: 0px;">
    <a href="https://github.com/unslothai/unsloth/">
      <img src="https://github.com/unslothai/unsloth/raw/main/images/unsloth%20new%20logo.png" width="133">
    </a>
    <a href="https://discord.gg/unsloth">
      <img src="https://github.com/unslothai/unsloth/raw/main/images/Discord%20button.png" width="173">
    </a>
    <a href="https://unsloth.ai/docs/models/qwen3.8-next">
      <img src="https://raw.githubusercontent.com/unslothai/unsloth/refs/heads/main/images/documentation%20green%20button.png" width="143">
    </a>
  </div>
    <ul style="margin: 0;">
    <li>Nov 4 update: Dynamic v3.1 GGUF is here with 15% more accuracy, 50% less token use and 5% faster inference than other frontier quants. Scores the highest on Terminal Bench, DeepSWE & more! <a href="https://unsloth.ai/docs/models/qwen3.8-next#dynamic-v3.1-update-november-2nd-2026">Details</a></li></li>
    <li>MTP is now available for 1.3-1.7x Faster inference in Unsloth. <a href="https://unsloth.ai/docs/models/qwen3.8-next#mtp-guide">Read Guide</a></li>
    <li>To run, please use llama.cpp, Strata or use our <a href="https://unsloth.ai/docs/desktop">Unsloth Desktop</a> app.</li>
</div>

<img width="600" alt="qwen3.8-flash unsloth dynamic v3.1 benchmarks" src="https://unsloth.ai/docs/~gitbook/image?url=https%3A%2F%2F3215535692-files.gitbook.io%2F%7E%2Ffiles%2Fv0%2Fb%2Fgitbook-x-prod.appspot.com%2Fo%2Fspaces%252FxhOjnexMCB3dmuQFQ2Zq%252Fuploads%252FqdXHweLFGzUhUcqj7jZX%252Ffinal%2520key%25204.png%3Falt%3Dmedia%26token%3D8e3249b1-e26c-4a04-82ba-7cfdef952fe6&width=768&dpr=3&quality=100&sign=1e1e946e8b723c1640f46f4e6a7b741b&sv=3" />
50% less token use, 0.5-8% faster inference than other quants of the same size:
<img width="600" alt="qwen3.8-flash unsloth dynamic v3.1 token use" src="https://unsloth.ai/docs/~gitbook/image?url=https%3A%2F%2F3215535692-files.gitbook.io%2F%7E%2Ffiles%2Fv0%2Fb%2Fgitbook-x-prod.appspot.com%2Fo%2Fspaces%252FxhOjnexMCB3dmuQFQ2Zq%252Fuploads%252FWTSMbLLxexSW1HiwU411%252Fqwen%2520speed%2520token%2520con.png%3Falt%3Dmedia%26token%3Dfea0700d-24e7-4046-a915-4c087e0230aa&width=768&dpr=3&quality=100&sign=36745643af791f5557fab9dd3d10e0b9&sv=3" />
Run via Unsloth Desktop with browser use and more:
<img width="600" alt="qwen3.8-flash unsloth desktop" src="https://unsloth.ai/docs/~gitbook/image?url=https%3A%2F%2F3215535692-files.gitbook.io%2F%7E%2Ffiles%2Fv0%2Fb%2Fgitbook-x-prod.appspot.com%2Fo%2Fspaces%252FxhOjnexMCB3dmuQFQ2Zq%252Fuploads%252F1YneA51oWzaIiwep9H5I%252F1000024423.gif%3Falt%3Dmedia%26token%3D40a169cc-12f1-403a-898c-b310f81ff52a&width=768&dpr=3&quality=100&sign=2c56c5687fac67b851708cbfacdf98aa&sv=3" />

---

# Qwen3.8-Flash-Next
As the frontier of foundation models pushes toward ever-larger parameter counts and ever-longer context windows, the question is no longer just how much we can scale, but how efficiently we can do so. Sustainable progress toward artificial general intelligence (AGI) that benefits everyone demands architectural innovation. Today, we are sharing a concrete step in that direction: Qwen3.8-Flash-Next. 

![Qwen3.8-Flash-Next Architecture](https://qianwen-res.oss-accelerate.aliyuncs.com/Qwen3.8-Flash-Next/architecture.png)

This experimental preview of the architecture that will underpin Qwen4 is built around a fundamental rethinking of how the core components of modern large language models (LLMs) interact at scale.
 
## Highlights

The first open-weight release under this architecture is Qwen3.8-Flash-Next, which introduces:

- **Hybrid Attention with QSA**: The Gated DeltaNet and Gated Attention pairing has been reworked into Gated DeltaNet and Qwen Sparse Attention (QSA). Rather than selecting individual tokens for processing, QSA operates at the micro-block level. This cuts long-context latency significantly, a critical gain as agentic workloads increasingly dominate real-world usage.
- **Gated Residual**: Residual streams with normalization are what make deep LLM training manageable. Gated Residual modulates information flowing through widened residual streams via an element-wise, data-dependent read gate and a per-branch scalar write gate. This brings finer-grained expressiveness across layers while preserving training stability and keeping inference overhead low.
- **N-gram Embedding**: Embeddings provide a unique axis for parameter scaling that requires less computation and is more amenable to offloading than Mixture-of-Experts (MoE). By indexing with short n-grams, this approach makes parameter scaling highly efficient for memory-constrained accelerators without sacrificing quality.
- **Tailored Training Recipe**: The Muon and AdamW optimizers are applied to specific weight categories to maximize efficiency. Guided by refitted scaling laws, we eliminate traditional batch-size warmups and start directly at the target batch size, substantially reducing total optimizer steps while safely supporting larger learning rates for robust convergence.

For more details, please refer to our blog post [Qwen3.8-Flash-Next](https://qwen.ai/blog?id=qwen3.8-flash-next) and [the technical report](https://github.com/QwenLM/Qwen3.8-Flash-Next/blob/main/tech_report.pdf).

We are excited to embark on this next chapter with you and welcome your feedback as we build what comes next.

## Model Overview

- Type: Causal Language Model with Vision Encoder
- Training Stage: Pre-training & Post-training
- Language Model
    - Number of Parameters: 125B with 6B activated, plus 51B n-gram embedding and 4B MTP
    - Hidden Dimension: 2560
    - Token Embedding: 248320 (Padded)
    - N-gram Embedding: 20,000,000 (bigrams/trigrams at layer 2)
    - Number of Layers: 48
    - Hidden Layout: 12 × (3 × (Gated DeltaNet → MoE) → 1 × (Qwen Sparse Attention → MoE))
    - Gated DeltaNet:
        - Number of Linear Attention Heads: 48 for V and 16 for QK
        - Head Dimension: 128
    - Qwen Sparse Attention:
        - Number of Attention Heads: 24 for Q and 2 for KV
        - Head Dimension: 256
        - Rotary Position Embedding Dimension: 64
        - Indexer Structure: MQA with 4 Query Heads and 1 Shared Key Head
