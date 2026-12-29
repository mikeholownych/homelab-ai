# Design 08: agent execution plane (EW-01 .. EW-08)

- **Status:** PROPOSED (EW-01 remediated and tested through two review passes; EW-02..EW-08 planned, not implemented)
- **Date:** 2026-12-27
- **Branch:** `feat/agent-execution-ew01-remediation`
- **Covers:** Homelab-AI agent execution plane, work packages EW-01 through EW-08, and the shared interoperability contract EC-1.
- **Companion:** Nexus Code remote execution integration (separate repository; not edited here).

## 1. Problem and goals

Homelab-AI operates a heterogeneous inference plane (gateway + llama.cpp SYCL / Strata / HRX Loom workers on ai-5820-01 and ai-ms-s1-max-01). There is no dedicated, independently managed execution infrastructure for coding, builds, tests, browsers, research, and independent verification.

This design adds an **optional, additive agent execution plane** alongside the inference plane. It is not a replacement for inference, not a command runner for the gateway, and not a Linux distribution or fork of t3os. No production host becomes an execution worker by implication; enrollment is opt-in (`agent_execution: false` by default) and limited to dedicated lab workers provisioned from mike-dev via Ansible.

## 2. Scope and non-scope (boundaries)

**In scope (this repo, Homelab-AI):**
- EW-01: enrollment inventory group, feature/capability flags, read-only worker doctor with structured schema-validated results (IMPLEMENTED, TESTED).
- EW-02: reproducible execution profiles (base, engineering, browser, desktop, verification, research) with pinned artifacts and SBOM/provenance.
- EW-03: provider-neutral runner behind EC-1, ephemeral VM isolation, cgroup/PID/disk/time limits, identity separation, admission/scheduling separate from the inference gateway.
- EW-04: EC-1 protocol spec, schemas, conformance fixtures, authenticated admission/lease/status/cancellation/artifacts.
- EW-05: pinned headless Playwright/Chromium with sandbox, per-session browser/profile, no shared CDP/VNC/cookies.
- EW-07: Vault/Grafana integration, scoped short-lived credentials, health/readiness/liveness/admission, alerts/runbooks.
- EW-08: evidence tiers, offline/mock/lab/E2E, independent review, release gates.

**Explicitly out of scope:**
- Forking t3os or creating a Linux distribution.
- Turning the inference gateway into an arbitrary command runner.
- Re-purposing any production or controller host as an execution worker.
- Automatic/latest package installation, curl-pipe-shell, ambient host mutation.
- Weakening kernel/AppArmor/browser-sandbox/SSH/network configuration globally.
- A second observability stack; a second controller timer competing with the existing one.
- Privileged jobs by default; shared administrative credentials in job environments.

## 3. Reference review: t3os (commit d40d76f0d684dceb67251a382da00bfffab57d78)

Inspected: `bin/t3os-doctor`, `tests/test_doctor.py`, `stick/root/usr/local/bin/t3os-space`, `stick/root/usr/local/lib/t3os/{desktop_mcp.py,agent-shell.sh,packages.sh}`, `stick/root/etc/systemd/user/t3os-space-.slice.d/90-limit.conf`, `t3os-spaced.service`, `stick/root/usr/local/sbin/net-watchdog`, `stick/root/etc/t3os/{AGENTS.md,firewall.nft}`, `stick/root/etc/sysctl.d/90-t3os.conf`, `docs/security.md`.

**Useful, adopted patterns (independently assessed):**
- `t3os-doctor`: read-only, no-host-mutation probe; OK/WARN/FAIL/SKIP statuses; check groups; JSON output; secret masking; reports missing tools and never installs them. → Adopted for the EW-01 worker doctor (`roles/agent_worker/files/agent_worker_doctor.py`, `tests/unit/test_agent_worker_doctor.py`).
- `t3os-space`: per-agent-session private screens behind systemd slices with `MemoryMax`/`MemorySwapMax` caps; daemon-owned socket; sweep-and-destroy lifecycle. → Reference for EW-05 browser/session isolation.
- `packages.sh`: pinned package lists (no floating latest). → Reference for EW-02 profile artifacts.
- `firewall.nft`: deny-by-default, explicit public ports, private-network sets. → Reference for EW-03 egress restriction.

