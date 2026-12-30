# Project Guidelines & Agent Instructions

## Strict Execution & Token Guardrails (HIGHEST PRIORITY)
1. **Hard ban on full-suite runs by default**: NEVER run `make test`, `make quality`, or unbounded `.venv/bin/pytest` (container baseline harnesses take >15 minutes). Run ONLY the single targeted test file (`.venv/bin/pytest tests/unit/test_<name>.py -q --tb=short`) unless the user explicitly writes `run full suite` or `run make quality`.
2. **One bounded step per turn**: Never run multi-hour qualification ramps, 30-minute sampling playbooks, or wait/poll in a loop for `systemd` reconciliation timers (`flock`) or large downloads to finish. Check state once; if an external timer or transfer is active, report it and STOP immediately.
3. **Never compete with scheduled reconciliation**: Check `systemctl is-active aihost-reconcile.service` before deploying. Do not halt solely because `ansible-snapshot.lock` exists on disk or because `Strata` holds its normal runtime engine lock on GPU 1.
4. **Bounded probes only**: Live qualification probes must be single-request or fixed small-batch checks (<= 8 requests). Never run open-ended concurrency breakpoint ramps unless explicitly instructed with exact concurrency levels.
5. **Zero status recaps**: Do not restate prior cluster history, context limits, or previous turn summaries. Output only:
   - Changed files + diff summary
   - Exact verification command run + pass/fail result
   - Single immediate next action
6. **Untracked artifacts & worktrees**: Leave pre-existing untracked evidence reports, lockfiles, and plan docs untouched. When working in an isolated `git worktree`, sync required untracked TLS/CA artifacts (such as `evidence/*/gateway-ca.crt`) from the primary checkout without staging `evidence/`.

## Cluster Topology & Endpoint Rules
- **Host Addressing**: Connect to `ai-5820-01` via `10.0.8.5` (or `ansible_host` from `inventory/production/hosts.yml`).
- **Gateway Ports & Auth**:
  - `ai-5820-01` gateway listens on `127.0.0.1:8010` (local HTTP) and `10.0.8.5:8443` (remote HTTPS)—never probe port `8088`. Pass the monitoring/operator bearer token from `/etc/local-ai/orchestrator/clients/` when querying `/health` or `/v1/models`, and never print or log secret values.
  - `ai-ms-s1-max-01` rejects inference requests on `127.0.0.1:8010` (`local_origin_forbidden`); remote inference/attestation probes must originate from an allowed remote client IP over `:8443` using `t5820-gateway-peer.token` and `gateway-ca.crt`.
- **T5820 Dual-B65 Split**:
  - **GPU 0 (`127.0.0.1:8002`)**: `aihost-llama-gpu0.service` — `llama.cpp` SYCL (`MiniCPM5-15B-A2.5B-Q8_0`, container `--ctx-size 131072 --parallel 2`; served/gateway envelope 65536, concurrency 2). Do not pass unverified flags like `--no-mmap`.
  - **GPU 1 (`127.0.0.1:8001`)**: `aihost-strata-worker.service` (`Strata`, model `qwen3.8-flash-next-coder-iq1_m`, 65536 context, concurrency 1). Keep GPU 1 `llama` workers disabled so port `8001` never collides with Strata.
- **MS-S1 Loom**: `ai-ms-s1-max-01` runs exclusive `aihost-hrx-loom.service` (`HRX Loom`, worker `ms-s1-hrx-loom-qwen4`, model `Qwen/Qwen4-35B-A3B`, loopback `127.0.0.1:18080`, advertised context 1048576, release-bound served context 131072, concurrency 64). Remote inference uses `https://10.0.8.6:8443`; direct loopback inference is forbidden by the remote-origin policy.

