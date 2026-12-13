# Structural cleanup and maintenance contract

Baseline `5d534391f2384831a7031a590883df5e83621034`. The tracked path and import audit covers all playbooks, roles, tasks, filters, gateway, runtime, observability, tests, workflows and the reliability spec. No active Ansible or runtime import resolves to a numbered phase. Commission's phase1_acceptance.json is a live checkpoint and stays in place. The workflow calls make quality, which indirectly runs the historical runner via make test.

## Retire from the working tree

* Obsolete standalone experiments are phase0/, phase1/, phase2/, phase3/, phase4/, phase5/, phase6/, phase7/, phase8/, phase9/, phase10/, phase11/, phase12/, phase13/ and phase14/. Their autonomous_engineering imports depend on earlier experiment trees only. Archive every tracked file under its original name with scripts/run-phase-tests.sh and tests/test_phase_isolation.py in evidence/sealed-experiments.tar.gz before removal. Verify bytes against Git and preserve modes. Keep existing evidence/ and root reports untouched.
* Remove the phase-only Makefile test-phases recipe and pytest.ini exclusion. Replace isolation checks with archive and active-layout tests in tests/test_maintenance.py. Update tests/test_no_secrets.py to cover active paths including tasks and filters. No production role migration is required. Retain conftest.py, requirements.yml and other scripts/playbooks including scripts/worker_watchdog.py, which still has a systemd template and research consumers.
* Restore historical files only into an empty offline checkout of the baseline. No extraction or execution occurs during deployment.

## Acceptance

Make status reads both gateways, worker states, leases, golden pins and controller timers without changing admission. Deploy validates approved inventory and digest, runs the existing fenced transaction and checks health and promotion before restoring timers. Recover takes the shared host lock and runs one scheduled recovery tick without reserving a manual lease. Both commands reject unknown hosts. Verify runs offline syntax, lint, secret, pytest and whitespace gates with no provisioning. Only a successful verification and commit permit a controller snapshot refresh. Preserve both watchdog targets and avoid live worker changes.
