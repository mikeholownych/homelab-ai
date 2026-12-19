# Intel Arc Pro B65 and OMIX Stack

Status: **commissioned and active on `ai-5820-01`** under Ubuntu 26.04 LTS (`resolute`) with the pinned Intel OMIX 0.3.0 stack. GPU 0 runs the active `llama.cpp` SYCL worker (`MiniCPM5-15B-A2.5B-Q8_0`, `b0-live-minicpm5-gpu0`, port `8002`) and GPU 1 runs the active Strata worker (`qwen3.8-flash-next-coder-iq1_m`, `b0-live-strata-deep-worker`, port `8001`). PyTorch XPU validation remains role scaffolding/legacy-only, and vLLM XPU is retired; neither is an active production serving engine. The `ai-p620-01` P620 profile remains uncommissioned. The pre-commissioning status was `NOT_TESTED` (both `8086:e222` cards staged but not yet installed) until the in-place checklist passed.

## Support decision (researched 2026-08-27)

Intel's generic supported-hardware table identifies Arc Pro B65 as PCI ID `8086:e222` with full support where the Xe KMD is
present (default-enabled from Ubuntu 25.10+/kernel 6.17). Intel's OMIX installation guide names B65 as a validated card on
Ubuntu Desktop 26.04, Ubuntu Desktop 24.04.4, or Ubuntu Desktop 24.04 with the 6.17 HWE kernel.

Recording:
- `roles/intel_gpu/defaults/main.yml` carries the pinned OMIX package/repository/key contract and the
  `intel_gpu_support_decision` and research date (`intel_gpu_support_research_as_of: 2026-08-27`).
- The role fails closed before mutation until the verified hardware/kernel/repository gates pass; there is no manual
  approval boolean that bypasses this boundary, and no partial APT dependency closure or mismatched direct compute-runtime
  artifact set is committed or installed.
- This repository does not infer B65 support from B50/B60/B580 results.

Historical pre-commission checklist (passed in place before the active baseline was accepted):

1. Ubuntu point release >= 24.04.4 (or the 26.04 production baseline), proven via the `base-files` package.
2. Supported running kernel (>= 6.17 HWE on 24.04; >= 7.0 on 26.04 production).
3. Both `8086:e222` devices enumerated in `hardware_inventory` and correlated by PCI BDF.
4. BDF-correlated hardware classification PASS on non-simulated evidence.
5. Expected device contract with per-device tensor operations PASS.

The `intel_gpu_stack_status` check is listed as a blocking, always-applied check in `policies/validation.yml` and in the
validation aggregator's `REQUIRED_CHECKS_SPEC`, where absent physical input renders it `NOT_TESTED`, keeping fleet validation
honest. On the uncommissioned P620 profile the checklist remains a gate; the commissioned `ai-5820-01` profile records the
accepted baseline.

## Pinned PyTorch staging (legacy scaffolding)

PyTorch is staged as CPython 3.12 and `torch==2.12.1+xpu`. Its complete dependency closure was resolved from the official
PyTorch XPU and PyPI indexes on 2026-08-17, with every distribution pinned and SHA-256 protected. Ansible installs that lock
with `--require-hashes`. The validator requires the expected device count, records device names and memory, and runs
allocation, addition, synchronization, and result verification on each device. This role is retained as legacy qualification
scaffolding; active production inference uses llama.cpp SYCL and Strata, and vLLM/PyTorch XPU are not serving production.

## Ubuntu 26.04 Resolute OMIX 0.3.0 Stack

For Ubuntu 26.04 (`resolute`), the OMIX 0.3.0 package suite is pinned to immutable upstream release artifacts:
- Repository: `https://repositories.intel.com/gpu/ubuntu`
- Suite: `resolute/intel-omix/0.3.0 unified`
- Keyring: `/etc/apt/keyrings/intel-graphics.gpg` (SHA-256: `2a75e2fc92645f63d39190100969e3b6fe2417b8c9ff0f0bc91951e6d8198888`, Fingerprint: `E0258B57D9C442D5DB1855C271740E4DE392BFE3`)
- Pinned packages: `intel-omix=0.3.0-9~26.04`, `intel-omix-dev=0.3.0-9~26.04`
- Fail-closed preflight: asserts kernel >= 7.0, both `8086:e222` PCI BDFs present, no `ppa:kobuk-team/intel-graphics`, no conflicting non-OMIX repositories, and no conflicting pre-installed compute packages.
- Server qualification boundary: Intel qualifies OMIX on Ubuntu Desktop; on Ubuntu Server 26.04, evidence-based verification of the compute stack and per-device operations is required prior to host acceptance, and is recorded in the EPQ evidence and hardware acceptance records.

## Primary sources

- https://dgpu-docs.intel.com/overview/supported-hardware/xe-driver-gpus.html (accessed 2026-08-27)
- https://dgpu-docs.intel.com/driver/client/overview.html
- https://dgpu-docs.intel.com/installation-guides/installing-omix.html (accessed 2026-08-27)
- https://dgpu-docs.intel.com/installation-guides/index.html (accessed 2026-08-27)
- https://ubuntu.com/kernel/docs/reference/hwe-kernels/ (accessed 2026-08-27)
- https://github.com/intel/compute-runtime/releases/tag/26.27.39122.11 (accessed 2026-08-17)
- https://docs.pytorch.org/docs/stable/notes/get_start_xpu.html (accessed 2026-08-17)
- https://download.pytorch.org/whl/xpu/torch/ (accessed 2026-08-17)

## Physical acceptance

Physical acceptance proved both `e222` PCI devices, `/dev/dri` render nodes, Level Zero enumeration, approximately 32 GiB
per device, large/ReBAR state, negotiated PCIe topology, driver/runtime versions, and per-device operations on the Precision
5820 with both B65 cards. Absent physical input on a future host still renders `NOT_TESTED` and keeps the fail-closed gate.