## Commands
- **Targeted Tests (Default)**: `.venv/bin/pytest tests/<file>.py -q --tb=short` (run only the targeted test file for the change)
- **Observability Tests**: `.venv/bin/pytest tests/test_observability_as_code.py -q` and `promtool check rules` / `promtool test rules`
- **Dashboard Sync**: `python3 observability/tools/build_dashboards.py`
- **Lint & Syntax**: `make lint` (`yamllint .` / `ansible-lint .`) and `make syntax`
- **Environment Setup**: `make bootstrap-tools` (only if `.venv` is missing)

## Pre-push Guardrail
- `.git/hooks/pre-push` runs fail-closed checks before any push to `main`:
  `scripts/system_spec.py validate`, `scripts/system_spec.py diff-inventory`, and
  `tests/test_observability_as_code.py` + `tests/test_scheduling_contract.py`.
  The hook aborts the push if any check fails.

## Observability & Dashboard Conventions
- **Template Synchronization**: When modifying Grafana dashboards, NEVER edit only the static JSON or only the Jinja2 template. Always run `python3 observability/tools/build_dashboards.py` to keep `observability/grafana/dashboards/*` synced.
- **Zero/Idle Fallbacks**: Inference, worker, and gateway telemetry are sparse when idle. All PromQL queries must provide fallbacks (e.g., `or vector(0)`, `or (0 * sum by (...) (aihost_worker_info))`, or `label_replace(...)`).

## Deployment & Verification Guardrails
- **Tag-Scoped Deploys**: Prefer `--limit <host> --tags <role>` (e.g., `--tags orchestrator` or `--tags llama,orchestrator`) over host-wide runs when updating single components.
- **Service Verification**: After deploying or restarting services (`aihost-orchestrator-gateway`, `aihost-llama-gpu0`, `aihost-strata-worker`, `aihost-hrx-loom`, `grafana`), run a single non-blocking check via `systemctl status <service>` (or `--user` on the controller) and `journalctl -u <service> -n 50 --no-pager`. Never attach to user `pts/*` sessions.
- **Inventory & Release Bumps**: When deploying gateway updates, verify release identifiers in `inventory/production/hosts.yml` (and `host_vars/*`) match the deployed artifacts.

## Code Conventions
- Maintain documentation integrity and keep existing comments.
- Keep functions modular and clearly typed.

## Permanent Mutation Testing Requirement (engineering requirement)

Targeted mutation testing is a permanent Homelab-AI engineering requirement, not limited to EW-01 or the current PR. Apply it to new and materially modified safety-critical behaviour throughout the repository.

### 10.1 Update authoritative engineering guidance

This section (AGENTS.md) is the authoritative engineering instruction. Mutation testing requirements are integrated here; do not create competing process documents.

### 10.2 Permanent mutation scope

At minimum, assess targeted mutations for:

- Production and protected-host fencing.
- Inventory opt-in.
- Authorization and policy enforcement.
- Ansible controller reconciliation authority.
- Evidence validation.
- Evidence freshness.
- Invocation identity.
- Tool invocation correctness.
- Exception and failure propagation.
- Schema validation.
- Check-mode safety.
- Evidence-path confinement.
- Credential handling.
- Endpoint identity validation.
- TLS certificate validation.
- Receipt signature verification.
- Resource admission.
- Reservation isolation.
- Lease fencing.
- Lease expiry.
- Idempotency conflicts.
- Cancellation.
- Process cleanup.
- Artifact integrity.
- Upgrade and rollback safety.

Use existing production behaviour and threat models to identify additional critical invariants.

### 10.3 Mutation execution requirements

For every designated critical mutation:

1. Establish a passing unmodified baseline.
2. Introduce one controlled defect in an isolated source copy.
3. Execute the relevant behavioural test.
4. Confirm that the test fails for the intended reason.
5. Restore the original implementation.
6. Confirm that the restored implementation passes.

Pin one clean source revision for the entire run, including restoration and
evidence collection. Bind failures to the exact test node, invariant identifier,
exception type and behavioral phase. Cleanup failures prevent a KILLED result.