**Unacceptable t3os defaults that are explicitly rejected (not copied):**
- passwordless sudo; unrestricted sudo.
- automatic latest updates (`t3os-update-agents` hourly timer).
- blanket AppArmor relaxation.
- reused host identity; broad private-network trust.
- Its installer is not executed; no scripts are blindly copied.

The t3os doctor explicitly lists `sandbox.snapshots`, `screen.agent-browser`, and `jobs.runner` as **not yet built** (matching the prior review). Distinguishing documented intent from implemented/tested behavior is carried into EW-08 evidence tiers (no higher-tier claim from lower-tier tests).

## 4. EW-01: enrollment, desired state, observed capabilities (REMEDIATED, TESTED)

### Inventory
- New separate `agent_execution` group in `inventory/production/hosts.yml` and `inventory/lab/hosts.yml`. Empty by default: no host is enrolled, no existing host is repurposed, and no production/controller host is a member.
- Capability flag `agent_worker_capability_enabled: false` (opt-in default) in `roles/agent_worker/defaults/main.yml` (role-default naming convention), plus inventory-level `agent_execution: false` in group_vars/all.yml (production + lab). `inventory/production/host_vars/TEMPLATE.yml` documents `agent_execution: false` for new hosts.

### Role: `agent_worker`
- `roles/agent_worker/{defaults,meta,tasks}/main.yml` + `files/agent_worker_doctor.py`.
- Opt-in default false (`agent_worker_enabled: false`); idempotent; check-mode safe.
- **Single authoritative enrollment contract**: `agent_worker_enabled == agent_worker_capability_enabled` (both must agree); explicit `node_metadata.environment` in `lab`/`production` required (missing = FAIL, never inferred).
- **Fence task**: rejects hosts not in `agent_execution` group, hosts overlapping with `inference`, `production`, `controller`, `itsm_controlplane`, `itsm_postgres`, `vault_servers`, or `uncommissioned_hosts`. Skipped when `agent_worker_enabled` is false.
- Installs the read-only doctor to `/usr/local/libexec/agent-worker-doctor`, runs it with `--json --out --schema --worker-id --expected-hostname --environment --invocation-id --min-memory-gib --min-disk-gib --min-cpu --supported-os --report-ttl-seconds --max-clock-skew-seconds`, validates the report against the authoritative schema, and displays the readiness summary.
- Does not suppress execution failures: `failed_when: false` with explicit rc handling; rc=0 ready ok/warn, rc=1 negative readiness, rc=2 diagnostic failure, rc=3 invalid evidence.
- Passes all configured thresholds, OS versions, worker identity, invocation binding, and expected hostname into the doctor.
- **Host mutation is declared and bounded**: the role installs the doctor at /usr/local/libexec/agent-worker-doctor and the schema and validators at their configured paths. The doctor writes each invocation report under the configured evidence directory using a temporary file and rename.

### Worker doctor (`agent_worker_doctor.py`)
- Read-only stdlib-only script. Each measurement executes exactly once; all reported values derive from that single observation.
- Check groups: `identity` (distribution identity, OS version, hostname, environment), `tools` (git/python3/ssh presence + actual version via `--version`), `resources` (memory/disk/CPU/cgroup v2), `confinement` (userns/seccomp/AppArmor, read-only, with root-user caveats).
- **Distribution identity verified independently of version number**: checks `/etc/os-release` `ID`/`ID_LIKE` for Debian-family, then `VERSION_ID` against approved `(distro, version)` combinations (ubuntu/24.04, ubuntu/26.04).
- **Tool version verification**: runs `<tool> --version`; rc!=0 or unrecognized output = FAIL for mandatory tools; presence in PATH alone is insufficient.
- **Mandatory vs advisory**: identity, tools, resources are mandatory (failures prevent readiness and qualification). Confinement is advisory (warnings only). Root-user (uid/euid 0) confinement checks report SKIP with "not established" caveat, never misleading OK.
- **Report expiry with TTL**: expiry = checked_at + report_ttl_seconds (default 3600s); `fresh` computed against a trusted clock (not self-declared); rejects expired, future-timestamped, malformed, clock-skew-exceeded, and TTL-inconsistent reports.
- **Invocation binding**: every report carries `invocation_id`; stale reports cannot be mistaken for current measurements.
- **Result structure separates concerns**: `observed` (raw host data incl. uid/euid), `qualified` (profile qualification, requires all mandatory checks OK), `readiness` (enrollment readiness, mandatory vs advisory), `admission` (always `eligible: false` — doctor never grants execution authority).
- **Bounded atomic evidence writes**: `atomic_write_json()` writes temp file in same dir, fsyncs, atomic rename; protects against partial writes, path substitution, stale-file reuse.
- Output schema `schemas/worker-doctor.schema.json` (Draft 2020-12) validates all result fields including `report_ttl_seconds`, `fresh`, `admission.eligible`.
- CLI: `--json`, `--out`, `--schema`, `--worker-id`, `--expected-hostname`, `--environment`, `--invocation-id`, `--min-memory-gib`, `--min-disk-gib`, `--min-cpu`, `--supported-os`, `--report-ttl-seconds`, `--max-clock-skew-seconds`, `--as-user`, `--check-mode`.

