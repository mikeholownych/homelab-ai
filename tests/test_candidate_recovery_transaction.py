"""Exercise the durable transaction with real Ansible and isolated role doubles."""
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import unittest

import test_candidate_failure_execution as fixture_module

ANSIBLE = fixture_module.ANSIBLE
ROOT = fixture_module.ROOT


TOOL = ROOT / "evaluations/engx/candidate_recovery.py"
spec = importlib.util.spec_from_file_location("candidate_recovery", TOOL)
recovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recovery)


def production_probes():
    models = ("engineering/lead", "engineering/deep", "engineering/minicpm5")
    return [{"model": model, "observed_model": model, "passed": True,
             "finish_reason": "stop", "content_chars": 5, "request_sha256": str(i) * 64}
            for i, model in enumerate(models)]


@unittest.skipUnless(ANSIBLE, "requires Ansible")
class DurableRecovery(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture_module.CandidateFailureExecution()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root
        # Keep journal and simulated appliance state outside the pinned checkout.
        self.external = self.root.parent / (self.root.name + "-external")
        self.external.mkdir()
        import shutil
        self.addCleanup(shutil.rmtree, self.external)
        self.fixture.state = self.external / "appliance"
        self.fixture.state.mkdir()
        self.fixture.variables["fixture_state"] = str(self.fixture.state)
        self.fixture.command()
        (self.root / "verify.yml").write_text("""---
- hosts: inference
  gather_facts: false
  tasks:
    - name: Verify both original role configurations independently
      ansible.builtin.assert:
        that:
          - lookup('file', fixture_state ~ '/llama_cpp_container.json') | from_json == llama_cpp_container_workers
          - lookup('file', fixture_state ~ '/orchestrator_gateway.json') | from_json == orchestrator_gateway_workers
          - lookup('fileglob', fixture_state ~ '/verification-fail') | length == 0
""")
        (self.root / "experiment.yml").write_text("""---
- hosts: inference
  gather_facts: false
  tasks:
    - ansible.builtin.fail:
        msg: simulated experiment failure
""")
        for arguments in (["init", "-q"], ["add", "."],
                          ["-c", "user.name=Fixture", "-c", "user.email=fixture@localhost",
                           "commit", "-qm", "isolated recovery source"]):
            subprocess.run(["git", "-C", str(self.root), *arguments], check=True, capture_output=True)
        self.journal = self.external / "journal"
        self.lock = self.external / "reconciliation.lock"

    def command(self, action="run", *extra):
        return [sys.executable, str(TOOL), action, "--source", str(self.root),
                "--inventory", "inventory.json", "--state", str(self.journal),
                "--lock", str(self.lock), "--candidate", "fixture",
                "--candidate-playbook", "candidate.yml", "--verify-playbook", "verify.yml", *extra]

    def run_tool(self, action="run", *extra):
        return subprocess.run(self.command(action, *extra), env=self.fixture.environment(),
                              capture_output=True, text=True, timeout=120)

    def record(self):
        return json.loads((self.journal / "active.json").read_text())

    def production_fixture(self):
        verify = self.root / "verify_candidate_restoration.yml"
        verify.write_text("---\n- hosts: inference\n  tasks: []\n")
        (self.root / "alias.yml").symlink_to(verify.name)
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Fixture", "-c",
                        "user.email=fixture@localhost", "commit", "-qm", "production verifier fixture"], check=True)
        runner = self.external / "ansible"
        runner.write_text("""#!/usr/bin/env python3
import json, sys
from pathlib import Path
args = json.loads(sys.argv[sys.argv.index('-e') + 1])
stage = args.get('verification_stage', args.get('candidate_state', 'restored'))
root = Path(__file__).parent
with (root / 'calls').open('a') as log:
    print(stage, file=log)
source = root / stage
if source.is_file():
    target = Path(args['candidate_evidence_root']) / (stage + '.json')
    raw = source.read_bytes()
    if (root / 'replay').exists() and stage == 'restored':
        raw = (root / 'replay').read_bytes()
    elif raw.startswith(b'{"appliance_verified"'):
        raw = json.dumps(dict(json.loads(raw), probe_id=args.get('verification_probe_id'))).encode()
    target.write_bytes(raw)
if stage == 'restored' and (root / 'substitute').exists():
    (Path(args['candidate_evidence_root']) / 'baseline.json').write_bytes((root / 'substitute').read_bytes())
print('PLAY RECAP ***')
hosts = root / (stage + '.hosts')
for host in (hosts.read_text().split() if hosts.exists() else ['fixture']):
    print(host + ' : ok=1 changed=0 unreachable=0 failed=0 skipped=0')
""")
        runner.chmod(0o700)
        return ("--verify-playbook", verify.name, "--ansible", str(runner))

    def test_direct_runner_requires_production_baseline_before_start(self):
        args = self.production_fixture()
        for name in (args[1], "alias.yml"):
            with self.subTest(name=name):
                result = self.run_tool("run", "--verify-playbook", name, *args[2:])
                self.assertIn("production restoration requires a baseline playbook", result.stderr)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.journal / "active.json").exists())
                self.assertFalse((self.external / "calls").exists())

    def test_production_evidence_requires_positive_decimal_pid(self):
        path = self.external / "candidate-evidence.json"
        for pid, valid in [(True, False), (1.5, False), (0, False), ("+1", False), ("12", True), (12, True)]:
            with self.subTest(pid=pid):
                path.write_text(json.dumps(dict(
                    appliance_verified=True, tls_verified=True, production_verified=True,
                    registry_sha256="a" * 64, kernel="fixture", gateway_release="/fixture",
                    services={"fixture.service": {"ActiveState": "active", "MainPID": pid}},
                    replaced_model="engineering/minicpm5", completions=production_probes())))
                self.assertEqual(recovery.verified_evidence(path), valid)

    def test_production_evidence_required_before_swap_and_after_restore(self):
        args = self.production_fixture() + ("--baseline-playbook", "alias.yml")
        baseline = self.external / "baseline"
        calls = self.external / "calls"
        for invalid in ("{", "{}", "null"):
            baseline.write_text(invalid)
            result = self.run_tool("run", *args)
            self.assertEqual(result.returncode, 4, result.stdout + result.stderr)
            self.assertEqual(calls.read_text().splitlines(), ["baseline"])
            calls.unlink()
        baseline.write_text(json.dumps(dict(
            appliance_verified=True, tls_verified=True, production_verified=True,
            registry_sha256="a" * 64, kernel="fixture", gateway_release="/fixture",
            services={"fixture.service": {"ActiveState": "active", "MainPID": "1"}},
            replaced_model="engineering/minicpm5", completions=production_probes())))
        valid = json.loads(baseline.read_text())
        lead, deep, direct = valid["completions"]
        for probes in ([{"passed": True}], [lead, deep], [lead, direct], [lead, deep, lead],
                       [lead, deep, dict(direct, observed_model="other")],
                       [lead, deep, dict(direct, request_sha256=lead["request_sha256"])],
                       [lead, deep, dict(direct, finish_reason="length")]):
            with self.subTest(probes=probes):
                baseline.write_text(json.dumps(dict(valid, completions=probes)))
                self.assertFalse(recovery.verified_evidence(baseline))
        baseline.write_text(json.dumps(dict(valid, completions=[lead, deep])))
        result = self.run_tool("run", *args)
        self.assertEqual(result.returncode, 4)
        self.assertEqual(calls.read_text().splitlines(), ["baseline"])
        calls.unlink()
        baseline.write_text(json.dumps(valid))
        result = self.run_tool("run", *args)
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertEqual(self.record()["phase"], "verification_failed")
        self.assertEqual(calls.read_text().splitlines(), ["baseline", "present", "absent", "restored"])
        evidence = self.journal / self.record()["run_id"]
        (evidence / "restored.json").write_bytes(baseline.read_bytes())
        result = self.run_tool("recover")
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        archived, = evidence.glob("restored-*.json")
        self.assertEqual(archived.read_bytes(), baseline.read_bytes())
        (self.external / "restored").write_bytes(baseline.read_bytes())
        original = evidence / "baseline.json"
        captured = original.read_bytes()
        replay = self.external / "replay"
        replay.write_bytes(captured)
        result = self.run_tool("recover")
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertEqual(self.record()["phase"], "verification_failed")
        replay.unlink()
        replacement = json.dumps(dict(json.loads(captured), kernel="different"))
        original.write_text(replacement)
        calls.unlink()
        result = self.run_tool("recover")
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertEqual(self.record()["phase"], "verification_failed")
        self.assertEqual(calls.read_text().splitlines(), ["absent"])
        original.write_bytes(captured)
        substitute = self.external / "substitute"
        substitute.write_text(replacement)
        result = self.run_tool("recover")
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertEqual(self.record()["phase"], "verification_failed")
        self.assertEqual(original.read_text(), replacement)
        substitute.unlink()
        replay.write_bytes((evidence / "restored.json").read_bytes())
        original.write_bytes(captured)
        result = self.run_tool("recover")
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        replay.unlink()
        original.write_bytes(captured)
        result = self.run_tool("recover")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.record()["phase"], "restored_verified")

    def test_appliance_guard_precedes_worker_and_receipt_changes(self):
        import yaml
        from jinja2 import Environment

        env = Environment()
        for name, section in (("candidate", "pre_tasks"), ("verify_candidate_restoration", "tasks")):
            play = yaml.safe_load((ROOT / "playbooks" / f"{name}.yml").read_text())[0]
            checks = play[section][0]["ansible.builtin.assert"]["that"]
            guards = [env.compile_expression(expr) for expr in checks if "ansible_play_hosts_all" in expr]
            for hosts in (["fixture"], ["other"], ["fixture", "other"]):
                with self.subTest(name=name, hosts=hosts):
                    self.assertEqual(all(check(ansible_play_hosts_all=hosts, candidate_production_host="fixture")
                                         for check in guards), hosts == ["fixture"])
                    if section == "tasks":
                        self.assertEqual(all(check(ansible_play_hosts_all=hosts) for check in guards), len(hosts) == 1)

    def test_production_recovery_pins_one_appliance(self):
        args = self.production_fixture() + ("--baseline-playbook", "alias.yml")
        sample = json.dumps(dict(
            appliance_verified=True, tls_verified=True, production_verified=True,
            registry_sha256="a" * 64, kernel="fixture", gateway_release="/fixture",
            services={"fixture.service": {"ActiveState": "active", "MainPID": "1"}},
            replaced_model="engineering/minicpm5", completions=production_probes()))
        for stage in ("baseline", "restored"):
            (self.external / stage).write_text(sample)
        multiple = self.external / "baseline.hosts"
        multiple.write_text("fixture other")
        result = self.run_tool("run", *args)
        self.assertEqual(result.returncode, 4, result.stdout + result.stderr)
        self.assertEqual((self.external / "calls").read_text().splitlines(), ["baseline"])
        multiple.write_text("fixture fixture")
        result = self.run_tool("run", *args)
        self.assertEqual(result.returncode, 4, result.stdout + result.stderr)
        self.assertEqual((self.external / "calls").read_text().splitlines(), ["baseline", "baseline"])
        multiple.unlink()
        for stage, expected in (("present", 1), ("absent", 2), ("restored", 3)):
            with self.subTest(stage=stage):
                override = self.external / (stage + ".hosts")
                override.write_text("other")
                result = self.run_tool("run", *args)
                self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                self.assertEqual(self.record()["production_host"], "fixture")
                if stage != "present":
                    self.assertEqual(self.run_tool("recover").returncode, expected)
                override.unlink()
                self.assertEqual(self.run_tool("recover").returncode, 0)
                self.assertEqual(self.record()["phase"], "restored_verified")

    def test_production_verifier_requires_baseline_artifact(self):
        verify = self.root / "verify_candidate_restoration.yml"
        verify.write_text("---\n- hosts: inference\n  gather_facts: false\n  tasks:\n    - debug: msg=ok\n")
        subprocess.run(["git", "-C", str(self.root), "add", verify.name], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Fixture", "-c",
                        "user.email=fixture@localhost", "commit", "-qm", "missing baseline fixture"], check=True)
        result = self.run_tool("run", "--verify-playbook", verify.name, "--baseline-playbook", verify.name)
        self.assertEqual(result.returncode, 4, result.stdout + result.stderr)
        self.assertEqual(self.record()["baseline_returncode"], 65)
        self.assertEqual(list(self.fixture.state.iterdir()), [])

    def test_skipped_only_recap_is_not_execution(self):
        from io import BytesIO

        successful = b"PLAY RECAP ***\nfixture : ok=2 changed=1 unreachable=0 failed=0 skipped=0 rescued=0 ignored=0\n"
        skipped = b"fixture : ok=0 changed=0 unreachable=0 failed=0 skipped=1 rescued=0 ignored=0\n"
        self.assertEqual(recovery.executed_hosts(BytesIO(successful)), {"fixture"})
        for final in (b"", skipped):
            with self.subTest(final=final):
                self.assertFalse(recovery.executed_hosts(BytesIO(successful + b"PLAY RECAP ***\n" + final)))

    def test_recap_requires_complete_successful_counters(self):
        from io import BytesIO

        def hosts(rows):
            return recovery.executed_hosts(BytesIO(("PLAY RECAP ***\n" + rows).encode()))

        good = "fixture : ok=2 changed=1 unreachable=0 failed=0 skipped=1 rescued=0 ignored=0\n"
        self.assertEqual(hosts(good), {"fixture"})
        for row in ("other : ok=1 changed=0\n",
                    "other : ok=0 changed=0 unreachable=1 failed=0 skipped=0\n",
                    "other : ok=1 changed=0 unreachable=0 failed=1 skipped=0\n"):
            with self.subTest(row=row):
                self.assertFalse(hosts(good + row))
        self.assertFalse(hosts(good.replace("ignored=0", "ignored=2")))
        self.assertEqual(hosts(good + "PLAY RECAP ***\n" + good), {"fixture"})
        for rows in (good + good, good + good.replace("ok=2 changed=1", "ok=0 changed=0"),
                     good.replace("changed=1", "changed=3"),
                     good + "other : ok=1 changed=0 unreachable=0 failed=0 skipped=0 rescued=0 ignored=2\n",
                     good.replace("ok=2", "ok=" + "9" * 5000)):
            with self.subTest(length=len(rows), prefix=rows[:100]):
                self.assertFalse(hosts(rows))

    def test_no_matching_hosts_cannot_verify_restoration(self):
        inventory = self.root / "inventory.json"
        data = json.loads(inventory.read_text())
        data["all"]["hosts"] = {"outside": {"ansible_connection": "local"}}
        inventory.write_text(json.dumps(data))
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Fixture", "-c",
                        "user.email=fixture@localhost", "commit", "-qam", "non-inference host"], check=True)
        result = self.run_tool("run", "--limit", "outside")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotEqual(self.record()["phase"], "restored_verified")
        self.assertEqual(list(self.fixture.state.iterdir()), [])

    def test_predeployment_recovery_never_runs_restoration(self):
        self.journal.mkdir()
        for phase in ("prepared", "baseline"):
            record = {"schema": 1, "run_id": "fixture", "phase": phase, "events": [],
                      "source": str(self.root), "inventory": "inventory.json", "lock": str(self.lock),
                      "identity": recovery.identity(self.root, self.root / "inventory.json")}
            recovery.atomic_record(self.journal / "active.json", record)
            result = self.run_tool("recover")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.record()["phase"], "baseline_rejected")
            self.assertEqual(self.record()["experiment_outcome"], "not_started")
            self.assertEqual(list(self.fixture.state.iterdir()), [])

    def test_controller_requires_baseline_for_run(self):
        import yaml
        from jinja2 import Environment

        play = yaml.safe_load((ROOT / "playbooks/controller_candidate_transaction.yml").read_text())[0]
        checks = play["tasks"][0]["ansible.builtin.assert"]["that"]
        env = Environment()
        for action, baseline, expected in [("run", "", False), ("run", "baseline.yml", True), ("recover", "", True)]:
            values = dict(candidate_transaction_action=action, candidate_transaction_inventory="inventory",
                          candidate_transaction_state="state", candidate_transaction_lock="lock",
                          candidate_transaction_profile="fixture", candidate_transaction_verify_playbook="verify.yml",
                          candidate_transaction_baseline_playbook=baseline)
            self.assertEqual(all(env.compile_expression(expr)(**values) for expr in checks), expected)

    def test_contended_lock_returns_73_without_mutation_or_traceback(self):
        import fcntl
        with self.lock.open("a+") as owner:
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.run_tool()
        self.assertEqual(result.returncode, 73, result.stdout + result.stderr)
        self.assertIn("lock is busy", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse((self.journal / "active.json").exists())
        self.assertEqual(list(self.fixture.state.iterdir()), [])

    def test_failed_experiment_stays_failed_after_verified_restoration(self):
        result = self.run_tool("run", "--experiment-playbook", "experiment.yml")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.record()["experiment_outcome"], "failed")
        self.assertEqual(self.record()["phase"], "restored_verified")
        self.fixture.assert_restored()

    def test_partial_and_complete_swap_faults_restore_and_archive_failed_runs(self):
        previous = None
        for point in ("after-workers", "after-swap"):
            with self.subTest(point=point):
                result = self.run_tool("run", "--fault-point", point)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                record = self.record()
                self.assertEqual(record["experiment_outcome"], "failed")
                self.assertEqual(record["phase"], "restored_verified")
                self.assertNotEqual(record["deploy_returncode"], 0)
                self.fixture.assert_restored()
                if previous:
                    self.assertEqual(json.loads((self.journal / (previous["run_id"] + ".json")).read_text()), previous)
                previous = record

    def test_verification_failure_blocks_new_run_and_can_be_recovered(self):
        marker = self.fixture.state / "verification-fail"
        marker.touch()
        result = self.run_tool()
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertEqual(self.record()["phase"], "verification_failed")
        refused = self.run_tool()
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("unresolved run", refused.stderr)
        marker.unlink()
        result = self.run_tool("recover")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.record()["phase"], "restored_verified")

    def test_changed_source_is_refused_before_any_mutation(self):
        (self.root / "verify.yml").write_text("changed source")
        result = self.run_tool()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("clean committed checkout", result.stderr)
        self.assertFalse((self.journal / "active.json").exists())
        self.assertEqual(list(self.fixture.state.iterdir()), [])

    def test_scheduler_preflight_without_record_is_a_noop(self):
        command = self.command()
        command[2] = "recover-if-present"
        result = subprocess.run(command, env=self.fixture.environment(),
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.journal / "active.json").exists())
        self.assertEqual(list(self.fixture.state.iterdir()), [])

    def test_rejected_baseline_never_swaps_or_restores_and_survives_snapshot_upgrade(self):
        result = self.run_tool("run", "--baseline-playbook", "experiment.yml")
        self.assertEqual(result.returncode, 4, result.stdout + result.stderr)
        record = self.record()
        self.assertEqual(record["phase"], "baseline_rejected")
        self.assertEqual(record["experiment_outcome"], "not_started")
        self.assertNotIn("deploying", [event["phase"] for event in record["events"]])
        self.assertNotIn("restoring", [event["phase"] for event in record["events"]])
        self.assertEqual(list(self.fixture.state.iterdir()), [])
        (self.root / "new-snapshot.txt").write_text("new snapshot")
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Fixture", "-c",
                        "user.email=fixture@localhost", "commit", "-qm", "upgraded snapshot"], check=True)
        result = self.run_tool("recover")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.record(), record)
        self.assertEqual(list(self.fixture.state.iterdir()), [])

    def test_restore_failure_retains_record_and_requires_recovery(self):
        role = self.root / "roles/llama_cpp_container/tasks/main.yml"
        content = role.read_text()
        role.write_text(content.replace("---\n", """---
- name: Simulate failure before restoration changes the worker configuration
  ansible.builtin.fail:
    msg: simulated restoration failure
  when: "'candidate-fixture' not in llama_cpp_container_workers and lookup('fileglob', fixture_state ~ '/restore-fail') | length > 0"
""", 1))
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Fixture", "-c",
                        "user.email=fixture@localhost", "commit", "-qm", "restoration fault fixture"], check=True)
        marker = self.fixture.state / "restore-fail"
        marker.touch()
        result = self.run_tool()
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        record = self.record()
        self.assertEqual(record["phase"], "restore_failed")
        self.assertIn("candidate-fixture", self.fixture.read("llama_cpp_container"))
        refused = self.run_tool()
        self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(self.record()["run_id"], record["run_id"])
        marker.unlink()
        result = self.run_tool("recover")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.fixture.assert_restored()

    def test_recovery_refuses_a_different_committed_source(self):
        # Seed a durable unresolved record without touching the simulated host.
        self.journal.mkdir()
        record = {"schema": 1, "run_id": "fixture", "phase": "deploying",
                  "source": str(self.root), "inventory": "inventory.json", "lock": str(self.lock),
                  "identity": recovery.identity(self.root, self.root / "inventory.json")}
        recovery.atomic_record(self.journal / "active.json", record)
        (self.root / "new-source.txt").write_text("changed committed source")
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Fixture", "-c",
                        "user.email=fixture@localhost", "commit", "-qm", "different source"], check=True)
        result = self.run_tool("recover")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("identity differs", result.stderr)
        self.assertEqual(self.record(), record)
        self.assertEqual(list(self.fixture.state.iterdir()), [])

    def test_wrapper_death_keeps_lock_until_its_ansible_child_finishes(self):
        self.interrupt_wrapper(signal.SIGKILL)

    def test_interactive_interrupt_stops_child_before_restoring(self):
        self.interrupt_wrapper(signal.SIGINT)

    def interrupt_wrapper(self, interruption):
        # Stop the real role at its file-backed candidate state. Only the wrapper
        # dies first: its surviving Ansible child must retain exclusion.
        self.fixture.variables["fixture_pause_role"] = "orchestrator_gateway"
        self.fixture.command()
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Fixture", "-c",
                        "user.email=fixture@localhost", "commit", "-qm", "pause fixture"], check=True)
        log = self.external / "killed-wrapper.log"
        with log.open("w") as output:
            proc = subprocess.Popen(self.command(), env=self.fixture.environment(),
                                    stdout=output, stderr=subprocess.STDOUT)
            try:
                # Readiness handshake: poll for the candidate pause marker. A fixed
                # short sleep is not deterministic under CPU load, so keep polling
                # with a generous deadline instead.
                deadline = time.monotonic() + 180
                while time.monotonic() < deadline:
                    gateway = self.fixture.state / "orchestrator_gateway.json"
                    if gateway.exists() and "candidate-fixture" in gateway.read_text():
                        break
                    if proc.poll() is not None:
                        self.fail(log.read_text())
                    time.sleep(0.2)
                else:
                    self.fail(log.read_text())
                proc.send_signal(interruption)
                if interruption == signal.SIGINT:
                    # Wait for the wrapper to exit; under load the ansible child can
                    # take longer to tear down, so poll with a large cumulative budget.
                    wait_deadline = time.monotonic() + 180
                    while time.monotonic() < wait_deadline:
                        if proc.poll() is not None:
                            break
                        time.sleep(0.2)
                    else:
                        proc.kill()
                        proc.wait()
                    self.assertNotEqual(proc.returncode, 0)
                    self.assertEqual(self.record()["phase"], "restored_verified", log.read_text())
                    self.assertEqual(self.record()["experiment_outcome"], "not_completed")
                    self.fixture.assert_restored()
                    return
                proc.wait(timeout=5)
                refused = self.run_tool("recover")
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn("lock is busy", refused.stderr)
                self.assertEqual(refused.returncode, 73, refused.stdout + refused.stderr)
                (self.fixture.state / "continue").touch()
                deadline = time.monotonic() + 120
                while time.monotonic() < deadline:
                    result = self.run_tool("recover")
                    if "lock is busy" not in result.stderr:
                        break
                    time.sleep(0.2)
                else:
                    self.fail("recover never observed a free lock")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(self.record()["experiment_outcome"], "not_completed")
                self.assertEqual(self.record()["phase"], "restored_verified")
                self.fixture.assert_restored()
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                # Let a surviving Ansible child leave the isolated pause even
                # when an assertion fails; no appliance process is involved.
                (self.fixture.state / "continue").touch()


if __name__ == "__main__":
    unittest.main()
