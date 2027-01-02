"""EPQ assurance records, canonical digests, staleness and the 16/16 gate."""
from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

_spec = importlib.util.spec_from_file_location("assurance_case", ROOT / "scripts/assurance_case.py")
assert _spec and _spec.loader
ac = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ac)

EXPECTED_STALE = {"EPQ-03", "EPQ-02", "EPQ-05", "EPQ-07", "EPQ-08", "EPQ-10", "EPQ-13", "EPQ-16"}

COPY_PATHS = [
    "spec/aihost-system.spec.yml",
    "inventory/production/host_vars/ai-5820-01.yml",
    "inventory/production/host_vars/ai-ms-s1-max-01.yml",
    "profiles/hardware/d5820_dual_b65.yml",
    "profiles/hardware/ms_s1_max_strix_halo.yml",
    "schemas/assurance-case-record.schema.json",
    "schemas/assurance-tracker.schema.json",
    "docs/architecture.md",
    "docs/model-catalog.md",
    "tests/test_documentation_contract.py",
    "evidence/releases",
    "assurance/records",
    "assurance/history",
    "assurance/history-index.json",
    "assurance/EPQ-1.0-tracker.json",
]


def synthetic_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    paths = set(COPY_PATHS)
    paths.update(ac.CONFIG_INPUTS)
    for record in ac.load_records(ROOT).values():
        paths.update(entry["path"] for entry in record["evidence"])
    for rel in sorted(paths):
        source = ROOT / rel
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target)
        else:
            shutil.copy2(source, target)
    return root


def dump_spec(path: Path, data: dict) -> None:
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100))


