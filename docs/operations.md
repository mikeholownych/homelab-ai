# Day-2 Operations and Administration Runbook

## Fleet Scope

Every procedure below targets the active production fleet `ai-5820-01` and `ai-ms-s1-max-01` by example. Future commissioning of the uncommissioned `ai-p620-01` follows the identical operational runbooks once physical connectivity is established. Host-specific overrides live in host variables (`hardware_profile`, benchmarking PSU/TDP budgets, storage mount points, and gateway release bindings). The authoritative host, model, route and security inventory is `spec/aihost-system.spec.yml`.

## Common Operator Procedures

### 1. Host Bootstrap
Bootstrap a freshly installed node:
```bash
ansible-playbook playbooks/bootstrap.yml --limit ai-5820-01 --ask-become-pass --tags bootstrap,vault
```

### 2. Baseline Convergence
Apply baseline OS hardening, user management, and security policies:
```bash
ansible-playbook playbooks/baseline.yml --limit ai-5820-01
```

### 3. Full Authoritative Convergence
Run full end-to-end site convergence:
```bash
ansible-playbook playbooks/site.yml --limit ai-5820-01
```

### 4. Drift Assessment
Check for host configuration drift in check mode:
```bash
ansible-playbook playbooks/drift-check.yml --limit ai-5820-01 --check
```

### 5. Independent State Validation
Run independent validation probes and produce structured evidence:
```bash
ansible-playbook playbooks/validate.yml --limit ai-5820-01
```

### 6. Performance Benchmarking
Execute configurable benchmark profiles:
```bash
ansible-playbook playbooks/benchmark.yml --limit ai-5820-01 -e "benchmark_profile=small"
ansible-playbook playbooks/benchmark.yml --limit ai-5820-01 -e "benchmark_profile=large_70b"
```
Profiles include: `small`, `medium_32b`, `large_70b`, `low_precision_moe`,
and `sustained_load`.

A scheduled run can cover multiple profiles in one pass instead of a single
active profile by setting a non-empty `benchmarking_scheduled_profiles` list
(committed in group/host vars). Each profile then writes its own evidence file
`benchmark-<profile>.json` and a split index
`benchmark-scheduled.json` is emitted; the requested set must contain only
defined profiles, no duplicates, and must fit within
`benchmarking_scheduled_max_total_duration_seconds`. Empty keeps the classic
single active-profile run.

### 7. Patching
Assess or apply routine security patches:
```bash
# Assessment
ansible-playbook playbooks/patch.yml --limit ai-5820-01

# Application with reboot if required
ansible-playbook playbooks/patch.yml --limit ai-5820-01 -e "patch_apply=true"
```

### 8. Component Upgrade & Rollback
Upgrade a runtime component or roll back to previous known good:
```bash
# Upgrade (tracked lifecycle component; retired vLLM/HIP/Gufo/Vulkan remain disabled)
ansible-playbook playbooks/upgrade.yml --limit ai-5820-01 -e "upgrade_component=llama_cpp upgrade_version=<committed-candidate-version>"

# Rollback
ansible-playbook playbooks/upgrade.yml --limit ai-5820-01 -e "upgrade_component=llama_cpp upgrade_mode=rollback"
```

### 9. Git SHA in evidence
Validation and benchmark evidence records the deployed Git SHA. Runs launched through
`scripts/run-ansible-snapshot` receive `git_commit_sha` automatically from the captured
repository state. For direct `ansible-playbook` invocations, pass it explicitly so
evidence stays attributable:
```bash
-e "git_commit_sha=$(git rev-parse HEAD)"
```

### 10. Failure Visibility
Timer failures alert through `aihost-alert@%n`: alerts append locally and can be
forwarded via `/etc/local-ai/alert.env` (`AIHOST_ALERT_COMMAND`) using argv-only
context. Prometheus/vmalert alerts on the `grafana` host route through Alertmanager
to the authenticated gateway AIOps webhook (`/aiops/webhook/api/v2/alerts`) and the
controller incident journal; external paging (PagerDuty/Slack/email) is intentionally
not configured in the single-organization boundary (`docs/operations/epq11-single-org-notification-boundary.md`).

### 11. Evidence Durability
Mirror the evidence tree off-host behind `monitoring_evidence_sync_enabled`
plus an rsync destination; runs daily via `aihost-evidence-sync.timer`. The
mirror is append-only (`rsync -a`, no `--delete`) so the source of record is
never trimmed by a sync job.

