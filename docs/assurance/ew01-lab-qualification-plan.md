# Proposed EW-01 lab qualification

Status BLOCKED pending explicit owner authorization. Proposed name
`ew01-lab-qualification-01` is a placeholder for owner-approved dedicated lab
inventory. No host is provisioned, enrolled or contacted by this plan.

## Prerequisites

The owner must approve the named host, network boundary, resource budget and
maintenance window. Ansible from mike-dev must manage all changes. Confirm
that the host is absent from inference, production, controller, vault and
ITSM groups. Require explicit lab metadata and both enrollment opt-ins.
Use an isolated identity and disposable evidence directory. Keep admission
false and remote routing disabled. Require passing offline gates and a
separately reviewed exact revision before any live qualification.

## Bounded procedure

1. Review the inventory diff and use `ansible-inventory -i <approved-inventory>
   --host ew01-lab-qualification-01` to inspect the approved target.
2. With separate authorization, run `ansible-playbook -i <approved-inventory>
   playbooks/agent_worker.yml --limit ew01-lab-qualification-01 --check`.
   Confirm no evidence or qualification is written.
3. With separate authorization for installation, run the same command without
   `--check` once. Require the current invocation ID, controller validation,
   fresh report, correct host and admission disabled.
4. Repeat once with a deliberately invalid disposable report through an
   approved isolated test mechanism. Require rejection at the intended
   controller boundary. Do not change production role code on the host.

Limit scope to one host, one diagnostic at a time, no inference or execution
jobs, and the role's configured resource checks. Stop on unexpected changes,
identity mismatch or failed cleanup. Preserve sanitized evidence and report
negative readiness without granting qualification.

The proposed host must meet the existing minimums of one CPU, 4 GiB memory
and 20 GiB free disk. These are admission observations, not permission to
allocate resources. Use the existing 3,600-second report TTL and 5-second
clock-skew limit. Run `TestControllerOrchestrationGating` and
`test_ec1_https.py` offline first. The live exercise requires separate
approval for the exact inventory, revision, evidence path and window.
The check-mode run must leave evidence unchanged. The normal run must record
the current invocation and leave admission disabled. A subsequent run must
reject any previous invocation's report. Stop if a role task attempts to
enable routing or admission.

## Rollback and cleanup

Before installation, use the approved controller inventory and a read-only
Ansible stat of every managed-node installation destination, including the
doctor, its schema and `validate_doctor_report.py`. The controller-only
validators run from the checkout and have no managed-node installation
destination. Record existence, type, ownership, mode and
content digest in the approved evidence location. Require every destination
to be unused. If any exists, stop until the owner approves a separate backup
and restoration procedure that preserves its bytes and metadata. Verify
restoration against the recorded digests before declaring rollback complete.

Use the reviewed Ansible rollback for only the approved lab host. Remove only
the run's disposable evidence and installed test files after recording their
digests. Disable both opt-ins, verify admission remains disabled, and return the
inventory to its approved state. Decommissioning and any infrastructure
changes require the owner's separate authorization.