def dump_record(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def test_committed_records_are_evidence_bound_and_gate_refuses(capsys):
    assert ac.main(["validate"]) == 0
    records = ac.load_records()
    assert set(records) == set(ac.WORK_PACKAGES)
    assert {key for key, record in records.items() if record["state"] == "STALE"} == EXPECTED_STALE
    assert {key for key, record in records.items() if record["state"] == "VERIFIED"} == set(ac.WORK_PACKAGES) - EXPECTED_STALE
    release = ac.release_identity(ROOT, ac.latest_manifest(ROOT))
    for epq_id, record in records.items():
        assert record["claim_id"] == epq_id
        assert record["release"] == release
        assert record["evidence_digest"] == ac.evidence_digest(record["evidence"])
        for entry in record["evidence"]:
            assert (ROOT / entry["path"]).is_file()
        if record["state"] == "VERIFIED":
            assert not ac.blockers_from_notes(record)
            assert record["verification"]["independent"] is True
            assert record["verification"]["verification_digest"] == ac.verification_digest(record)
            paths = [entry["path"] for entry in record["evidence"]]
            assert any(path.startswith("evidence/releases/") for path in paths)
            assert any(path in {"spec/aihost-system.spec.yml", "docs/system-spec.md"} for path in paths)
        else:
            assert record["state"] in {"EVIDENCE_PENDING", "STALE", "NOT_ESTABLISHED", "FAILED"}
            assert ac.blockers_from_notes(record)
    assert ac.main(["verify"]) == 0
    assert ac.main(["gate"]) == 1
    assert "release gate refused:" in capsys.readouterr().err


def test_record_schema_rejects_unverified_claim_quality(tmp_path):
    root = synthetic_repo(tmp_path)
    record = ac.load_records(root)["EPQ-01"]
    record["state"] = "VERIFIED"
    record["notes"] = "BLOCKERS removed for this mutation"
    record["verification"]["independent"] = False
    errors = ac.record_errors(record)
    assert any("independent verification" in error for error in errors)

    record["verification"]["independent"] = True
    record["claim_id"] = "EPQ-99"
    errors = ac.record_errors(record)
    assert any("claim_id must equal work_package" in error for error in errors)

    record["claim_id"] = "EPQ-01"
    record["evidence"] = []
    assert any("non-empty" in error for error in ac.schema_errors(record, ac.RECORD_SCHEMA))
    assert any(
        "'evidence' is a required property" in error
        for error in ac.schema_errors(
            {key: value for key, value in record.items() if key != "evidence"}, ac.RECORD_SCHEMA
        )
    )


def test_verify_detects_release_binding_drift(tmp_path):
    root = synthetic_repo(tmp_path)
    spec_path = root / "spec/aihost-system.spec.yml"
    spec_data = yaml.safe_load(spec_path.read_text())
    spec_data["release_binding"]["release_manifest_digest"] = "0" * 64
    dump_spec(spec_path, spec_data)
    assert ac.main(["--root", str(root), "verify"]) == 2


def test_verify_detects_engine_and_model_digest_changes(tmp_path, capsys):
    root = synthetic_repo(tmp_path)
    spec_path = root / "spec/aihost-system.spec.yml"
    spec_data = yaml.safe_load(spec_path.read_text())
    spec_data["engines"]["strata"]["runtime_digest"] = "sha256:" + "1" * 64
    dump_spec(spec_path, spec_data)
    assert ac.main(["--root", str(root), "verify"]) == 1
    assert any("engine_digests do not match" in line for line in capsys.readouterr().err.splitlines())

    root = synthetic_repo(tmp_path / "model")
    spec_path = root / "spec/aihost-system.spec.yml"
    spec_data = yaml.safe_load(spec_path.read_text())
    spec_data["models"]["Ornith-1.5-35B-Q4_K_M"]["artifact_sha256"][0] = "2" * 64
    dump_spec(spec_path, spec_data)
    assert ac.main(["--root", str(root), "verify"]) == 1
    assert any("model_digests do not match" in line for line in capsys.readouterr().err.splitlines())


def test_verify_detects_config_and_evidence_tamper(tmp_path, capsys):
    root = synthetic_repo(tmp_path)
    hardware = root / "profiles/hardware/d5820_dual_b65.yml"
    hardware.write_text(hardware.read_text() + "\n# tampered\n")
    assert ac.main(["--root", str(root), "verify"]) == 1
    assert any("config_digest is stale" in line for line in capsys.readouterr().err.splitlines())

    root = synthetic_repo(tmp_path / "evidence")
    evidence = root / "tests/test_documentation_contract.py"
    evidence.write_text(evidence.read_text() + "\n# tampered\n")
    assert ac.main(["--root", str(root), "verify"]) == 1
    assert any("evidence digest mismatch" in line for line in capsys.readouterr().err.splitlines())


def test_invalidate_reports_release_path_change_and_expired_evidence(tmp_path, capsys):
    root = synthetic_repo(tmp_path)
    assert ac.main(["--root", str(root), "invalidate", "--changed-path", "evidence/releases/x/release-manifest.json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["gate_blocked"] is True
    assert len(result["affected"]) == 16
    assert all("release_change" in reason["reasons"][0] for reason in result["affected"])

    assert ac.main([
        "--root", str(root), "invalidate", "--changed-path", "unrelated/path.txt", "--now", "2027-12-31T00:00:00Z"
    ]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["gate_blocked"] is True
    assert all("time_expiry" in reason["reasons"][0] for reason in result["affected"])

    assert ac.main(["--root", str(root), "invalidate", "--changed-path", "unrelated/path.txt"]) == 0
    assert json.loads(capsys.readouterr().out)["gate_blocked"] is False


def test_render_tracker_is_reproducible_and_consistent(tmp_path):
    root = synthetic_repo(tmp_path)
    manifest = ac.latest_manifest(root)
    assert ac.main(["--root", str(root), "--manifest", str(manifest), "render-tracker"]) == 0
    tracker_json = (root / "assurance/EPQ-1.0-tracker.json").read_bytes()
    tracker_md = (root / "docs/assurance/EPQ-1.0-tracker.md").read_bytes()
    assert ac.main(["--root", str(root), "--manifest", str(manifest), "render-tracker"]) == 0
    assert (root / "assurance/EPQ-1.0-tracker.json").read_bytes() == tracker_json
    assert (root / "docs/assurance/EPQ-1.0-tracker.md").read_bytes() == tracker_md
    expected = sum(1 for record in ac.load_records(root).values() if record["state"] == "VERIFIED")
    assert json.loads(tracker_json)["satisfied"] == expected
    assert json.loads(tracker_json)["total"] == 16
    assert ac.validate(root) == 0
    assert f"{expected}/16" in tracker_md.decode()


def test_digest_helper_and_docs_contract():
    files = ["spec/aihost-system.spec.yml", "schemas/assurance-case-record.schema.json"]
    assert len(ac.evidence_digest([
        {
            "evidence_id": path,
            "path": path,
            "sha256": ac.sha256_file(ROOT / path),
            "collected_at": ac.GENERATED_AT,
            "collector": "test",
            "scope": "source",
        }
        for path in files
    ])) == 64
    tracker = json.loads((ROOT / "assurance/EPQ-1.0-tracker.json").read_text())
    text = (ROOT / "docs/assurance/EPQ-1.0-tracker.md").read_text()
    assert f"{tracker['satisfied']}/16" in text and "L3-ENTERPRISE-PRODUCTION-READY" in text
    readme = (ROOT / "docs/README.md").read_text()
    assert "EPQ-1.0-tracker.md" in readme
