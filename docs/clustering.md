# Multi-Node Fleet and Clustering Architecture

## Fleet Model

The active production inference fleet has two commissioned nodes: `ai-5820-01` (Dell Precision 5820 Tower, dual Intel Arc Pro B65) and `ai-ms-s1-max-01` (MS-S1 MAX, AMD Ryzen AI Max+ 395 / Radeon 8060S). `ai-p620-01` (Lenovo ThinkStation P620) remains an uncommissioned future profile in `uncommissioned_hosts`. Clustering is disabled in production (`features.clustering: false`, `features.ray_enabled: false`, `features.distributed_vllm_enabled: false`); the inventory and role architecture are designed to scale cleanly across future multi-node clusters.

## Inventory Metadata

Nodes define clustering properties in inventory:
```yaml
cluster:
  name: null # or cluster name string
  enabled: false
  roles:
    worker: false
    api: false
    scheduler: false
    storage: false
```

## Capabilities and Feature Toggles

- `capabilities.cluster_eligible`: Set to `true` on nodes capable of participating in distributed inference.
- `features.clustering`: Feature toggle enabling cluster daemon configuration (e.g. Ray / distributed inference) when activated. Distributed vLLM is not a supported production path; vLLM XPU is retired.
