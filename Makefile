VENV_DIR ?= .venv
PYTHON_BIN ?= python3
export PATH := $(CURDIR)/$(VENV_DIR)/bin:$(PATH)
VENV_PYTHON := $(VENV_DIR)/bin/python
PIP := $(VENV_PYTHON) -m pip
ANSIBLE_PLAYBOOK := $(VENV_DIR)/bin/ansible-playbook
ANSIBLE_LINT := $(VENV_DIR)/bin/ansible-lint
ANSIBLE_GALAXY := $(VENV_DIR)/bin/ansible-galaxy
PYTEST := PYTHONHASHSEED=0 PY_COLORS=0 $(VENV_DIR)/bin/pytest
YAMLLINT := $(VENV_DIR)/bin/yamllint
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

.PHONY: bootstrap-tools lint syntax test check tuning-smoke idempotency quality

bootstrap-tools:
	$(PYTHON_BIN) -m venv $(VENV_DIR)
	$(PIP) install --require-hashes -r requirements.txt -r requirements-quality.lock
	$(ANSIBLE_GALAXY) collection install -r requirements.yml

lint: bootstrap-tools
	$(YAMLLINT) .
	$(ANSIBLE_LINT) .

syntax: bootstrap-tools
	set -eu; for playbook in $(PLAYBOOKS); do ANSIBLE_CONFIG=ansible.cfg $(ANSIBLE_PLAYBOOK) --syntax-check $$playbook; done

test: bootstrap-tools
	$(PYTEST) -q

check: bootstrap-tools
	@echo "Running localhost-safe Ubuntu 24.04 contract check mode; this validates baseline and observability wiring and does not assert host convergence."
	ANSIBLE_CONFIG=ansible.cfg $(ANSIBLE_PLAYBOOK) -i tests/fixtures/inventory/healthy.yml --check tests/integration/baseline_os.yml
	ANSIBLE_CONFIG=ansible.cfg $(ANSIBLE_PLAYBOOK) -i tests/fixtures/inventory/healthy.yml --check tests/integration/observability_gate_check.yml

tuning-smoke: bootstrap-tools
	@echo "Running read-write OS tuning convergence against this machine (installs helpers under /usr/local/libexec, writes state under /var/lib/aihost)."
	$(ANSIBLE_PLAYBOOK) -i tests/fixtures/inventory/healthy.yml tests/integration/os_tuning_smoke.yml

tuning-idempotency: tuning-smoke
	@echo "Re-running tuning convergence and requiring a byte-stable second pass."
	scripts/check-tuning-idempotency

idempotency: bootstrap-tools
	$(DOCKER_HARNESS_TIMEOUT) $(VENV_PYTHON) $(BASELINE_CONTAINER_HARNESS) --release noble --mode idempotency --timeout 900
	$(DOCKER_HARNESS_TIMEOUT) $(VENV_PYTHON) $(BASELINE_CONTAINER_HARNESS) --release resolute --mode idempotency --timeout 900

quality: lint test syntax check idempotency tuning-idempotency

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