### Playbook
- `playbooks/agent_worker.yml` targets the `agent_execution` group (empty by default → converges nothing), includes the `agent_worker` role, tagged `agent_worker, operations`.
- Added to `Makefile PLAYBOOKS` (syntax-checked by `make verify`).

### Tests
- `tests/unit/test_agent_worker_doctor.py`: 60 unit tests, all pass (pure check functions with injected run/read/which; no host touched).
- `tests/integration/test_agent_worker_integration.py`: 19 Ansible integration tests, all pass (real `ansible-playbook` invocations against localhost, behavior-driven, no test theater).
- `tests/test_inventory.py`: updated `ai_hosts` children assertion to include `agent_execution`; still passes.
- Total: 90 tests across unit + integration + inventory.

### Verification (EW-01, this slice)
- .venv/bin/python -m pytest tests/unit/test_agent_worker_doctor.py -q --tb=short -> 60 passed.
- .venv/bin/python -m pytest tests/integration/test_agent_worker_integration.py -q --tb=short -> 19 passed.
- .venv/bin/python -m pytest tests/test_inventory.py -q --tb=short -> 11 passed.
- .venv/bin/yamllint . -> clean.
- .venv/bin/ansible-lint roles/agent_worker/ playbooks/agent_worker.yml -> passed.
- ansible-playbook ... agent_worker.yml --syntax-check (production + lab) -> OK.
- scripts/system_spec.py validate + diff-inventory -> OK.
- agent_worker_doctor.py --json --schema schemas/worker-doctor.schema.json -> schema-valid JSON; exit 0 on supported hosts, exit 1 on unsupported, exit 2 on diagnostic failure, exit 3 on invalid evidence.
## 5. EW-02 .. EW-08 (planned, not implemented)

Summaries only; each is a separate slice with its own TDD tests and acceptance evidence.

**EW-02 reproducible execution profiles:** base (shell/Git/Python/search only), engineering, browser, desktop, verification, research. Composability explicit. Pinned profile-specific artifacts; locked dependency sets; signed/verified hashes; SBOM/provenance incl. transitive deps; no floating latest; idempotent Ansible roles with check mode and bounded evidence. No global kernel/AppArmor/SSH/network weakening.

**EW-03 worker runtime/isolation/admission:** provider-neutral runner behind EC-1; ephemeral VM isolation for untrusted jobs first; rootless containers/namespaces as separately scoped lower-assurance modes (trade-offs justified, no UID-only isolation claims). Controller vs per-job identity separation; no privileged jobs; writable-path and egress restrictions; cgroup CPU/memory/PIDs; bounded disk/time/output; cleanup and orphan reaping; stable job identity. Admission/scheduling here, not in the inference gateway. Default no GPU passthrough; zero unintended host modification proven.

**EW-04 EC-1 interoperability protocol:** versioned machine-readable spec, schemas, golden fixtures, error taxonomy, state-transition table, security model, compatibility matrix. Capability discovery / admission / execution / verification separated. mTLS or justified equivalent; scoped credentials; no shared admin credentials. Durable idempotency + fencing; statuses rejected/not-started/accepted/running/completed/failed/cancelled/deadline/lost/effects-unknown; terminal state durable. Immutable candidate manifest; bounded authenticated artifact transfer; receipts bind job+receipt to protocol version, operation/task/attempt IDs, worker identity, lease epoch, digests, limits, expiry, idempotency key.