### 12. Controlled Reboot
For kernel experiments or post-patch reboots:
```bash
scripts/run-ansible-snapshot ... --playbook reboot-verify.yml ...
```
The playbook verifies a pinned kernel image exists before rebooting, asserts
the running kernel after return, confirms GPU enumeration, then imports
`validate.yml`.

### 13. Observability Stack
The production observability stack runs on the dedicated `grafana` host
(`10.0.8.2`): Alloy, VictoriaMetrics, vmalert, Alertmanager, Grafana, Grafana
Image Renderer, Loki and Tempo, provisioned by the hash-pinned `observability`
role. Alloy scrapes both active inference hosts (`10.0.8.5:9100`,
`10.0.8.6:9100`, `job="aihost"`) plus the loopback gateway metrics bridge and
remote-writes to VictoriaMetrics; vmalert evaluates the 48 alerts and 29
recording rules rendered from `roles/observability/templates/`; Grafana serves
six inter-linked dashboards. The inference hosts keep `features.observability:
false`; use `docs/observability.md` for the architecture, thresholds and
verification checklist. The Vault secret is
`secret/local-ai/observability/grafana-admin` (three distinct values stored in
root-only mode-0600 tmpfs files). All services bind loopback only except the
documented HTTPS/scrape paths.

### 14. Phase-Gated Host Commissioning
For initial node commissioning or major baseline re-acceptance, use the ordered entrypoint `playbooks/commission.yml`:
```bash
# Dry preflight
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01 --tags preflight --diff

# Sequential phase execution
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01 --tags bootstrap
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01 --tags baseline_idempotency
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01 --tags storage
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01 --tags omix

# Controlled reboot verification if reboot is required after OMIX
ansible-playbook -i inventory/production/hosts.yml playbooks/reboot-verify.yml --limit ai-5820-01

# Compute acceptance and runtime validation
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01 --tags gpu_validation
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01 --tags pytorch_xpu
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01 --tags inference

# Full rerun
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01
```
Note: Ubuntu Server acceptance is evidence-based and linear LVM is not redundant.


### Scheduled reconciliation (controller-side)
Reconciliation runs hourly **from the controller**, never on the inference appliance. This enforces a strict security boundary: the controller `mike-dev` holds the private CA key and Vault AppRole SecretID, while the appliance is treated as an isolated workload runner. Consequently, appliance lifecycle timers (`scheduled_ansible_reconcile_enabled`) remain explicitly disabled on `ai-5820-01` to prevent credential exposure or autonomous mutation from the appliance.

`roles/reconcile_controller` checks out a pinned snapshot commit, bootstraps its hash-pinned tools, builds its own locked tools, and installs a user systemd timer (`aihost-reconcile.timer`, operator account) that executes `scripts/run-ansible-snapshot ... --playbook reconcile.yml`. The timer re-applies exactly that snapshot; it never pulls `main`.

`ai-ms-s1-max-01` is reconciled the same way, by its own pair of units (`aihost-reconcile-ai-ms-s1-max-01.service` / `.timer`) from `reconcile_controller_extra_targets`: half an hour after the primary timer, with its own lock directory and no candidate-recovery pre-step, so one host failing or holding its lock never blocks the other. Its on-host lifecycle timers are disabled for the same reason as on `ai-5820-01`. Moving the snapshot (below) updates both pairs. An unresolved `ai-5820-01` candidate transaction (`active.json` in the shared candidate state) still makes every scheduled run exit 75, which is intentional. Evidence lands in `~/.local/share/aihost/reconcile/evidence/ai-ms-s1-max-01/`.

To inspect the controller reconciliation status:
```bash
systemctl --user status aihost-reconcile.timer
systemctl --user status aihost-reconcile.service
```

Deploy or move the snapshot explicitly:
```bash
ansible-playbook playbooks/reconcile-controller.yml -e reconcile_controller_snapshot_ref=$(git rev-parse HEAD)
systemctl --user start aihost-reconcile.service   # optional immediate run
```
`playbooks/reconcile.yml` writes `/var/lib/local-ai/evidence/reconcile-last.json` on the appliance only after a
successful converge; the validator's `scheduled_reconciliation` check passes only for a successful stamp under 2 h old.
A run refused while a candidate holds a GPU leaves the stamp to age, which the validator then reports. Run evidence:
`~/.local/share/aihost/reconcile/evidence/`.
