"""Exercise candidate EPQ-10 evidence without contacting any live systems."""
import hashlib
import json
import subprocess

import jinja2
import pytest
import yaml

from scripts.invariant_evidence import require
from scripts import epq_observability_snapshot as epq


@pytest.mark.parametrize("defect", ["none", "rule", "extra", "missing", "digest", "unbound", "draft", "unknown", "unmapped"])
def test_snapshot_gate(tmp_path, monkeypatch, defect):
    source = epq.ROOT
    spec = yaml.safe_load((source / "spec/aihost-system.spec.yml").read_text())
    spec["status"] = "draft" if defect == "draft" else "active"
    spec["release_binding"]["release_manifest_digest"] = None if defect == "unbound" else "a" * 64
    mapping = spec["observability_slos"]["alert_to_slo"]
    if defect == "unknown":
        mapping["AgenticITSMControlPlaneDown"] = ["unrecognized"]
    if defect == "unmapped":
        del mapping["AgenticITSMStaleLeaseDetected"]
    (tmp_path / "spec").mkdir()
    (tmp_path / "spec/aihost-system.spec.yml").write_text(yaml.safe_dump(spec))
    (tmp_path / "roles").symlink_to(source / "roles")
    monkeypatch.setattr(epq, "ROOT", tmp_path)
    for name in ("RULES", "RULE_TESTS"):
        original = getattr(epq, name)
        target = tmp_path / original.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(original.read_bytes())
        monkeypatch.setattr(epq, name, target)
    env = jinja2.Environment(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True)
    deployed = {
        path.stem: hashlib.sha256(env.from_string(path.read_text()).render().encode()).hexdigest()
        for path in (source / "roles/observability/templates").glob("*.json.j2")
    }
    if defect == "extra":
        deployed["unexpected.json"] = "a" * 64
    if defect == "missing":
        del deployed["agentic-itsm.json"]
    if defect == "digest":
        deployed["agentic-itsm.json"] = "b" * 64
    rules = [
        {"name": rule.get("record", rule.get("alert")), "health": "ok"}
        for group in yaml.safe_load(epq.RULES.read_text())["groups"] for rule in group["rules"]
    ]
    if defect == "rule":
        rules[0]["name"] = rules[1]["name"]
    responses = iter([
        {"data": {"result": [{"metric": {"job": "aihost", "instance": str(i)}, "value": [0, "1"]}
                             for i in range(10)]}},
        {"data": {"groups": [{"rules": rules}]}},
        {"data": {"alerts": []}},
        {"versionInfo": {"version": "0.35.1"}, "cluster": {"status": "ready"}},
        [],
    ])
    monkeypatch.setattr(epq, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, 0, "test", ""))
    monkeypatch.setattr(epq, "deployed_dashboard_hashes", lambda host: deployed)
    monkeypatch.setattr(epq, "ssh_json", lambda *args: next(responses))
    output = tmp_path / "snapshot.json"
    result = epq.main(["--output", str(output)])
    require(result == int(defect != "none"), f"EPQ10_{defect.upper()}")
    snapshot = json.loads(output.read_text())
    assert snapshot["telemetry_ok"] == (defect in {"none", "draft", "unbound"})
    assert snapshot["ok"] == (defect == "none")