**EW-05 browser/desktop:** pinned headless Playwright/Chromium, sandbox enabled (never `--no-sandbox`); per-job browser/profile/storage/display; authenticated session transport; no shared CDP/VNC/password/cookies; no externally exposed debugger ports. Connect/reconnect/lease-expiry/revocation lifecycle; page-read vs externally-mutating-action distinguished; no auto-repeat after timeout; two-session non-observability/non-control proven.

**EW-07 operations/assurance:** Vault + existing Grafana/metrics/logging/alerting/reconciliation (no second stack). Per-worker scoped short-lived credentials; no admin tokens in job env; secret redaction. Health/readiness/liveness/admission distinct. Metrics: drift, profile/release parity, reservations, queue/saturation, leases, stale workers, unknown outcomes, cancellation, isolation denials, OOM, storage exhaustion, artifact/receipt integrity, upgrade status. Alerts/runbooks. Signed/pinned controller authority; drain before worker change; verify desired state + runtime identity after deploy/interrupt/rollback; bounded evidence retention.

**EW-08 qualification/integration:** offline/static, mock, disposable-VM, live-lab, E2E tiers; no higher-tier claims from lower-tier tests. Lab convergence twice (2nd idempotent), interrupted reconcile, upgrade/rollback, least-privilege, deny-by-default egress, resource limits, cross-job isolation, disconnect/cancel/recovery, artifact integrity. Independent review (code quality, security, slop/test theater, provenance, release evidence, failure modes). Conformance fixture digest frozen; partner agent informed; exact client/server/profile/wire-digest recorded for any integration claim.

## 6. EC-1 shared contract (Homelab-AI owns; Nexus Code owns client adapter)

Provider-neutral worker protocol. Exact wire schema, canonicalization, transport, crypto format, versioning and threat model to be agreed before coupling. Homelab-AI publishes the spec + conformance fixtures independently of Nexus internals (no tokens, private paths, real inventory). Unknown required features / incompatible versions / malformed messages fail closed. If agreement is pending, build against a deterministic mock and mark live interoperability BLOCKED.

Minimum conformance fixtures (both repos pass the same pinned fixtures): incompatibility, unauthorized request, stale capability, expired/replayed lease, same-key duplicate, changed-key payload, lost submit reply, worker restart mid-job, cancel race, output truncation, receipt tamper, wrong candidate/policy, read-only violation, cross-session artifact isolation.

## 7. Security boundaries

- Deny-by-default: no production host, no controller host, no inference host in `agent_execution`; unenrolled/overlapping/production/controller targets fail closed with no mutation.
- No privileged jobs by default. Host filesystem, control sockets, management network, Vault/admin tokens, SSH agents and other workspaces protected from jobs.
- No shared administrative credentials; no admin tokens in job environment; secret redaction in logs/metrics.
- No curl-pipe-shell, no floating latest, no ambient host mutation.
- Read-only doctor never installs tools and never emits secrets. The Ansible role installs the doctor and validation files at their configured paths and writes invocation evidence under the configured evidence directory.
- mTLS or justified equivalent for controller/client/worker auth; explicit authorization of caller, operation, target, args, workspace, network, artifacts.

## 8. Release gates / Definition of Done (per slice)

Each gate reports VERIFIED / FAILED / BLOCKED / NOT ESTABLISHED with exact test/artifact link, commit SHA, environment scope, command/exit code, and unresolved limitation. Mocks/skipped tests/dry-runs are never presented as live passes.

EW-01 gates for this slice: VERIFIED (90 unit+integration+inventory tests pass, lint/syntax/inventory clean, schema-valid doctor output, inventory group opt-in empty, protected-target fence enforced, single authoritative enrollment contract enforced). Live host validation is BLOCKED pending explicit approval for a named lab worker (no lab worker currently approved/enrolled).

No merge/tag/release or controller pin movement without owner approval. This branch is pushed for review only; it is not merged here.

## 9. Review (this slice)

- Independently implemented against t3os/reference patterns with required notices; no t3os installer executed.
- All doctor checks are read-only; the Ansible role installs the doctor and validation files at their configured paths and writes invocation evidence under the configured evidence directory.
- No production or controller inventory touched.
- Self-reviewed; independent reviewer gate NOT ESTABLISHED (no second reviewer available in this session).
