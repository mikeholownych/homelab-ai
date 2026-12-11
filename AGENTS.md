# Project Guidelines & Agent Instructions

## Strict Execution & Token Guardrails (HIGHEST PRIORITY)
1. **Hard ban on full-suite runs by default**: NEVER run `make test`, `make quality`, or unbounded `.venv/bin/pytest` (container baseline harnesses take >15 minutes). Run ONLY the single targeted test file (`.venv/bin/pytest tests/unit/test_<name>.py -q --tb=short`) unless the user explicitly writes `run full suite` or `run make quality`.
2. **One bounded step per turn**: Never run multi-hour qualification ramps or wait/poll in a loop for `systemd` reconciliation timers (`flock`) to settle. Check host/service state once; if reconciliation is active, report it and STOP immediately.
3. **Never compete with scheduled reconciliation**: Do not trigger ad-hoc deployments while a scheduled reconciliation timer is active unless explicitly instructed.
4. **Zero status recaps**: Do not restate prior cluster history, context limits, or previous turn summaries. Output only:
   - Changed files + diff summary
   - Exact verification command run + pass/fail result
   - Single immediate next action
5. **Untracked artifacts**: Leave pre-existing untracked evidence reports and JSON bundles untouched unless instructed to clean them.

## Commands
- **Targeted Tests (Default)**: `.venv/bin/pytest tests/unit/ -q --tb=short` or `.venv/bin/pytest tests/unit/<file>.py -q --tb=short`
- **Observability Tests**: `.venv/bin/pytest tests/test_observability_as_code.py -q` and `promtool check rules` / `promtool test rules`
- **Dashboard Sync**: `python3 observability/tools/build_dashboards.py`
- **Lint & Syntax**: `make lint` (`yamllint .` / `ansible-lint .`) and `make syntax`
- **Environment Setup**: `make bootstrap-tools` (only if `.venv` is missing)

## Observability & Dashboard Conventions
- **Template Synchronization**: When modifying Grafana dashboards, NEVER edit only the static JSON or only the Jinja2 template. Always run `python3 observability/tools/build_dashboards.py` to keep `observability/grafana/dashboards/*` synced.
- **Zero/Idle Fallbacks**: Inference, worker, and gateway telemetry are sparse when idle. All PromQL queries must provide fallbacks (e.g., `or vector(0)`, `or (0 * sum by (...) (aihost_worker_info))`, or `label_replace(...)`).

## Deployment & Verification Guardrails
- **Service Verification**: After deploying or restarting services (`aihost-orchestrator-gateway`, `grafana`, `vllm`), run a single non-blocking check via `systemctl status <service>` and `journalctl -u <service> -n 50 --no-pager`. Never attach to user `pts/*` sessions.
- **Inventory & Release Bumps**: When deploying gateway updates, verify release identifiers in `inventory/production/hosts.yml` (or host vars) match the deployed artifacts.

## Code Conventions
- Maintain documentation integrity and keep existing comments.
- Keep functions modular and clearly typed.
