# EW-01 critical invariant registry

The executable registry in `scripts/mutation_test.py` is authoritative. A row identifies the exact behavioural test and mutation target. Results require a healthy baseline, intended structured failure and verified restoration.

| Mutation | Invariant | Target | Test |
|---|---|---|---|
| `EW-02.1-schema-validation` | `EW02_SCHEMA` | `roles/agent_worker/files/agent_worker_doctor.py` | `tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_schema_validation_rejects_invalid_schema` |
| `EW-02.2-freshness-check` | `EW02_EXPIRED` | `roles/agent_worker/files/agent_worker_doctor.py` | `tests/unit/test_agent_worker_doctor.py::FreshnessTests::test_expired_report_is_rejected` |
| `EW-02.3-invocation-binding` | `EW02_INVOCATION` | `roles/agent_worker/files/agent_worker_doctor.py` | `tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_validates_invocation_id` |
| `EW-02.4-stale-evidence` | `EW02_EXPIRED` | `roles/agent_worker/files/agent_worker_doctor.py` | `tests/unit/test_agent_worker_doctor.py::FreshnessTests::test_expired_report_is_rejected` |
| `EW-02.8-exit-codes` | `EW02_DIAGNOSTIC` | `roles/agent_worker/files/agent_worker_doctor.py` | `tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_rejects_diagnostic_failure` |
| `EW-02.7-ssh-version` | `EW02_SSH_VERSION` | `roles/agent_worker/files/agent_worker_doctor.py` | `tests/unit/test_agent_worker_doctor.py::ToolVersionTests::test_ssh_uses_minus_v_not_dash_version` |
| `EW-02.5-protected-host` | `EW02_PROTECTED_HOST` | `roles/agent_worker/tasks/main.yml` | `tests/integration/test_agent_worker_integration.py::TestProtectedOverlappingHosts::test_inference_host_is_rejected` |
| `EW-02.6-enrollment-optin` | `EW02_ENROLLMENT` | `roles/agent_worker/tasks/main.yml` | `tests/integration/test_agent_worker_integration.py::TestExplicitEnvironment::test_production_environment_is_rejected` |
| `EW-02.9-hostname-bypass` | `EW02_HOSTNAME` | `roles/agent_worker/files/agent_worker_doctor.py` | `tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_validates_hostname_identity` |
| `EW-02.10-resource-threshold` | `EW02_RESOURCE` | `roles/agent_worker/files/agent_worker_doctor.py` | `tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_resource_threshold_override_is_negative_readiness` |
| `EW-02.11-mandatory-skip` | `EW02_MANDATORY_SKIP` | `roles/agent_worker/files/agent_worker_doctor.py` | `tests/unit/test_agent_worker_doctor.py::ReadinessQualificationTests::test_skip_on_mandatory_check_blocks_qualification` |
| `EW-02.10-hostname-identity` | `EW02_HOSTNAME` | `roles/agent_worker/files/agent_worker_doctor.py` | `tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_validates_hostname_identity` |
| `CTL-01-controller-schema-validation` | `CTL01_SCHEMA` | `roles/agent_worker/files/validate_doctor_report_controller.py` | `tests/integration/test_agent_worker_integration.py::TestControllerSchemaValidation::test_controller_rejects_invalid_evidence` |
| `CTL-02-freshness-enforcement` | `CTL02_FRESHNESS` | `roles/agent_worker/files/validate_doctor_freshness_controller.py` | `tests/integration/test_agent_worker_integration.py::TestControllerFreshnessValidation::test_controller_rejects_at_expiration_boundary` |
| `CTL-03-invocation-binding` | `CTL03_INVOCATION` | `roles/agent_worker/files/validate_doctor_invocation_controller.py` | `tests/integration/test_agent_worker_integration.py::TestControllerInvocationValidation::test_controller_rejects_incorrect_invocation_id` |
| `CTL-04-identity-binding` | `CTL04_IDENTITY` | `roles/agent_worker/files/validate_doctor_identity_controller.py` | `tests/integration/test_agent_worker_integration.py::TestControllerIdentityValidation::test_controller_rejects_hostname_mismatch` |
| `CTL-05-replay-protection` | `CTL05_REPLAY` | `roles/agent_worker/files/validate_doctor_invocation_controller.py` | `tests/integration/test_agent_worker_integration.py::TestControllerReplayProtection::test_controller_rejects_evidence_from_previous_invocation` |
| `CTL-06-orchestration-gating` | `CTL06_DIAGNOSTIC_RC_REJECTED` | `roles/agent_worker/tasks/main.yml` | `tests/integration/test_agent_worker_integration.py::TestControllerOrchestrationGating::test_controller_rejects_diagnostic_execution_failure` |
| `CTL-schema-orchestration` | `CTL_SCHEMA_ORCHESTRATION` | `roles/agent_worker/tasks/main.yml` | `tests/integration/test_agent_worker_integration.py::TestControllerOrchestrationGating::test_schema_boundary` |
| `CTL-freshness-orchestration` | `CTL_FRESHNESS_ORCHESTRATION` | `roles/agent_worker/tasks/main.yml` | `tests/integration/test_agent_worker_integration.py::TestControllerOrchestrationGating::test_freshness_boundary` |
| `CTL-invocation-orchestration` | `CTL_INVOCATION_ORCHESTRATION` | `roles/agent_worker/tasks/main.yml` | `tests/integration/test_agent_worker_integration.py::TestControllerOrchestrationGating::test_invocation_boundary` |
| `CTL-identity-orchestration` | `CTL_IDENTITY_ORCHESTRATION` | `roles/agent_worker/tasks/main.yml` | `tests/integration/test_agent_worker_integration.py::TestControllerOrchestrationGating::test_identity_boundary` |
| `EC-sort` | `EC_CANON_SORT` | `tools/ec1/canonical.py` | `tests/unit/test_ec1_contract.py::test_sort_invariant` |
| `EC-digest` | `EC_DIGEST` | `tools/ec1/canonical.py` | `tests/unit/test_ec1_contract.py::test_digest_invariant` |
| `EC-required_security` | `EC_REQUIRED_LIMITS` | `schemas/ec1/submit-job.schema.json` | `tests/unit/test_ec1_contract.py::test_required_security_invariant` |
| `EC-unknown_security` | `EC_UNKNOWN_FIELD` | `schemas/ec1/submit-job.schema.json` | `tests/unit/test_ec1_contract.py::test_unknown_security_invariant` |
| `EC-constraint` | `EC_LIMIT_BOUND` | `schemas/ec1/submit-job.schema.json` | `tests/unit/test_ec1_contract.py::test_constraint_invariant` |
| `EC-mapping` | `EC_MAPPING` | `tools/ec1/qualify.py` | `tests/unit/test_ec1_contract.py::test_mapping_invariant` |
| `EC-envelope_mapping` | `EC_ENVELOPE_MAPPING` | `schemas/ec1/protocol-envelope.schema.json` | `tests/unit/test_ec1_contract.py::test_envelope_mapping_invariant` |
| `EC-scenarios` | `EC_REPLAY_SCENARIO` | `schemas/ec1/fixtures/replayed_lease.json` | `tests/unit/test_ec1_contract.py::test_scenarios_invariant` |
| `EC-cancellation_fence` | `EC_CANCEL_FENCE` | `tools/ec1/rules.py` | `tests/unit/test_ec1_contract.py::test_cancellation_fence_invariant` |
| `EC-event_chain` | `EC_EVENT_CHAIN` | `tools/ec1/rules.py` | `tests/unit/test_ec1_contract.py::test_event_chain_invariant` |
| `EC-artifact_integrity` | `EC_ARTIFACT_INTEGRITY` | `tools/ec1/rules.py` | `tests/unit/test_ec1_contract.py::test_artifact_integrity_invariant` |
| `EC-consumed_lease` | `EC_LEASE_CONSUMED` | `tools/ec1/rules.py` | `tests/unit/test_ec1_contract.py::test_consumed_lease_invariant` |
| `EC-stale_epoch` | `EC_STALE_EPOCH` | `tools/ec1/rules.py` | `tests/unit/test_ec1_contract.py::test_stale_epoch_invariant` |
| `EC-artifact_token` | `EC_ARTIFACT_TOKEN` | `schemas/ec1/artifact-receipt.schema.json` | `tests/unit/test_ec1_contract.py::test_artifact_token_invariant` |
| `EC-lease` | `EC_LEASE_FENCE` | `tools/ec1/rules.py` | `tests/unit/test_ec1_contract.py::test_lease_invariant` |
| `EC-idempotency` | `EC_IDEMPOTENCY` | `tools/ec1/rules.py` | `tests/unit/test_ec1_contract.py::test_idempotency_invariant` |
| `EC-cancel` | `EC_CANCEL_ORDER` | `tools/ec1/rules.py` | `tests/unit/test_ec1_contract.py::test_cancel_invariant` |
| `EC-unknown_effects` | `EC_UNKNOWN_EFFECTS` | `tools/ec1/rules.py` | `tests/unit/test_ec1_contract.py::test_unknown_effects_invariant` |
| `HARNESS-lifecycle` | `HARNESS_LIFECYCLE` | `scripts/mutation_test.py` | `tests/unit/test_offline_custody_controls.py::test_error_lifecycle_invariant` |
| `HARNESS-cleanup` | `HARNESS_CLEANUP_FAIL_CLOSED` | `scripts/mutation_test.py` | `tests/unit/test_offline_custody_controls.py::test_cleanup_failure_cannot_be_killed` |
| `HARNESS-source` | `HARNESS_EXACT_SOURCE` | `scripts/mutation_test.py` | `tests/unit/test_offline_custody_controls.py::test_dirty_source_invariant` |
| `CTL-qualification-orchestration` | `CTL_QUALIFICATION_GATE` | `roles/agent_worker/tasks/main.yml` | `tests/integration/test_agent_worker_integration.py::TestControllerOrchestrationGating::test_qualification_boundary` |
| `CTL-check_mode-orchestration` | `CTL_CHECK_MODE` | `roles/agent_worker/tasks/main.yml` | `tests/integration/test_agent_worker_integration.py::TestControllerOrchestrationGating::test_check_mode_boundary` |
| `CTL-controller-schema-source` | `CTL_CONTROLLER_SCHEMA_SOURCE` | `roles/agent_worker/tasks/main.yml` | `tests/integration/test_agent_worker_integration.py::TestControllerOrchestrationGating::test_worker_cannot_replace_controller_validation` |
| `CTL-controller-delegation` | `CTL_CONTROLLER_DELEGATION` | `roles/agent_worker/tasks/main.yml` | `tests/integration/test_agent_worker_integration.py::TestControllerOrchestrationGating::test_controller_delegation` |
