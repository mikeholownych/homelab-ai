# Gateway dependency preflight addendum

**Evidence cut:** 2026-12-06 19:27 UTC

The no-dependency-install constraint conflicted with the 19:33 MS-S1 reconciliation: the pinned new release directory had no existing `venv/bin/python3`, so the gateway role would create the venv and install the dependency lock. The MS-S1 desired release remains the new content-addressed artifact, but the installation is not authorized under the current constraint.

`playbooks/inference.yml` now has a pre-task that checks the pinned gateway release venv before any host roles run and fails with `changed=0` if the environment is absent. This leaves the timer enabled and records an explicit blocked reconciliation instead of installing dependencies. The current 5820 venv exists, so its next run passes this guard. The separate 5820 retirement-list fix is included in the source commit; its current worker unit is excluded from legacy cleanup.

Validation from mike-dev:

- `tests/test_inventory.py tests/test_reconcile_reload_gates.py`: 24 passed, 2 subtests passed.
- Ansible syntax checks passed for `inference.yml` and `reconcile.yml`.
- Read-only `inference.yml --check --diff --limit ai-ms-s1-max-01 --tags orchestrator` reached the guard, reported the absent venv, failed before host roles, and showed `changed=0`, `unreachable=0`.
- The same check-mode path on 5820 is expected to pass the venv gate; no host write or gateway deployment was run as part of this guard validation.

The controller snapshot is still the prior pin at this evidence cut. It must be handed off to the pushed guard commit before the 19:33 timer, using the documented controller procedure. That scheduled MS-S1 run will then fail closed before changing host configuration. This does not establish release parity; MS-S1 remains on `7ebc19e`. The support verdict remains **PARTIALLY SUPPORTED**.

Exact dependency decision still needed: authorize the pinned per-release dependency install in a controlled release window, or keep the no-install constraint and leave MS-S1 on the old release until a prebuilt dependency environment is made available through the approved source-of-truth process. No host rollback or timer pause was performed.
