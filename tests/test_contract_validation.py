from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "schemas"
VALIDATION_FIXTURE = FIXTURE_DIR / "validation.valid.json"
ITSM_FIXTURE = FIXTURE_DIR / "itsm.valid.json"
EVIDENCE_FIXTURE = FIXTURE_DIR / "evidence.valid.json"


def load_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def run_contract_validator(contract_type: str, fixture_path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "scripts.validate_contract", contract_type, str(fixture_path)],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


class ContractSemanticValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.temp_dir = Path(directory.name)

    def assert_cli_rejects_change(self, kind, payload, section, field, value, diagnostic):
        path = self.temp_dir / f"{kind}.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        control = run_contract_validator(kind, path)
        self.assertEqual(control.returncode, 0, control.stderr)
        section[field] = value
        path.write_text(json.dumps(payload), encoding="utf-8")
        result = run_contract_validator(kind, path)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(diagnostic, result.stderr)

    def test_cli_rejects_correctness_failure_on_pass(self) -> None:
        card = load_json(FIXTURE_DIR / "benchmark.valid.json")
        reasons = [{"code": "CORRECTNESS_FAILURE", "detail": "invalid"}]
        self.assert_cli_rejects_change("benchmark", card, card["validity"], "reasons", reasons, "failure reasons")

    def test_cli_rejects_interrupted_pass(self) -> None:
        card = load_json(FIXTURE_DIR / "benchmark.valid.json")
        self.assert_cli_rejects_change("benchmark", card, card["validity"], "interrupted", True,
                                       "interrupted runs require validity.state INCOMPLETE")

    def test_cli_rejects_wrong_observed_model(self) -> None:
        card = load_json(FIXTURE_DIR / "benchmark.valid.json")
        self.assert_cli_rejects_change("benchmark", card, card["identity"], "model_observed", ["wrong-model"],
                                       "identity.model_observed must contain identity.model_expected")

    def test_cli_rejects_hidden_host_failure(self) -> None:
        from scripts.validate_contract import RECAP_COUNTER_KEYS

        payload = load_json(EVIDENCE_FIXTURE)
        host = dict.fromkeys(RECAP_COUNTER_KEYS, 0)
        host["ok"] = 1
        payload["run"] = {
            "directory_name": "2026-08-15T000000Z", "started_at": payload["generated_at"],
            "finished_at": payload["generated_at"], "inventory": "fixture", "playbook": "validate.yml",
            "limit": "first", "lock": {"path": "fixture.lock", "status": "acquired"},
            "repository": {"root": "/fixture", "clean": True, "allowlist": ["evidence/"]},
            "validation": {"status": "PASS", "classification": "passed"},
            "ansible": {"exit_code": 0, "recap": {"totals": host.copy(), "hosts": {"first": host}}},
        }
        payload["finalization"] = {"state": "complete", "reason": None}
        self.assert_cli_rejects_change("evidence", payload, host, "failed", 1,
                                       "/run/ansible/recap/totals/failed must equal")

    def test_physical_pass_requires_consistent_evidence(self) -> None:
        from scripts.validate_contract import validate_benchmark_payload

        fixture = load_json(FIXTURE_DIR / "benchmark.valid.json")
        fixture["identity"]["model_observed"].insert(0, "another-model")
        self.assertEqual(validate_benchmark_payload(fixture), [])
        for section, field, value, message in (
            ("identity", "model_observed", ["another-model"], "model_observed"),
            ("identity", "model_observed", [], "model_observed"),
            ("identity", "model_expected", "another-model", "model_id"),
            ("workload", "model", "another-model", "workload.model"),
        ):
            with self.subTest(field=field, value=value):
                payload = copy.deepcopy(fixture)
                payload[section][field] = value
                self.assertIn(message, " ".join(validate_benchmark_payload(payload)))

    def test_physical_pass_rejects_simulated_components(self) -> None:
        fixture = load_json(FIXTURE_DIR / "benchmark.valid.json")
        path = self.temp_dir / "physical.json"
        for mode in ("sentinel", "response_received"):
            fixture["correctness"]["mode"] = mode
            path.write_text(json.dumps(fixture), encoding="utf-8")
            result = run_contract_validator("benchmark", path)
            self.assertEqual(result.returncode, 0, result.stderr)
        for section, key, value in (
            ("correctness", "status", "SIMULATED_PASS"), ("correctness", "mode", "none"),
            ("safety", "mode", "simulated"), ("safety", "runtime", "simulated"),
        ):
            with self.subTest(section=section, key=key):
                payload = copy.deepcopy(fixture)
                payload[section][key] = value
                path.write_text(json.dumps(payload), encoding="utf-8")
                result = run_contract_validator("benchmark", path)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(f"{section}.{key}", result.stderr)

    def test_physical_card_cannot_claim_simulated_success(self) -> None:
        payload = load_json(FIXTURE_DIR / "benchmark.valid.json")
        self.assertIs(payload["simulated"], False)
        payload["status"] = "SIMULATED_PASS"
        for observed in ([payload["identity"]["model_expected"]], ["wrong-model"]):
            with self.subTest(observed=observed):
                payload["identity"]["model_observed"] = observed
                path = self.temp_dir / "physical.json"
                path.write_text(json.dumps(payload), encoding="utf-8")
                result = run_contract_validator("benchmark", path)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("SIMULATED_PASS requires simulated", result.stderr)

    def test_evidence_reconciles_every_host_counter(self) -> None:
        from scripts.validate_contract import RECAP_COUNTER_KEYS, validate_evidence_payload

        counters = dict.fromkeys(RECAP_COUNTER_KEYS, 0)
        hosts = {"first": dict(counters, ok=1), "second": dict(counters, ok=2)}
        recap = {"totals": dict(counters, ok=3), "hosts": hosts}
        payload = {
            "run": {"ansible": {"exit_code": 0, "recap": recap}},
            "finalization": {"state": "complete"}, "status": "captured",
        }
        self.assertEqual(validate_evidence_payload(payload), [])
        for counter in counters:
            with self.subTest(counter=counter):
                hosts["second"][counter] += 1
                self.assertIn(f"/totals/{counter} must equal", " ".join(validate_evidence_payload(payload)))
                hosts["second"][counter] -= 1

    def test_validation_fixture_passes_semantic_validator(self) -> None:
        result = run_contract_validator("validation", VALIDATION_FIXTURE)
        self.assertEqual(0, result.returncode, result.stderr)

    def test_validation_semantics_reject_pass_with_failed_check(self) -> None:
        payload = load_json(VALIDATION_FIXTURE)
        payload["checks"][0]["status"] = "FAIL"
        payload["summary"]["blocking_failures"] = 0
        temp_path = self.temp_dir / "validation.invalid-semantic.json"
        temp_path.write_text(json.dumps(payload), encoding="utf-8")
        self.addCleanup(temp_path.unlink)

        result = run_contract_validator("validation", temp_path)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("schema validation failed", result.stderr)

    def test_validation_semantics_reject_wrong_summary_counts(self) -> None:
        payload = load_json(VALIDATION_FIXTURE)
        second_check = copy.deepcopy(payload["checks"][0])
        second_check["id"] = "gpu_model_match"
        second_check["status"] = "BLOCKED"
        payload["checks"].append(second_check)
        payload["status"] = "BLOCKED"
        payload["summary"]["classification"] = "blocked"
        payload["summary"]["blocking_failures"] = 0
        temp_path = self.temp_dir / "validation.invalid-counts.json"
        temp_path.write_text(json.dumps(payload), encoding="utf-8")
        self.addCleanup(temp_path.unlink)

        result = run_contract_validator("validation", temp_path)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("summary blocking_failures", result.stderr)

    def test_validation_semantics_require_blocked_top_level_truth_table(self) -> None:
        payload = load_json(VALIDATION_FIXTURE)
        payload["status"] = "FAIL"
        payload["summary"]["classification"] = "degraded"
        payload["checks"][0]["status"] = "BLOCKED"
        payload["summary"]["blocking_failures"] = 1
        payload["summary"]["failed_checks"] = 0
        temp_path = self.temp_dir / "validation.invalid-blocked-top-level.json"
        temp_path.write_text(json.dumps(payload), encoding="utf-8")
        self.addCleanup(temp_path.unlink)

        result = run_contract_validator("validation", temp_path)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("BLOCKED", result.stderr)

    def test_validation_semantics_require_failed_top_level_truth_table(self) -> None:
        payload = load_json(VALIDATION_FIXTURE)
        payload["status"] = "NOT_TESTED"
        payload["summary"]["classification"] = "incomplete"
        payload["checks"][0]["status"] = "FAIL"
        payload["summary"]["failed_checks"] = 1
        temp_path = self.temp_dir / "validation.invalid-failed-top-level.json"
        temp_path.write_text(json.dumps(payload), encoding="utf-8")
        self.addCleanup(temp_path.unlink)

        result = run_contract_validator("validation", temp_path)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("FAIL", result.stderr)

    def test_validation_semantics_require_not_tested_top_level_truth_table(self) -> None:
        payload = load_json(VALIDATION_FIXTURE)
        payload["checks"][0]["status"] = "NOT_TESTED"
        payload["summary"]["not_tested"] = 1
        payload["status"] = "PASS"
        payload["summary"]["classification"] = "healthy"
        temp_path = self.temp_dir / "validation.invalid-not-tested-top-level.json"
        temp_path.write_text(json.dumps(payload), encoding="utf-8")
        self.addCleanup(temp_path.unlink)

        result = run_contract_validator("validation", temp_path)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("NOT_TESTED", result.stderr)

    def test_validator_rejects_schema_invalid_timestamp_before_semantics(self) -> None:
        payload = load_json(VALIDATION_FIXTURE)
        payload["generated_at"] = "2026-99-99T25:61:61Z"
        temp_path = self.temp_dir / "validation.invalid-timestamp.json"
        temp_path.write_text(json.dumps(payload), encoding="utf-8")
        self.addCleanup(temp_path.unlink)

        result = run_contract_validator("validation", temp_path)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("schema", result.stderr.lower())

    def test_itsm_fixture_passes_semantic_validator(self) -> None:
        result = run_contract_validator("itsm", ITSM_FIXTURE)
        self.assertEqual(0, result.returncode, result.stderr)

    def test_itsm_semantics_require_selected_action_in_permitted_actions(self) -> None:
        payload = load_json(ITSM_FIXTURE)
        payload["selected_action"] = "UPGRADE"
        temp_path = self.temp_dir / "itsm.invalid-action.json"
        temp_path.write_text(json.dumps(payload), encoding="utf-8")
        self.addCleanup(temp_path.unlink)

        result = run_contract_validator("itsm", temp_path)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("permitted_actions", result.stderr)

    def test_itsm_semantics_reject_implemented_without_approval_and_passed_results(self) -> None:
        payload = load_json(ITSM_FIXTURE)
        payload["status"] = "IMPLEMENTED"
        payload["approval_state"] = "PENDING"
        payload["selected_action"] = "PATCH"
        payload["executed_action"] = "PATCH"
        payload["execution_result"]["observed"]["status"] = "PASS"
        payload["validation_result"]["observed"]["status"] = "PASS"
        temp_path = self.temp_dir / "itsm.invalid-implemented.json"
        temp_path.write_text(json.dumps(payload), encoding="utf-8")
        self.addCleanup(temp_path.unlink)

        result = run_contract_validator("itsm", temp_path)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("APPROVED", result.stderr)

    def test_itsm_semantics_require_matching_selected_and_executed_actions(self) -> None:
        payload = load_json(ITSM_FIXTURE)
        payload["status"] = "IMPLEMENTED"
        payload["approval_state"] = "APPROVED"
        payload["selected_action"] = "PATCH"
        payload["executed_action"] = "UPGRADE"
        payload["permitted_actions"] = ["PATCH", "UPGRADE"]
        payload["execution_result"]["observed"]["status"] = "PASS"
        payload["validation_result"]["observed"]["status"] = "PASS"
        temp_path = self.temp_dir / "itsm.invalid-mismatched-action.json"
        temp_path.write_text(json.dumps(payload), encoding="utf-8")
        self.addCleanup(temp_path.unlink)

        result = run_contract_validator("itsm", temp_path)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("executed_action", result.stderr)

    def test_itsm_semantics_require_approved_status_to_match_approval_state(self) -> None:
        payload = load_json(ITSM_FIXTURE)
        payload["status"] = "APPROVED"
        payload["approval_state"] = "REJECTED"
        temp_path = self.temp_dir / "itsm.invalid-approved-state.json"
        temp_path.write_text(json.dumps(payload), encoding="utf-8")
        self.addCleanup(temp_path.unlink)

        result = run_contract_validator("itsm", temp_path)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("APPROVED", result.stderr)

    def test_itsm_semantics_require_rejected_status_to_have_no_execution(self) -> None:
        payload = load_json(ITSM_FIXTURE)
        payload["status"] = "REJECTED"
        payload["approval_state"] = "REJECTED"
        payload["selected_action"] = "VALIDATE"
        payload["executed_action"] = "VALIDATE"
        payload["execution_result"]["observed"]["status"] = "PASS"
        temp_path = self.temp_dir / "itsm.invalid-rejected-execution.json"
        temp_path.write_text(json.dumps(payload), encoding="utf-8")
        self.addCleanup(temp_path.unlink)

        result = run_contract_validator("itsm", temp_path)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("NOT_TESTED", result.stderr)

    def test_itsm_semantics_require_pending_status_to_reject_executed_outcomes(self) -> None:
        payload = load_json(ITSM_FIXTURE)
        payload["status"] = "PENDING"
        payload["approval_state"] = "PENDING"
        payload["execution_result"]["observed"]["status"] = "SUCCEEDED"
        payload["validation_result"]["observed"]["status"] = "PASS"
        temp_path = self.temp_dir / "itsm.invalid-pending-executed.json"
        temp_path.write_text(json.dumps(payload), encoding="utf-8")
        self.addCleanup(temp_path.unlink)

        result = run_contract_validator("itsm", temp_path)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("NOT_TESTED", result.stderr)

    def test_itsm_semantics_require_approved_status_to_reject_executed_outcomes(self) -> None:
        payload = load_json(ITSM_FIXTURE)
        payload["status"] = "APPROVED"
        payload["approval_state"] = "APPROVED"
        payload["execution_result"]["observed"]["status"] = "SUCCEEDED"
        payload["validation_result"]["observed"]["status"] = "PASS"
        temp_path = self.temp_dir / "itsm.invalid-approved-executed.json"
        temp_path.write_text(json.dumps(payload), encoding="utf-8")
        self.addCleanup(temp_path.unlink)

        result = run_contract_validator("itsm", temp_path)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("NOT_TESTED", result.stderr)

    def test_itsm_semantics_require_not_required_status_to_reject_executed_outcomes(self) -> None:
        payload = load_json(ITSM_FIXTURE)
        payload["status"] = "NOT_REQUIRED"
        payload["approval_state"] = "NOT_REQUIRED"
        payload["selected_action"] = None
        payload["execution_result"]["observed"]["status"] = "SUCCEEDED"
        payload["validation_result"]["observed"]["status"] = "PASS"
        temp_path = self.temp_dir / "itsm.invalid-not-required-executed.json"
        temp_path.write_text(json.dumps(payload), encoding="utf-8")
        self.addCleanup(temp_path.unlink)

        result = run_contract_validator("itsm", temp_path)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("NOT_TESTED", result.stderr)

    def test_itsm_semantics_require_failed_status_to_include_failure_result(self) -> None:
        payload = load_json(ITSM_FIXTURE)
        payload["status"] = "FAILED"
        payload["approval_state"] = "APPROVED"
        payload["selected_action"] = "PATCH"
        payload["executed_action"] = "PATCH"
        payload["execution_result"]["observed"]["status"] = "PASS"
        payload["validation_result"]["observed"]["status"] = "PASS"
        temp_path = self.temp_dir / "itsm.invalid-failed-success.json"
        temp_path.write_text(json.dumps(payload), encoding="utf-8")
        self.addCleanup(temp_path.unlink)

        result = run_contract_validator("itsm", temp_path)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("FAILED", result.stderr)

    def test_validator_rejects_incomplete_evidence_structure_via_schema(self) -> None:
        payload = load_json(EVIDENCE_FIXTURE)
        payload["status"] = "incomplete"
        temp_path = self.temp_dir / "evidence.invalid-incomplete-structure.json"
        temp_path.write_text(json.dumps(payload), encoding="utf-8")
        self.addCleanup(temp_path.unlink)

        result = run_contract_validator("evidence", temp_path)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("schema", result.stderr.lower())


if __name__ == "__main__":
    unittest.main()
