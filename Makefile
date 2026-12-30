VENV_DIR ?= .venv
PYTHON_BIN ?= python3
export AIHOST_VENV_DIR := $(abspath $(VENV_DIR))
export PATH := $(abspath $(VENV_DIR))/bin:$(PATH)
VENV_PYTHON := $(VENV_DIR)/bin/python
PIP := $(VENV_PYTHON) -m pip
ANSIBLE_PLAYBOOK := $(VENV_DIR)/bin/ansible-playbook
ANSIBLE_LINT := $(VENV_DIR)/bin/ansible-lint
ANSIBLE_GALAXY := $(VENV_DIR)/bin/ansible-galaxy
PYTEST := PYTHONHASHSEED=0 PY_COLORS=0 $(VENV_DIR)/bin/pytest
YAMLLINT := $(VENV_DIR)/bin/yamllint
GATEWAY_TEST_ENV := $(abspath $(VENV_DIR))-gateway-test
GATEWAY_TEST_PYTHON ?= $(GATEWAY_TEST_ENV)/bin/python
GATEWAY_PRODUCTION_PYTHON ?= python3.14
GITLEAKS ?= gitleaks
PROMTOOL ?= promtool
# Optional low-friction guardrails. Run automatically when the tool is present on
# PATH (or in .venv/bin via the prepended PATH), otherwise skip with a note.
RUFF := $(shell command -v ruff 2>/dev/null)
SHELLCHECK := $(shell command -v shellcheck 2>/dev/null)
SHELL_FILES := $(wildcard scripts/*.sh roles/*/files/*.sh)
# High-signal rule set only: syntax/runtime errors, undefined names, async pitfalls,
# blind excepts. Broad style rules are deliberately excluded to avoid false positives.
RUFF_SELECT := E9,F,ASYNC,BLE
SHELLCHECK_SELECT := -i SC2086,SC2094
# Harness budget (--timeout 900: a cold image build plus four convergence runs, measured 444 s with a cached image)
# plus its two 120 s cleanup calls and a margin, so the harness always cleans up first.
DOCKER_HARNESS_TIMEOUT := timeout -k 10s 1170s
BASELINE_CONTAINER_HARNESS := tests/integration/baseline_container_harness.py

PLAYBOOKS := \
	playbooks/bootstrap.yml \
	playbooks/baseline.yml \
	playbooks/site.yml \
	playbooks/drift-check.yml \
	playbooks/patch.yml \
	playbooks/upgrade.yml \
	playbooks/validate.yml \
	playbooks/agent_worker.yml \
	playbooks/benchmark.yml \
	playbooks/facts-export.yml \
	playbooks/reboot-verify.yml \
	playbooks/commission.yml \
	playbooks/inference.yml \
	playbooks/gateway_telemetry.yml \
	playbooks/candidate.yml \
	playbooks/controller_candidate_transaction.yml \
	playbooks/qualification_recovery_contract.yml \
	playbooks/verify_candidate_restoration.yml \
	playbooks/candidate_drill_barrier.yml \
	playbooks/vault-backup-controller.yml \
	playbooks/vault-platform-credentials.yml \
	playbooks/vault-post-init.yml \
	playbooks/vault-server.yml

.PHONY: bootstrap-tools lint lint-python lint-shell syntax test check tuning-smoke tuning-idempotency idempotency quality epq ci-local

bootstrap-tools:
	$(PYTHON_BIN) -m tools.ada.incident_guard
	$(PYTHON_BIN) -m venv $(VENV_DIR)
	$(PIP) install --require-hashes -r requirements.txt -r requirements-quality.lock
	$(VENV_PYTHON) scripts/install-ansible-collections.py

lint: bootstrap-tools lint-python lint-shell
	$(YAMLLINT) .
	$(ANSIBLE_LINT) .

lint-python:
ifeq ($(RUFF),)
	@echo "[skip] ruff not installed; skipping Python lint"
else
	$(RUFF) check --select $(RUFF_SELECT) .
endif

lint-shell:
ifeq ($(SHELLCHECK),)
	@echo "[skip] shellcheck not installed; skipping shell lint"
else ifeq ($(SHELL_FILES),)
	@echo "[skip] no shell files found; skipping shell lint"
else
	$(SHELLCHECK) $(SHELLCHECK_SELECT) $(SHELL_FILES)
endif

syntax: bootstrap-tools
	set -eu; for playbook in $(PLAYBOOKS); do ANSIBLE_CONFIG=ansible.cfg $(ANSIBLE_PLAYBOOK) --syntax-check $$playbook; done

test: bootstrap-tools
	$(PYTEST) -q

check: bootstrap-tools
	@echo "Running localhost-safe Ubuntu 24.04 contract check mode; this validates baseline and observability wiring and does not assert host convergence."
	ANSIBLE_CONFIG=ansible.cfg $(ANSIBLE_PLAYBOOK) -i tests/fixtures/inventory/healthy.yml --check tests/integration/baseline_os.yml
	ANSIBLE_CONFIG=ansible.cfg $(ANSIBLE_PLAYBOOK) -i tests/fixtures/inventory/healthy.yml --check tests/integration/observability_gate_check.yml

tuning-smoke: bootstrap-tools
	@echo "Running OS tuning discovery and evidence smoke with policy mutations disabled."
	$(ANSIBLE_PLAYBOOK) -i tests/fixtures/inventory/healthy.yml tests/integration/os_tuning_smoke.yml

tuning-idempotency: tuning-smoke
	@echo "Checking disposable memory policy enforcement and a byte-stable second pass."
	scripts/check-tuning-idempotency

idempotency: bootstrap-tools
	$(DOCKER_HARNESS_TIMEOUT) $(VENV_PYTHON) $(BASELINE_CONTAINER_HARNESS) --release noble --mode idempotency --timeout 900
	$(DOCKER_HARNESS_TIMEOUT) $(VENV_PYTHON) $(BASELINE_CONTAINER_HARNESS) --release resolute --mode idempotency --timeout 900

quality: lint test syntax check idempotency tuning-idempotency

# Bounded EPQ-1.0 gate: release integrity, assurance state and the exact
# targeted test set. Never runs the container/convergence harnesses.
epq:
	@bundle=$$($(VENV_PYTHON) -c 'from scripts.assurance_case import ROOT, latest_manifest; print(latest_manifest(ROOT).parent)') && \
		test -n "$$bundle" && $(VENV_PYTHON) scripts/release-bundle.py verify-bundle --bundle "$$bundle" && \
		$(VENV_PYTHON) scripts/release-bundle.py verify-release-pin --bundle "$$bundle"
	$(VENV_PYTHON) scripts/assurance_case.py validate
	$(VENV_PYTHON) scripts/assurance_case.py verify
	$(PYTEST) tests/test_system_spec.py tests/test_release_manifest.py tests/test_assurance_case.py \
		tests/test_gateway_release_identity.py tests/test_model_registry_contract.py \
		tests/test_documentation_contract.py -q --tb=short

# Exact local equivalents of the five GitHub Actions checks in quality.yml and
# fast-gate.yml. Run on a clean committed tree so the generated-diff and
# release-candidate source-identity checks match CI.
ci-local:
	@set -eu; \
	echo "==> [1/5] quality.yml: repository quality (make quality)"; \
	AIHOST_HARNESS_PREBUILT=1 $(MAKE) quality; \
	echo "==> [2/5] quality.yml: gateway protocol and failure qualification"; \
	if [ ! -x $(GATEWAY_TEST_ENV)/bin/python ]; then \
		python3 -m venv $(GATEWAY_TEST_ENV); \
		$(GATEWAY_TEST_ENV)/bin/python -m pip install --require-hashes --only-binary=:all: -r requirements-gateway-test.lock; \
	fi; \
	GATEWAY_TEST_PYTHON=$(GATEWAY_TEST_PYTHON) sh scripts/check-gateway-quality; \
	prod_dir=$$(mktemp -d "$${TMPDIR:-/tmp}/aihost-gateway-prod.XXXXXXXX"); \
	trap 'rm -rf "$$prod_dir"' EXIT; \
	$(GATEWAY_PRODUCTION_PYTHON) -m venv "$$prod_dir/venv"; \
	"$$prod_dir/venv/bin/python" -m pip install --require-hashes --only-binary=:all: -r roles/orchestrator_gateway/files/gateway-requirements.lock; \
	"$$prod_dir/venv/bin/python" -m pip check; \
	"$$prod_dir/venv/bin/python" -B -m tests.gateway_production_auth_probe; \
	echo "==> [3/5] quality.yml: working-tree secret scan (gitleaks)"; \
	scan_dir="$$prod_dir/secret-scan"; \
	mkdir -p "$$scan_dir"; \
	git ls-files -z > "$$prod_dir/secret-files.list"; \
	tar -cf "$$prod_dir/secret-files.tar" --null -T "$$prod_dir/secret-files.list"; \
	tar -xf "$$prod_dir/secret-files.tar" -C "$$scan_dir"; \
	( cd "$$scan_dir" && $(GITLEAKS) dir . --config .gitleaks.toml --no-banner --redact --exit-code 1 ); \
	echo "==> [4/5] fast-gate.yml: Fast repository checks"; \
	$(MAKE) syntax; \
	ANSIBLE_CONFIG=ansible.cfg $(ANSIBLE_PLAYBOOK) --syntax-check playbooks/rotate_tokens.yml; \
	$(VENV_PYTHON) -m pip install --require-hashes -r requirements-gateway-test.lock; \
	$(VENV_PYTHON) observability/tools/build_dashboards.py; \
	git diff --exit-code; \
	$(PROMTOOL) check rules observability/prometheus/rules/aihost.rules.yml; \
	bundle=$$($(VENV_PYTHON) -c 'from scripts.assurance_case import ROOT, latest_manifest; print(latest_manifest(ROOT).parent)'); \
	test -n "$$bundle"; \
	$(VENV_PYTHON) scripts/release-bundle.py verify-bundle --bundle "$$bundle"; \
	$(VENV_PYTHON) scripts/release-bundle.py verify-release-pin --bundle "$$bundle"; \
	$(VENV_PYTHON) scripts/verify-release-manifest.py; \
	$(VENV_PYTHON) scripts/assurance_case.py validate; \
	$(VENV_PYTHON) scripts/assurance_case.py verify; \
	$(VENV_PYTHON) scripts/assurance_case.py render-tracker; \
	git diff --exit-code -- assurance docs/assurance; \
	PYTHONHASHSEED=0 PY_COLORS=0 $(VENV_DIR)/bin/pytest tests/test_*.py -q --tb=short -m 'not hardware and not integration and not slow' -k 'not test_docker_users_group_transition_probe_passes'; \
	echo "==> [5/5] fast-gate.yml: Release candidate SBOM and provenance"; \
	tmp=$$(mktemp -d "$${TMPDIR:-/tmp}/aihost-release-candidate.XXXXXXXX"); \
	trap 'rm -rf "$$prod_dir" "$$tmp"' EXIT; \
	sha=$$(git rev-parse HEAD); \
	rid="ci-candidate-sha256-$$(printf '%s' "$$sha" | sha256sum | cut -d' ' -f1)"; \
	$(VENV_PYTHON) scripts/release-bundle.py --root . build --output "$$tmp/release-candidate" --release-id "$$rid" --created-at "$$(date -u +%Y-%m-%dT%H:%M:%SZ)"; \
	$(VENV_PYTHON) scripts/release-provenance.py --root . --bundle "$$tmp/release-candidate" --output "$$tmp/release-provenance.json"

.PHONY: deploy
deploy: export HOST := $(value HOST)
deploy:
	@scripts/deploy-host.sh "$$HOST"

# Read-only controller and fleet summary.
.PHONY: status recover verify
status:
	@systemctl --user show -p Id -p UnitFileState -p ActiveState -p Result aihost-reconcile.timer \
		aihost-reconcile-ai-ms-s1-max-01.timer aihost-watchdog.timer aihost-watchdog.service
	@timeout 120s $(ANSIBLE_PLAYBOOK) playbooks/status.yml

# Run one watchdog tick under the same host lock as the scheduled writer.
recover: export HOST := $(value HOST)
recover:
	@set -eu; root="$$HOME/.local/share/aihost/reconcile/lock"; \
	case "$$HOST" in ai-5820-01) ;; ai-ms-s1-max-01) root="$$root/$$HOST" ;; \
	*) echo 'Specify a production HOST' >&2; exit 2 ;; esac; \
	flock -n "$$root/ansible-snapshot.lock" timeout --kill-after=15s 900s \
		$(ANSIBLE_PLAYBOOK) playbooks/recover.yml --limit "$$HOST" -e deploy_mode=scheduled

# Offline gates only. Use the provisioned virtualenv without package downloads.
verify:
	@set -e; for playbook in $(PLAYBOOKS) playbooks/recover.yml playbooks/reconcile-controller.yml \
		playbooks/reconcile.yml playbooks/status.yml; do $(ANSIBLE_PLAYBOOK) --syntax-check "$$playbook"; done
	$(ANSIBLE_LINT) .
	$(YAMLLINT) .
	gitleaks git --staged --redact --no-banner
	@set -eu; mkdir -p .ansible; scan=$$(mktemp -d .ansible/scan.XXXXXXXX); \
	trap 'rm -rf "$$scan"' EXIT; git ls-files -z > "$$scan.list"; \
	tar -cf "$$scan.tar" --null -T "$$scan.list"; tar -xf "$$scan.tar" -C "$$scan"; \
	rm -f "$$scan.tar" "$$scan.list"; (cd "$$scan" && gitleaks dir . --config .gitleaks.toml --redact --no-banner)
	$(PYTEST) tests -q --tb=short
	git diff --check
	git diff --cached --check

.PHONY: install-hooks
install-hooks:
	git config --local core.hooksPath .githooks

.PHONY: canary-image
canary-image: export CANARY_IMAGE := $(value IMAGE)
canary-image:
	@scripts/canary-worker-image "$$CANARY_IMAGE"

# ADA requires independently supplied policy pins and local artifacts.
.PHONY: deps-verify deps-install-offline deps-audit deps-qualify
ADA_ARGS ?=
deps-verify:
	$(VENV_PYTHON) -m tools.ada verify $(ADA_ARGS)

deps-install-offline:
	$(VENV_PYTHON) -m tools.ada install --venv-dir "$(notdir $(VENV_DIR))" $(ADA_ARGS)

deps-audit:
	$(VENV_PYTHON) -m tools.ada sbom $(ADA_ARGS)

deps-qualify:
	$(VENV_PYTHON) -m tools.ada.qualify_mutations $(ADA_ARGS)
