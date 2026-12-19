# Component Rollback Runbook

## Overview

If an upgrade, patch, or drift remediation causes functional or performance regression, execute rollback to the `previous_known_good` baseline. Active production hosts are `ai-5820-01` and `ai-ms-s1-max-01`; both are reconciled from the controller snapshot, so a host-local change is temporary until the snapshot matches the reviewed desired state.

## Automated Rollback Invocation

Run `playbooks/upgrade.yml` in rollback mode for a tracked lifecycle component:
```bash
ansible-playbook playbooks/upgrade.yml --limit ai-5820-01 -e "upgrade_component=llama_cpp upgrade_mode=rollback"
```

For gateway releases, restore the previous verified `orchestrator_gateway_release_id`/`release_dir` in the host vars (or revert to the prior signed release snapshot) and re-converge with the orchestrator tag:
```bash
ansible-playbook playbooks/inference.yml --limit <host> --tags orchestrator
```

Interrupted gateway activation is recovered automatically by `aihost-gateway-activation-recovery.timer`; follow `docs/GATEWAY-BOUNDED-ADMISSION-RECOVERY.md` before manual intervention. Retired engines (vLLM XPU, Gufo, llama.cpp HIP/Vulkan) are stopped rollback records and must not be started as a quick fix.

## Manual Rollback Steps

1. **Revert Git Commit**:
   Revert the commit that updated the component version pin or release binding.
   ```bash
   git revert <commit-sha>
   git push origin main
   ```

2. **Deploy the Reviewed Snapshot and Converge Host**:
   Update the controller snapshot to the reviewed commit and reconcile the host through the controller workflow (never overwrite an active reconcile lock). For a direct maintenance action:
   ```bash
   ansible-playbook playbooks/site.yml --limit <host>
   ```

3. **Validate**:
   ```bash
   ansible-playbook playbooks/validate.yml --limit <host>
   ```
   Verify strict gateway health, worker readiness, and the deployed release identity before closing the incident.
