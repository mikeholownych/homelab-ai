# Runtime and Component Upgrade Workflow

## Overview

Upgrades of high-risk components — kernel/firmware, Intel OMIX driver/Level Zero, llama.cpp SYCL, Strata, and HRX Loom — are explicit desired-state changes versioned in Git. Retired engines (vLLM XPU, Gufo, llama.cpp HIP, llama.cpp Vulkan, PyTorch XPU) remain disabled and must not be reactivated without a reviewed requalification change.

Active production inference hosts are `ai-5820-01` (Ubuntu 26.04, dual Arc Pro B65) and `ai-ms-s1-max-01` (Ubuntu 26.04, Strix Halo). High-risk components and their pins are bound to `spec/aihost-system.spec.yml`, the signed release manifest (`evidence/releases/`), and the git-tracked role/host variables.

## Lifecycle States

`policies/upgrades.yml` defines the lifecycle components and tracks version pins where enabled:
- `current`: The currently deployed, validated version.
- `candidate`: The proposed target version undergoing staging and validation.
- `previous_known_good`: The fallback version used for rollback in case of regression.

Retired components remain in the policy as disabled rollback records. Production llama.cpp SYCL, Strata, and HRX Loom runtimes are pinned by exact digest/revision in the role defaults, inventory, and authoritative spec.

## Upgrade Procedure

1. **Update Candidate Pin in Git**:
   Update `policies/upgrades.yml` or the role/host variables with the candidate version, then update `spec/aihost-system.spec.yml` and regenerate `docs/system-spec.md` if the authoritative runtime identity changes.

2. **Stage and Validate Candidate**:
   Execute the upgrade playbook on the target host (example: `ai-5820-01`):
   ```bash
   ansible-playbook playbooks/upgrade.yml --limit ai-5820-01 -e "upgrade_component=llama_cpp upgrade_version=<committed-candidate-version>"
   ```
   For gateway/runtime releases, follow the content-addressed release identity and activation procedure in `docs/GATEWAY-BOUNDED-ADMISSION-RECOVERY.md` and `docs/release-integrity.md`.

3. **Run Validation and Benchmark Gates**:
   Ensure all validation checks and performance regression benchmarks pass:
   ```bash
   ansible-playbook playbooks/validate.yml --limit ai-5820-01
   ansible-playbook playbooks/benchmark.yml --limit ai-5820-01 -e "benchmark_profile=small"
   ```

4. **Promote Candidate**:
   Update `current` in `policies/upgrades.yml`, bind the new release manifest if the system spec changed, commit to Git, and re-converge through the controller snapshot. Run rollback rehearsal and record evidence before promoting any high-risk component.
