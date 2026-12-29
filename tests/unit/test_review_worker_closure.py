"""Executable regressions for independently reproduced review findings."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

from scripts.invariant_evidence import require

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("review_doctor", ROOT / "roles/agent_worker/files/agent_worker_doctor.py")
doctor = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = doctor
spec.loader.exec_module(doctor)


def test_default_invocations_are_unique(monkeypatch, capsys):
    groups = {k: {"status": doctor.OK, "detail": "", "checks": {}} for k in
              ("identity", "tools", "resources", "confinement")}
    monkeypatch.setattr(doctor, "collect_groups", lambda *a, **kw: groups)
    monkeypatch.setattr(sys, "argv", ["doctor", "--json"])
    ids = []
    for _ in range(2):
        doctor.main()
        ids.append(json.loads(capsys.readouterr().out)["invocation_id"])
    require(ids[0] != ids[1], "REVIEW_UNIQUE_INVOCATION")


def test_unreadable_disk_fails(monkeypatch):
    def fail(_):
        raise OSError("unreadable")
    monkeypatch.setattr(doctor.shutil, "disk_usage", fail)
    result = doctor.check_disk_gib(None, "/", 1)
    require(result.status == doctor.FAIL and result.mandatory, "REVIEW_DISK_FAIL")


def test_supervisor_cleanup_exception():
    code = """import importlib.util,sys
s=importlib.util.spec_from_file_location('supervisor', 'scripts/mutation_supervisor.py')
m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
def fail(): raise RuntimeError('controlled cleanup failure')
m.cleanup=fail
sys.argv=['supervisor','5','/bin/true']
sys.exit(m.main())
"""
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    require(result.returncode == 125 and "Traceback" not in result.stderr, "REVIEW_SUPERVISOR_CLEANUP")


def test_supervisor_signal_reason():
    result = subprocess.run([sys.executable, "scripts/mutation_supervisor.py", "5",
                             "/bin/sh", "-c", "kill -TERM $$"], cwd=ROOT, capture_output=True, text=True)
    require(result.returncode == 143 and "SIGTERM" in result.stderr, "REVIEW_SUPERVISOR_SIGNAL")


def test_supported_os_example():
    result = subprocess.run([sys.executable, "roles/agent_worker/files/agent_worker_doctor.py",
                             "--supported-os", "ubuntu/24.04,ubuntu/26.04", "--help"],
                            cwd=ROOT, capture_output=True, text=True)
    source = (ROOT / "roles/agent_worker/files/agent_worker_doctor.py").read_text()
    require("agent-worker-doctor --supported-os ubuntu/24.04,ubuntu/26.04" in source
            and result.returncode == 0, "REVIEW_OS_EXAMPLE")


def test_mutation_run_rejects_checkout_change(monkeypatch):
    from scripts import mutation_test as mt
    revisions = iter(["a" * 40, "b" * 40])
    monkeypatch.setattr(mt, "require_clean_source", lambda root: next(revisions))
    monkeypatch.setattr(mt, "dependency_binding", lambda rev: {"revision": rev})
    monkeypatch.setattr(mt, "CRITICAL_MUTATIONS", {})
    require(not mt.run_all_mutations()["all_killed"], "REVIEW_MUTATION_REVISION")


def test_supervisor_interruption_propagates_invariant():
    from scripts.mutation_test import run_pytest_structured
    outcome = run_pytest_structured(["/bin/sh", "-c", "kill -TERM $$"], ROOT)
    require(outcome.interrupted and outcome.exit_code == 143, "REVIEW_SIGNAL_PROPAGATION")


def test_supervisor_defers_cleanup_signal_invariant():
    code = """import importlib.util,os,signal,sys
s=importlib.util.spec_from_file_location('supervisor','scripts/mutation_supervisor.py')
m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
def cleanup():
 os.kill(os.getpid(),signal.SIGTERM)
 print('cleanup completed',flush=True)
 return True
m.cleanup=cleanup
sys.argv=['supervisor','5','/bin/true']
sys.exit(m.main())
"""
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    require(result.returncode == 143 and "cleanup completed" in result.stdout
            and "Traceback" not in result.stderr, "REVIEW_SIGNAL_DEFERRED")


def test_controller_malformed_inputs_invariant():
    import base64
    scripts = {
        "validate_doctor_freshness_controller.py": ["30", "60"],
        "validate_doctor_identity_controller.py": ["host", "worker"],
        "validate_doctor_invocation_controller.py": ["invocation"],
        "validate_doctor_report_controller.py": ["schemas/worker-doctor.schema.json"],
    }
    inputs = ["%%%", base64.b64encode(b"not-json").decode(),
              base64.b64encode(b"[]").decode(), base64.b64encode(b'{"observed":null}').decode()]
    for script, args in scripts.items():
        for value in inputs:
            result = subprocess.run([sys.executable, "roles/agent_worker/files/" + script, *args],
                                    cwd=ROOT, input=value, capture_output=True, text=True)
            require(result.returncode == 3 and "Traceback" not in result.stderr and result.stderr,
                    "REVIEW_CONTROLLER_MALFORMED")


def test_advisory_serialization_invariant():
    result = doctor.CheckResult(doctor.FAIL, "advisory", mandatory=False).to_dict()
    require(result.get("mandatory") is False, "REVIEW_ADVISORY_SERIALIZATION")


def test_advisory_readiness_invariant(monkeypatch):
    for name in ("check_distribution_identity", "check_os_version", "check_hostname", "check_environment",
                 "check_tool_version", "check_memory_gib", "check_disk_gib", "check_cpu", "check_cgroup_v2"):
        monkeypatch.setattr(doctor, name, lambda *args, **kwargs: doctor.CheckResult(doctor.OK, "ok"))
    for name in ("check_userns", "check_seccomp", "check_apparmor"):
        monkeypatch.setattr(doctor, name, lambda *args: doctor.CheckResult(doctor.FAIL, "advisory", mandatory=False))
    groups = doctor.collect_groups(None)
    readiness = doctor.evaluate_readiness(groups)
    require(readiness["overall"] == doctor.WARN and not readiness["ready"]
            and len(readiness["advisory_reasons"]) == 3
            and readiness["summary"] == "enroll with caveats"
            and doctor.evaluate_qualification(groups)["qualified"], "REVIEW_ADVISORY_READINESS")
