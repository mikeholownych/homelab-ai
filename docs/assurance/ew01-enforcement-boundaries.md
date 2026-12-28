# EW-01 enforcement boundaries

| Boundary | Execution authority | Behavioural evidence |
|---|---|---|
| CTL-01 schema | Controller validator, local connection, controller Ansible interpreter and repository schema | Direct schema test and production-role `test_schema_boundary` |
| CTL-02 freshness | Controller local validator, controller clock and configured TTL | Direct freshness test and production-role `test_freshness_boundary` |
| CTL-03 invocation | Controller local validator, controller-generated invocation ID | Direct invocation test and production-role `test_invocation_boundary` |
| CTL-04 identity | Controller local validator, inventory hostname and expected hostname | Direct identity test and production-role `test_identity_boundary` |
| CTL-05 replay | Controller-generated invocation ID and per-invocation evidence path | Direct replay test and production-role concurrent invocation test |
| CTL-06 diagnostic outcome | Production role assertion on controller, using actual registered worker command result | Production-role `test_controller_rejects_diagnostic_execution_failure`, additional rc 3/7, rc 1 and invalid rc 0 tests |
| Worker evidence | Installed worker doctor and worker validator, supplementary only | Doctor unit and direct integration tests |
| Qualification and admission | Production role set_fact, reset before each run, qualification conditional on validated current report | Production-role `test_qualification_boundary` and `test_check_mode_boundary`; admission remains disabled |

The role integration fixture copies the role into a temporary tree and replaces
only its doctor source. Real copy, command, slurp, delegation, assertions and
qualification tasks run with disposable installation and evidence paths. The
fixture exercises controller and worker filesystem locations separately.
Controller checks delegate to localhost with local connection and become false,
using `ansible_playbook_python` and the role's controller files. The expected
identity and invocation come from controller inventory and generated facts.
These tests establish local orchestration behavior. Live worker qualification,
remote transport and production admission remain unestablished.