Do not count unrelated compilation errors, fixture initialization failures, infrastructure failures or unrelated timeouts as successful detection.

Do not run intentionally weakened code against real infrastructure.

Do not commit mutated production source.

### 10.4 Acceptance threshold

Require 100% detection of designated safety-critical mutations.

An independently confirmed equivalent or inapplicable mutation may be excluded only with a documented technical disposition.

Do not remove a surviving mutation from the required set merely to achieve a passing score.

A surviving critical mutation must block the applicable acceptance gate.

### 10.5 CI integration

Implement a reproducible mutation-testing entry point using repository-standard tooling.

Use independently executable critical mutation suites rather than requiring expensive whole-repository mutation analysis for every PR.

Support:

- Focused checks for affected components.
- Mandatory critical-invariant checks.
- Broader scheduled qualification.
- Machine-readable results.
- Exact commit and test identity.
- Bounded execution.
- Isolation.
- Deterministic restoration.

Prevent ordinary changes from silently disabling or weakening mutation gates.
Run critical mutations independently of release authorization checks. A failed
authorization check must still block release and promotion.

A critical gate that cannot run must be marked BLOCKED or NOT ESTABLISHED, not VERIFIED.

## Agentic ITSM Execution Protocol (mandatory)

The `agentic-itsm` control plane is live at `http://10.0.8.60:8420`
(PostgreSQL 17 + pgvector state engine on `itsm-pg-01`, VLAN 2). The service
exposes `GET /healthz`, `GET /readyz`, `POST /webhooks/alertmanager`, and a
Streamable HTTP MCP endpoint at `/mcp` (registered in `.mcp.json`). All
database credentials and the JWT secret are injected via `/run/`
tmpfs secret files — never commit tokens, JWTs, or DSNs with embedded passwords
to Git.

Every agent harness must follow this protocol before investigating or remediating
an incident:

1. **Read First:** Call `get_incident_projection(incident_id)` via the MCP
   endpoint (auth: `Authorization: Bearer <ITSM_AGENT_TOKEN>`) before
   investigating. Never dump unbounded logs into context; the projection is
   token-capped (`summary_budget <= 2400` chars, `recent_actions <= 5`).

2. **Lease Before Mutation:** Call `acquire_resource_lease` with a scoped
   `resource_id` and a deterministic `idempotency_key` before restarting
   workers, draining gateways, or opening PRs. Only roles `observer` may not
   acquire leases; `remediator`, `deployer`, `triage`, `migrator`, `app` may.
   The call returns a monotonic `fencing_token`; exactly one lease is granted
   per active `resource_id` (mutual exclusion enforced by a partial unique
   index).

3. **Verify Before Close:** Every remediation must submit a structured
   `HypothesisContract` plus `VerificationProbe`s via
   `submit_hypothesis_for_verification`. Agents must never mark incidents closed
   manually. The outbox verifier polls `controlplane.verification.requested`
   with `FOR UPDATE SKIP LOCKED`, runs deterministic probes (promql /
   `http_health` / allowlisted `systemd_active`), and transitions the incident
   `VERIFYING` -> `CLOSED` (pass), `INVESTIGATING` (retry), or `ESCALATED`
   (circuit breaker after `max_attempts`, emits `human.escalation`).

Mint short-lived role-scoped JWTs with
`services/agentic-itsm/scripts/mint_agent_token.py` (roles: `observer`,
`remediator`, `deployer`), reading `ITSM_JWT_SECRET` from the environment or
`/run/aihost-controlplane/agentic-itsm.env`. Inject the resulting token as
`Authorization: Bearer <TOKEN>`; never write it to `.mcp.json`, `AGENTS.md`, or
Git history.

Alertmanager (`127.0.0.1:9093`, when commissioned) forwards `critical`/
`warning`/`high` alerts to `http://10.0.8.60:8420/webhooks/alertmanager`
(bearer token via `/run/aihost-controlplane/itsm-webhook.token`,
`send_resolved: false`).

