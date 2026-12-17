"""Execute the real candidate play against file-backed, localhost-only roles.

These tests prove Ansible control flow, not GPU or deployed gateway recovery.
The SIGKILL case records the boundary: rescue cannot run after its controller dies.
Run with python3 -m unittest discover -s tests -p test_candidate_failure_execution.py -v.
"""
import json
import yaml
import fcntl
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
ANSIBLE = shutil.which("ansible-playbook")


@unittest.skipUnless(ANSIBLE and shutil.which("flock"), "requires Ansible and flock")
class CandidateFailureExecution(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="candidate-failure-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = self.root / "state"
        self.state.mkdir()
        # Copy the production control flow byte-for-byte. Only the invoked roles
        # are doubles; there is no production inventory, SSH or GPU access.
        self.play = self.root / "candidate.yml"
        self.play.write_bytes((ROOT / "playbooks/candidate.yml").read_bytes())
        self.inventory = self.root / "inventory.json"
        self.inventory.write_text(json.dumps({"all": {"children": {"inference": {
            "hosts": {"fixture": {"ansible_connection": "local",
                                  "ansible_python_interpreter": "/usr/bin/python3"}}
        }}}}))
        self.config = self.root / "ansible.cfg"
        self.config.write_text("[defaults]\nretry_files_enabled=False\n"
                               "host_key_checking=True\n")
        self.variables = {
            "ansible_become": False,
            "candidate": "fixture",
            "llama_cpp_container_digest": "sha256:" + "a" * 64,
            "fixture_state": str(self.state),
            "llama_cpp_container_workers": {"lead": {"gpu": 0, "state": "started"},
                                             "deep": {"state": "started"}},
            "orchestrator_gateway_workers": [
                {"worker_id": "lead", "state": "started", "pool": "lead"},
                {"worker_id": "deep", "state": "started", "pool": "deep"}],
            "orchestrator_gateway_model_aliases": {"engineering/lead": {"pool": "lead"}},
            "llama_cpp_container_candidate_profiles": {"fixture": {
                "replaces": "lead", "replaces_gateway_worker_id": "lead",
                "worker": {"gpu": 0, "state": "started"},
                "gateway_worker": {"worker_id": "candidate-fixture", "pool": "candidate",
                                   "runtime_image_digest": "sha256:" + "a" * 64}}},
        }
        for role, expression in (
            ("llama_cpp_container", "llama_cpp_container_workers"),
            ("orchestrator_gateway", "orchestrator_gateway_workers"),
        ):
            directory = self.root / "roles" / role / "tasks"
            directory.mkdir(parents=True)
            (directory / "main.yml").write_text("\n".join([
                "---", "- name: Record the configuration presented to the role",
                "  ansible.builtin.copy:",
                f"    dest: '{{{{ fixture_state }}}}/{role}.json'",
                f"    content: '{{{{ {expression} | to_json }}}}'",
                "    mode: '0600'",
                "- name: Inject a role failure after configuration changed",
                "  ansible.builtin.fail:", "    msg: isolated role failure",
                f"  when: fixture_fail_role | default('') == '{role}' and 'candidate-fixture' in llama_cpp_container_workers",
                "- name: Pause with candidate configuration installed",
                "  ansible.builtin.wait_for:",
                "    path: '{{ fixture_state }}/continue'", "    timeout: 60",
                f"  when: fixture_pause_role | default('') == '{role}' and 'candidate-fixture' in llama_cpp_container_workers",
                "",
            ]))

    def command(self, **extra):
        inventory = json.loads(self.inventory.read_text())
        inventory["all"]["children"]["inference"]["vars"] = self.variables
        self.inventory.write_text(json.dumps(inventory))
        values = self.root / "variables.json"
        # Inventory defaults must remain overridable by the play's set_fact;
        # passing them as extra vars would prevent the candidate swap itself.
        values.write_text(json.dumps(extra))
        return [ANSIBLE, "-i", str(self.inventory), str(self.play), "-e", "@" + str(values)]

    def environment(self):
        return {**os.environ, "ANSIBLE_CONFIG": str(self.config),
                "ANSIBLE_ROLES_PATH": str(self.root / "roles"),
                "ANSIBLE_FILTER_PLUGINS": str(ROOT / "filter_plugins"),
                "ANSIBLE_LOCAL_TEMP": str(self.root / "ansible-temp")}

    def run_play(self, **extra):
        result = subprocess.run(self.command(**extra), env=self.environment(),
                                cwd=self.root, capture_output=True, text=True, timeout=60)
        return result

    def read(self, role):
        return json.loads((self.state / (role + ".json")).read_text())

    def assert_restored(self):
        self.assertEqual(self.read("llama_cpp_container"), self.variables["llama_cpp_container_workers"])
        self.assertEqual(self.read("orchestrator_gateway"), self.variables["orchestrator_gateway_workers"])

    def test_production_profiles_and_cleanup(self):
        host = yaml.safe_load((ROOT / "inventory/production/host_vars/ai-5820-01.yml").read_text())
        profiles = host["llama_cpp_container_candidate_profiles"]
        self.assertGreaterEqual(len(profiles), 5)
        for profile in profiles.values():
            target = host["llama_cpp_container_workers"][profile["replaces"]]
            self.assertEqual(profile["replaces_gateway_worker_id"], target["worker_id"])
            self.assertEqual(profile["worker"]["gpu"], 0)
            image = profile["worker"].get("image_ref", "default@" + host["llama_cpp_container_digest"])
            self.assertEqual(image.split("@")[-1], profile["gateway_worker"]["runtime_image_digest"])
        self.assertTrue({"aihost-llama-candidate-flashnext.service", "aihost-llama-candidate-qwen38.service"}
                        <= set(host["llama_cpp_container_retired_candidate_units"]))

    def test_candidate_retirement_requires_inactive_service(self):
        tasks = yaml.safe_load((ROOT / "roles/llama_cpp_container/tasks/main.yml").read_text())
        first = next(i for i, t in enumerate(tasks) if t["name"].startswith("Find candidate units"))
        end = next(i for i, t in enumerate(tasks) if t["name"].startswith("Remove retired candidate"))
        start = next(i for i, t in enumerate(tasks) if t.get("ansible.builtin.include_tasks") == "start_worker.yml")
        self.assertLess(end, start)
        steps = tasks[first:end + 1]
        unit = self.state / "fixture.service"
        # Keep Ansible loops, conditions and failure handling. Replace systemd with local commands.
        for task in steps:
            if "ansible.builtin.command" in task:
                status = "active" if task["name"].startswith("Inspect") else "{{ fixture_status }}"
                fields = task["ansible.builtin.command"]["argv"]
                prefix = "LoadState=loaded\n" if "--property=LoadState" in fields else ""
                task["ansible.builtin.command"]["argv"] = [
                    "/usr/bin/printf", prefix + "ActiveState=%s\n", status]
            elif "ansible.builtin.systemd_service" in task:
                del task["ansible.builtin.systemd_service"]
                task["ansible.builtin.command"] = {"argv": ["{{ fixture_stop }}"]}
            elif "ansible.builtin.file" in task:
                task["ansible.builtin.file"]["path"] = str(unit)
            else:
                self.assertIn("ansible.builtin.set_fact", task)
        self.play.write_text(yaml.safe_dump([dict(hosts="inference", gather_facts=False, tasks=steps)]))
        self.variables.update(llama_cpp_container_enabled=True, llama_cpp_container_workers={},
                              llama_cpp_container_candidate_profiles={
                                  "fixture": {"worker": {"service_name": unit.name}}})
        for stop, state, ok in [("/bin/false", "inactive", False), ("/bin/true", "active", False),
                                ("/bin/true", "", False), ("/bin/true", "inactive", True)]:
            with self.subTest(stop=stop, state=state):
                unit.write_text("fixture")
                result = self.run_play(fixture_stop=stop, fixture_status=state)
                self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
                self.assertEqual(unit.exists(), not ok)

    def test_invalid_lender_fails_before_any_role(self):
        for worker, gateway in [
            ({"worker_id": "deep"}, {}),
            ({"state": "stopped"}, {}),
            ({}, {"state": "stopped"}),
            ({}, {"role": "candidate"}),
            ({"gpu": 1}, {}),
        ]:
            with self.subTest(worker=worker, gateway=gateway):
                self.variables["llama_cpp_container_workers"]["lead"] = {"gpu": 0, "state": "started", **worker}
                self.variables["orchestrator_gateway_workers"][0] = {
                    "worker_id": "lead", "state": "started", "pool": "lead", **gateway}
                result = self.run_play()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("active production worker", result.stdout)
                self.assertEqual(list(self.state.iterdir()), [])

    def test_wrong_candidate_digest_blocks_swap_but_not_return(self):
        profile = self.variables["llama_cpp_container_candidate_profiles"]["fixture"]
        profile["gateway_worker"]["runtime_image_digest"] = "sha256:" + "a" * 64
        self.variables["llama_cpp_container_digest"] = "sha256:" + "b" * 64
        result = self.run_play()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("candidate image", result.stdout)
        self.assertEqual(list(self.state.iterdir()), [])
        result = self.run_play(candidate_state="absent")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_restored()
        profile["worker"]["image_ref"] = "localhost/fixture@" + profile["gateway_worker"]["runtime_image_digest"]
        result = self.run_play()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_pinned_production_settings_cannot_split_the_swap(self):
        for key in ("llama_cpp_container_workers", "orchestrator_gateway_workers",
                    "orchestrator_gateway_model_aliases", "orchestrator_gateway_production_worker_count"):
            with self.subTest(key=key):
                result = self.run_play(**{key: self.variables.get(key, 2)})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Candidate configuration was overridden", result.stdout)
                self.assertEqual(list(self.state.iterdir()), [])

    def test_gateway_count_during_swap_and_rescue(self):
        host = yaml.safe_load((ROOT / "inventory/production/host_vars/ai-5820-01.yml").read_text())
        self.variables["orchestrator_gateway_workers"] = [
            {k: w[k] for k in ("state", "role", "worker_id") if k in w}
            for w in host["orchestrator_gateway_workers"]]
        self.variables["orchestrator_gateway_production_worker_count"] = host["orchestrator_gateway_production_worker_count"]
        profile = self.variables["llama_cpp_container_candidate_profiles"]["fixture"]
        profile["replaces_gateway_worker_id"] = host["llama_cpp_container_workers"]["worker1"]["worker_id"]
        self.variables["llama_cpp_container_workers"]["lead"]["worker_id"] = profile["replaces_gateway_worker_id"]
        tasks = yaml.safe_load((ROOT / "roles/orchestrator_gateway/tasks/main.yml").read_text())
        count = tasks[0]["ansible.builtin.assert"]["that"][0]
        role = self.root / "roles/orchestrator_gateway/tasks/main.yml"
        role.write_text(role.read_text() + yaml.safe_dump([{"ansible.builtin.assert": {"that": [count]}}]))
        result = self.run_play(candidate_drill_fail_after_swap=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("candidate_drill_fail_after_swap is set", result.stdout)
        self.assertIn("configuration was converged again", result.stdout)
        self.assert_restored()

    def test_candidate_admission_fence_precedes_workers_and_reverses_on_rescue(self):
        self.variables["orchestrator_gateway_enabled"] = True
        self.play = self.root / "playbooks/candidate.yml"
        self.play.parent.mkdir()
        self.play.write_bytes((ROOT / "playbooks/candidate.yml").read_bytes())
        tasks_dir = self.root / "tasks"
        tasks_dir.mkdir()
        source = ROOT / "tasks/candidate_fence.yml"
        if source.exists():
            fence = yaml.safe_load(source.read_text())
            for i, step in enumerate(fence):
                if "ansible.builtin.uri" in step:
                    fence[i] = {"ansible.builtin.assert": {"that": ["orchestrator_gateway_candidate_fenced"]},
                                "when": step["when"]}
            (tasks_dir / source.name).write_text(yaml.safe_dump(fence))
        (tasks_dir / "r5_drain.yml").write_text(yaml.safe_dump([{
            "ansible.builtin.set_fact": {
                "r5_targets": "{{ fixture_members | default(['lead', 'deep']) }}",
                "r5_owned": "{{ dict((fixture_members | default(['lead', 'deep'])) | zip([123, 456])) }}",
            }}]))
        worker = self.root / "roles/llama_cpp_container/tasks/main.yml"
        worker.write_text(yaml.safe_dump([{"ansible.builtin.assert": {"that": [
            "orchestrator_gateway_candidate_fenced | default(false)", "r5_targets | sort == r5_owned.keys() | list | sort"]}}])
                          + worker.read_text().removeprefix("---\n"))
        gateway = self.root / "roles/orchestrator_gateway/tasks/main.yml"
        gateway.write_text(gateway.read_text() + yaml.safe_dump([
            {"ansible.builtin.copy": {"content": "{{ candidate_r5_transfer | to_json }}",
                                      "dest": "{{ fixture_state }}/{{ 'swap' if 'candidate-fixture' in "
                                              "llama_cpp_container_workers else 'restore' }}.json"}},
            {"ansible.builtin.set_fact": {
                "orchestrator_gateway_candidate_fenced": False,
                "fixture_members": "{{ ['candidate-fixture', 'deep'] if 'candidate-fixture' in "
                                   "llama_cpp_container_workers else ['lead', 'deep'] }}"}}]))
        result = self.run_play(candidate_drill_fail_after_swap=True)
        self.assertIn("candidate_drill_fail_after_swap is set", result.stdout)
        self.assertIn("configuration was converged again", result.stdout)
        self.assertEqual(self.read("swap"), {"outgoing": "lead", "incoming": "candidate-fixture"})
        self.assertEqual(self.read("restore"), {"outgoing": "candidate-fixture", "incoming": "lead"})
        result = self.run_play(candidate_drill_fail_after_workers=True)
        self.assertIn("configuration was converged again", result.stdout)
        self.assertEqual(self.read("restore"), {})
        self.assert_restored()

    def test_successful_swap_and_explicit_restoration(self):
        result = self.run_play()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        workers = self.read("llama_cpp_container")
        self.assertEqual(workers["lead"]["state"], "stopped")
        self.assertEqual(workers["deep"], self.variables["llama_cpp_container_workers"]["deep"])
        self.assertIn("candidate-fixture", workers)
        result = self.run_play(candidate_state="absent")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_restored()

    def test_non_reasoning_candidate_swap_and_restoration(self):
        self.variables["llama_cpp_container_candidate_profiles"]["fixture"]["reasoning_budget"] = 0
        # Capture orchestrator_gateway_model_aliases alongside workers in the role double.
        gw_task = self.root / "roles/orchestrator_gateway/tasks/main.yml"
        gw_task.write_text(gw_task.read_text() + (
            "- name: Record aliases\n"
            "  ansible.builtin.copy:\n"
            "    dest: '{{ fixture_state }}/aliases.json'\n"
            "    content: '{{ orchestrator_gateway_model_aliases | to_json }}'\n"
            "    mode: '0600'\n"
        ))
        result = self.run_play()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        workers = self.read("llama_cpp_container")
        self.assertIsNone(workers["candidate-fixture"]["reasoning_budget"])
        gw_workers = {w["worker_id"]: w for w in self.read("orchestrator_gateway")}
        self.assertIsNone(gw_workers["candidate-fixture"]["reasoning_budget"])
        aliases = self.read("aliases")
        self.assertEqual(aliases["candidate/fixture"]["reasoning"],
                         {"mode": "off", "budget": 0, "answer_allowance": 8192})
        result = self.run_play(candidate_state="absent")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_restored()

    def test_role_failures_restore_and_preserve_failure_status(self):
        for role in ("llama_cpp_container", "orchestrator_gateway"):
            with self.subTest(role=role):
                result = self.run_play(fixture_fail_role=role)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("isolated role failure", result.stdout)
                self.assert_restored()

    def test_post_swap_failure_restores_and_preserves_failure_status(self):
        result = self.run_play(candidate_drill_fail_after_swap=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("candidate_drill_fail_after_swap is set", result.stdout)
        self.assert_restored()

    def test_killed_controller_requires_explicit_recovery(self):
        self.interrupt_controller(signal.SIGKILL)

    def test_cancelled_controller_requires_explicit_recovery(self):
        self.interrupt_controller(signal.SIGTERM)

    def interrupt_controller(self, interruption):
        log = self.root / "interrupted.log"
        with log.open("w") as output:
            proc = subprocess.Popen(self.command(fixture_pause_role="orchestrator_gateway"),
                                    cwd=self.root, env=self.environment(),
                                    stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                deadline = time.monotonic() + 45
                while time.monotonic() < deadline:
                    gateway = self.state / "orchestrator_gateway.json"
                    if gateway.exists() and "candidate-fixture" in gateway.read_text():
                        break
                    if proc.poll() is not None:
                        self.fail(log.read_text())
                    time.sleep(0.1)
                else:
                    self.fail("candidate state not reached: " + log.read_text())
                os.killpg(proc.pid, interruption)
                proc.wait(timeout=10)
                # This is a characterized gap, not a passing automatic-recovery claim.
                self.assertIn("candidate-fixture", self.read("llama_cpp_container"))
                result = self.run_play(candidate_state="absent")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assert_restored()
            finally:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait(timeout=10)


@unittest.skipUnless(shutil.which("flock"), "requires flock")
class QualificationLockExecution(unittest.TestCase):
    def test_contender_cannot_release_an_existing_owners_lock(self):
        with tempfile.TemporaryDirectory(prefix="qualification-lock-") as directory:
            lock = Path(directory) / "lock"
            with lock.open("w") as owner:
                fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
                for _ in range(2):
                    contender = subprocess.run(["flock", "--nonblock", str(lock), "true"], timeout=5)
                    self.assertEqual(contender.returncode, 1)
            released = subprocess.run(["flock", "--nonblock", str(lock), "true"], timeout=5)
            self.assertEqual(released.returncode, 0)

    def test_dead_holder_leaves_no_stale_file_lock(self):
        with tempfile.TemporaryDirectory(prefix="qualification-lock-") as directory:
            lock, ready = Path(directory) / "lock", Path(directory) / "ready"
            script = "import pathlib,sys,time; pathlib.Path(sys.argv[1]).touch(); time.sleep(30)"
            proc = subprocess.Popen(["flock", "--nonblock", str(lock), "/usr/bin/python3", "-c", script, str(ready)],
                                    start_new_session=True)
            try:
                deadline = time.monotonic() + 5
                while not ready.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(ready.exists())
                self.assertEqual(subprocess.run(["flock", "--nonblock", str(lock), "true"], timeout=5).returncode, 1)
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=5)
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    result = subprocess.run(["flock", "--nonblock", str(lock), "true"], timeout=5)
                    if result.returncode == 0:
                        break
                    self.assertEqual(result.returncode, 1)
                    time.sleep(0.01)
                else:
                    self.fail("lock remained held after its process group exited")
            finally:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
