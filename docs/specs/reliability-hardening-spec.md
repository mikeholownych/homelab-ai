# Reliability hardening

## A. Single writer and desired state

* playbooks/site.yml and playbooks/inference.yml run tasks/reliability_fence.yml before mutation on inference hosts. Manual mode acquires /run/aihost/manual-deploy.json with bounded TTL. Fail closed on contention with an active writer. Scheduled mode (playbooks/reconcile.yml) checks again at acquisition to close the check/start race. Expired ownership is reclaimable. Check mode must never acquire a lease.
* roles/reconcile_controller runs on localhost against a pinned snapshot (playbooks/reconcile-controller.yml:2-11). Its ExecCondition maps active target lease to systemd skip (exit 1, successful unit result). Exit 0 means proceed. Errors must prevent convergence. Never depend on a controller-local copy of the host lease.
* Resolve allowlisted version pins in increasing precedence from inventory, /etc/aihost/pins.golden.yml and pins.override.yml. A provisional manual override survives scheduled runs. Refuse invalid input and identity mismatches. Only explicit promote after successful same-run validation may atomically replace golden with the validated candidate and retire the override. A failed gate preserves golden.
* Consolidate site and inference dispatch into roles/host_prep, vault_secrets, inference_worker, gateway, monitoring and reconciler. Preserve component tags and exclusive Loom guards. Keep phase Python namespaces sealed (tests/test_phase_isolation.py:12-38). Stages are fence, converge, validate and explicit promote.

## B. Bounded recovery

* Bound network attempts, retries and waits in playbooks and roles. Slow artifact transfers and image builds have finite deadlines. GPU worker templates require Restart=on-failure, TimeoutStopSec=15, KillMode=mixed, start burst limits, MemoryMax and OOMScoreAdjust.
* roles/inference_health installs a controller watchdog timer invoking playbooks/recover.yml. Serialize with deployment. Check worker responsiveness, sustained idle GPU allocation anomalies and gateway pool_unavailable. Healthy or ambiguous state must never force a swap. On confirmed fault use existing R5 drain, idle proof, safe replacement and verification. Fail closed on busy or unknown drain state. Preserve metric names and labels.
* tasks/reliability_validate.yml sets reliability_validation_passed only after bounded authenticated completion with generated text or valid tool call and generation evidence. Reject empty HTTP success. Use trusted remote TLS for MS-S1. No secrets in output.

## C. Credentials and capacity

* roles/vault_secrets supplies distinct Vault credentials to root-only tmpfs files with no_log and diff suppression. No plaintext in units. Redacted gitleaks and gateway protocol tests must pass.
* Before worker activation reject wrong GPU selection, excess context or concurrency. T5820 GPU0 SYCL limit 65536 and two slots (32768/slot; inventory/production/host_vars/ai-5820-01.yml), GPU1 reserved for Strata. MS-S1 exclusive integrated GPU follows Loom inventory limits (inventory/production/host_vars/ai-ms-s1-max-01.yml:341-352).

## Acceptance

Exercise negative and positive fixtures before integration. Run targeted pytest, offline syntax and lint per stage, then bounded offline suite and secret scan. No managed host access. Live timer contention, reboot, telemetry and completion remain operator acceptance checks.

## Transaction details and failure handling

* On the target, roles/reconcile_controller/files/deployment_fence.py serializes each file transaction with a nonblocking flock. The lease contains a random owner and Unix expiry. TTL defaults to 1800 seconds and accepts 60 through 7200 seconds. A concurrent owner fails fast. A controller user service in any transitional or active state blocks manual changes. This assumes a single controller user and a shared controller snapshot. A direct scheduled invocation outside systemd cannot provide that guarantee.
* The unit condition returns 1 for a held lease, 0 for an available target and 255 for an unknown result. A successful promotion releases the lease. A partial run, failed gate or operator interruption leaves it to expire. A failed validation leaves the override provisional and eligible for scheduled convergence. Recover by staging the last approved complete pin set after expiry. Never delete a live lease to force entry.
* Pin files are root-only JSON mappings valid as YAML. The input variable is reliability_pins. For ai-5820-01 use llama_cpp_container_digest and strata_worker_cli_sha256. MS-S1 accepts hrx_loom_card_revision, hrx_loom_checkpoint_revision and hrx_loom_model_revision. One override replaces the previous provisional set. Golden values not overridden remain effective. Only use revisions with matching active gateway route metadata in the approved snapshot. A mismatch stops convergence. Keep the previous matching snapshot available for rollback.
* A GPU transfer gets the smaller of 1200 seconds and the remaining controller budget less 60 seconds. Pre-stage large artifacts. Expiry does not cancel arbitrary Ansible tasks or reverse earlier mutations. The owner is rechecked before serving and at promotion.
* The controller timer requests a tick every 120 seconds after completion. Two idle fault samples 30–300 seconds apart permit one swap per host per tick with a 1200-second per-worker cooldown. A healthy worker needs a stall of at least 120 seconds or both 98% GPU allocation and a pool_unavailable response. An unhealthy worker needs three failures. A busy worker remains untouched. Re-admission requires a matching drain timestamp and a fresh healthy check. A failed restart or ambiguous drain needs operator inspection. Either host lease defers the shared watchdog.
* Vault-managed gateway clients must be provisioned before convergence. Keep existing protected bootstrap and worker files until their individual consumers support migration. Grafana requires separate Vault values for admin, encryption and renderer, verified tmpfs and a working systemd-creds host key. Rotate the previously shared renderer credential. Never place credentials in pin files.

## Operator acceptance

Use a reviewed, committed clean snapshot with the controller CA files, matching worker artifacts, authorized source IP and provisioned Vault credentials. Site convergence includes baseline tasks. Review the host-specific task list before execution. Run from the controller as the user who owns the timers. Stop if either reconcile service or the watchdog is starting, running or stopping. Install the snapshot once.

```sh
systemctl --user show -p ActiveState aihost-reconcile.service aihost-reconcile-ai-ms-s1-max-01.service aihost-watchdog.service
.venv/bin/ansible-playbook playbooks/reconcile-controller.yml -e "reconcile_controller_snapshot_ref=$(git rev-parse HEAD)"
```

Run the following for one host at a time. Set HOST to ai-ms-s1-max-01 first, then ai-5820-01 only after accepting MS-S1. PINS must point to a reviewed YAML file containing the host's reliability_pins mapping. The promotion command includes validation. For a provisional deployment omit promote and allow the lease to expire before another run.

```sh
.venv/bin/ansible-playbook playbooks/site.yml --limit "${HOST:?}" --list-tasks --tags fence,converge,validate,promote
systemctl --user show -p ActiveState aihost-reconcile.service aihost-reconcile-ai-ms-s1-max-01.service aihost-watchdog.service
timeout --kill-after=15s 6600s .venv/bin/ansible-playbook playbooks/site.yml --limit "${HOST:?}" \
  --tags fence,converge,validate,promote -e deploy_mode=manual -e reliability_lease_ttl=7200 -e "@${PINS:?}"
systemctl --user list-timers 'aihost-*' --no-pager
journalctl --user -u aihost-watchdog.service -u aihost-reconcile.service -u aihost-reconcile-ai-ms-s1-max-01.service -n 50 --no-pager
```

Require successful generation for engineering/qwen4-loom on MS-S1 and both engineering/minicpm5 and engineering/deep on T5820. Check each affected unit once with systemctl status and journalctl via the approved Ansible operator workflow. Verify a subsequent scheduled run retains the approved pins. Qualify cold starts, recovery and reboot restoration during a maintenance window. Do not trigger a deliberate fault on an occupied worker.
