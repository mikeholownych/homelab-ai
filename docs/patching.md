# Host and Platform Patching Guide

## Overview

Patching on the AI workstation fleet is strictly Ansible-managed. Indiscriminate package upgrades (`apt upgrade` or `dist-upgrade`) are prohibited to prevent silent breakage of the GPU compute and inference runtime stack. Active production hosts are `ai-5820-01` and `ai-ms-s1-max-01` (Ubuntu 26.04 LTS); `ai-p620-01` is an uncommissioned future profile.

## Component Classification

As defined in `policies/patching.yml`:

1. **Routine Components**:
   - `os_packages`: Standard system utilities (e.g. `curl`, `jq`, `rsync`, `sudo`, `systemd`).
   - `security_updates`: Routine security patches (e.g. `openssl`, `libssl3`, `tzdata`).
   - Managed automatically via scheduled patch runs when permitted.

2. **High-Risk Components** (Require explicit Git version change and approval):
   - Linux Kernel (`linux-image*`, `linux-headers*`)
   - Intel GPU Driver / Compute Runtime and Omega/OMIX stack
   - Level Zero Loader and Runtime (`libze-intel-gpu*`, `level-zero*`)
   - llama.cpp SYCL, Strata, and HRX Loom runtime pins
   - System Firmware / BIOS
   - Retired/legacy package exclusions remain blocked: PyTorch XPU, vLLM XPU, Gufo, llama.cpp HIP/Vulkan.

## Patch Execution

### 1. Assessment (Dry Run)
Assess available updates without applying changes:
```bash
ansible-playbook playbooks/patch.yml --limit ai-5820-01
```

### 2. Application
Apply permitted routine patches and handle reboot if required:
```bash
ansible-playbook playbooks/patch.yml --limit ai-5820-01 --extra-vars "patch_apply=true"
```

## Post-Patch Validation

Following patch application and reboot, `playbooks/patch.yml` automatically triggers independent hardware and runtime validation. Evidence is recorded in `/var/lib/aihost/evidence/`. High-risk component upgrades follow `docs/upgrades.md` and require the validation/benchmark gates before promotion.
