"""Offline contract checks for direct Vault to T5820 credential delivery."""
import importlib.util
import importlib.machinery
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest


ROOT = Path(__file__).resolve().parents[1]
FILES = ROOT / "roles" / "vault_platform_credentials" / "files"


def load_script(name: str, module_name: str):
    loader = importlib.machinery.SourceFileLoader(module_name, str(FILES / name))
    spec = importlib.util.spec_from_loader(module_name, loader)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def load_gateway_readiness(module_name: str):
    path = ROOT / "roles" / "orchestrator_gateway" / "files" / "gateway-readiness.py"
    loader = importlib.machinery.SourceFileLoader(module_name, str(path))
    spec = importlib.util.spec_from_loader(module_name, loader)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class VaultPlatformCredentialContractTests(unittest.TestCase):
    def test_secret_paths_are_exact_and_limited_to_t5820_consumers(self):
        helper = load_script("aihost-vault-apply-credentials.py", "vault_platform_apply")
        self.assertEqual(
            helper.SECRETS,
            {
                "gateway_client": ("local-ai/services/orchestrator-gateway/client-token", "token"),
                "opencode_client": ("local-ai/hosts/ai-5820-01/opencode-client-token", "token"),
                "vllm_compat": ("local-ai/services/vllm/api-key", "key"),
                "worker1": ("local-ai/services/inference/worker1-api-key", "key"),
                "worker2": ("local-ai/services/inference/worker2-api-key", "key"),
                "operator_client": ("local-ai/services/orchestrator-gateway/clients/operator-token", "token"),
                "qualification_client": ("local-ai/services/orchestrator-gateway/clients/qualification-token", "token"),
                "ansible_admin_client": ("local-ai/services/orchestrator-gateway/clients/ansible-admin-token", "token"),
            },
        )

    def test_client_registry_rewrite_matches_the_gateway_role_rendering_and_changes_only_named_digests(self):
        import json
        helper = load_script("aihost-vault-apply-credentials.py", "vault_platform_registry")
        doc = {"clients": [{"client_id": "nexus", "scopes": ["workload"], "token_sha256": "a" * 64},
                           {"client_id": "operator", "scopes": ["workload"], "token_sha256": "b" * 64}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "clients.json"
            path.write_text(json.dumps(doc, indent=4, sort_keys=True) + "\n")  # what to_nice_json renders
            self.assertEqual(helper.registry_with(path, {}), path.read_text())  # unchanged tokens: identical bytes
            updated = json.loads(helper.registry_with(path, {"operator": helper.token_digest("new")}))
        digests = {c["client_id"]: c["token_sha256"] for c in updated["clients"]}
        self.assertEqual(digests["nexus"], "a" * 64)
        self.assertEqual(digests["operator"], __import__("hashlib").sha256(b"new").hexdigest())

    def test_worker_probe_runs_as_the_gateway_account_and_keeps_the_key_out_of_argv(self):
        helper = load_script("aihost-vault-apply-credentials.py", "vault_platform_probe")
        calls = []

        def fake_run(argv, input=None, **kwargs):
            calls.append((argv, input))
            return type("R", (), {"stdout": "200\n", "returncode": 0})()
        with patch.object(helper.subprocess, "run", side_effect=fake_run):
            status = helper.http_status("http://127.0.0.1:8000/v1/models", "worker-secret", user="aihost-gateway")
        self.assertEqual(status, 200)
        argv, stdin = calls[0]
        self.assertEqual(argv[:4], ["runuser", "-u", "aihost-gateway", "--"])
        self.assertNotIn("worker-secret", " ".join(argv))
        self.assertEqual(stdin, "worker-secret")

    def test_restart_waits_for_engine_health_before_continuing(self):
        helper = load_script("aihost-vault-apply-credentials.py", "vault_platform_wait")
        statuses = iter([503, 503, "URLError", 200])
        with patch.object(helper, "http_status", side_effect=lambda *_, **__: next(statuses)), \
             patch.object(helper.time, "sleep") as sleep:
            helper.wait_until_healthy("http://127.0.0.1:8000/health", "worker1")
        self.assertEqual(sleep.call_count, 3)

    def test_restart_wait_gives_up_with_a_clear_error(self):
        helper = load_script("aihost-vault-apply-credentials.py", "vault_platform_wait_timeout")
        with patch.object(helper, "http_status", return_value=503), patch.object(helper.time, "sleep"), \
             patch.object(helper.time, "monotonic", side_effect=[0, 1, 2000]):
            with self.assertRaisesRegex(RuntimeError, "did not become healthy"):
                helper.wait_until_healthy("http://127.0.0.1:8000/health", "worker1", timeout=10)

    def test_atomic_write_is_content_idempotent_and_keeps_permissions(self):
        helper = load_script("aihost-vault-apply-credentials.py", "vault_platform_apply_atomic")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "credential"
            path.write_text("fixture-secret\n")
            path.chmod(0o400)
            self.assertFalse(helper.atomic_write(path, "fixture-secret\n"))
            self.assertTrue(helper.atomic_write(path, "replacement-fixture\n"))
            self.assertEqual(path.read_text(), "replacement-fixture\n")
            self.assertEqual(path.stat().st_mode & 0o777, 0o400)

    def test_gateway_readiness_uses_per_worker_file_and_endpoint(self):
        readiness = load_gateway_readiness("vault_gateway_readiness")
        with tempfile.TemporaryDirectory() as directory:
            token_file = Path(directory) / "worker-api-key"
            token_file.write_text("fixture-worker-token\n")
            captured = {}

            class Response:
                status = 200

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    return False

            def fake_urlopen(request, timeout):
                captured["url"] = request.full_url
                captured["authorization"] = request.get_header("Authorization")
                captured["timeout"] = timeout
                return Response()

            with patch.object(readiness.urllib.request, "urlopen", side_effect=fake_urlopen):
                self.assertTrue(readiness.ready({"token_file": str(token_file), "endpoint": "http://127.0.0.1:8001"}))
            self.assertEqual(captured["url"], "http://127.0.0.1:8001/v1/models")
            self.assertEqual(captured["authorization"], "Bearer fixture-worker-token")
            self.assertEqual(captured["timeout"], 5)

    def test_gateway_readiness_probes_authless_loopback_worker_without_authorization(self):
        readiness = load_gateway_readiness("vault_gateway_readiness_authless")
        captured = {}

        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *_args): return False

        def fake_urlopen(request, timeout):
            captured["authorization"] = request.get_header("Authorization")
            return Response()

        with patch.object(readiness.urllib.request, "urlopen", side_effect=fake_urlopen):
            self.assertTrue(readiness.ready({"auth_mode": "none", "endpoint": "http://127.0.0.1:18080"}))
        self.assertIsNone(captured["authorization"])

    def test_gateway_readiness_ignores_workers_stopped_for_candidate_qualification(self):
        readiness = load_gateway_readiness("vault_gateway_readiness_stopped")
        specs = [
            {"endpoint": "http://127.0.0.1:8000"},
            {"endpoint": "http://127.0.0.1:8001", "state": "stopped"},
            {"endpoint": "http://127.0.0.1:8003", "role": "candidate"},
        ]
        self.assertEqual(
            readiness.required_specs(specs),
            [specs[0], specs[2]],
        )

    def test_operator_sync_helper_does_not_emit_secret_contents(self):
        helper = load_script("update-opencode-vault-credential.py", "vault_opencode_refresh")
        self.assertIn("local-ai/hosts/ai-5820-01/opencode-client-token", (FILES / "update-opencode-vault-credential.py").read_text())
        self.assertIn('"changed": True', (FILES / "update-opencode-vault-credential.py").read_text())
        self.assertTrue(callable(helper.main))

    def test_snapshot_export_uses_a_scoped_approle_and_client_side_encryption(self):
        path = ROOT / "roles" / "vault_snapshot_backup" / "files" / "vault-encrypted-raft-backup.py"
        source = path.read_text()
        self.assertIn("auth/approle/login", source)
        self.assertIn("sys/storage/raft/snapshot", source)
        self.assertIn('"--symmetric"', source)
        self.assertIn('"AES256"', source)
        self.assertIn("downloaded.gpg", source)
        self.assertNotIn("VAULT_BACKUP_ROOT_TOKEN", source)

    def test_partial_restart_failure_restores_files_and_reconciles_all_services(self):
        helper = load_script("aihost-vault-apply-credentials.py", "vault_platform_transaction")
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "worker1-key"
            second = Path(directory) / "worker2-key"
            first.write_text("previous-worker1\n")
            second.write_text("previous-worker2\n")
            first.chmod(0o400)
            second.chmod(0o400)
            restarts = []
            failure_once = {"done": False}

            def restart(unit):
                restarts.append(unit)
                if unit == "worker2" and not failure_once["done"]:
                    failure_once["done"] = True
                    raise RuntimeError("injected restart failure")

            with self.assertRaisesRegex(RuntimeError, "previous state restored"):
                helper.apply_transaction(
                    [(first, "replacement-worker1\n", None, None), (second, "replacement-worker2\n", None, None)],
                    ["worker1", "worker2", "gateway"],
                    restart,
                    lambda: None,
                    lambda: self.assertEqual((first.read_text(), second.read_text()), ("previous-worker1\n", "previous-worker2\n")),
                )
            self.assertEqual(first.read_text(), "previous-worker1\n")
            self.assertEqual(second.read_text(), "previous-worker2\n")
            self.assertEqual(restarts, ["worker1", "worker2", "worker1", "worker2", "gateway"])
            self.assertEqual(first.stat().st_mode & 0o777, 0o400)
            self.assertEqual(second.stat().st_mode & 0o777, 0o400)

    def test_rollback_verification_failure_is_reported_explicitly(self):
        helper = load_script("aihost-vault-apply-credentials.py", "vault_platform_transaction_failure")
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "credential"
            target.write_text("previous-private-value\n")
            target.chmod(0o400)

            def fail_restart(_unit):
                raise RuntimeError("injected restart failure")

            with self.assertRaisesRegex(RuntimeError, "rollback could not restore") as error:
                helper.apply_transaction(
                    [(target, "replacement-private-value\n", None, None)],
                    ["gateway"],
                    fail_restart,
                    lambda: None,
                    lambda: (_ for _ in ()).throw(RuntimeError("injected boundary failure")),
                )
            self.assertNotIn("previous-private-value", str(error.exception))
            self.assertNotIn("replacement-private-value", str(error.exception))
            self.assertEqual(target.read_text(), "previous-private-value\n")

    def test_partial_file_promotion_restores_every_promoted_target(self):
        helper = load_script("aihost-vault-apply-credentials.py", "vault_platform_transaction_promotion")
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "worker1-key"
            second = Path(directory) / "worker2-key"
            first.write_text("previous-worker1\n")
            second.write_text("previous-worker2\n")
            first.chmod(0o400)
            second.chmod(0o400)
            real_replace = helper.os.replace
            fail_once = {"done": False}

            def failing_replace(source, destination):
                if Path(destination) == second and not fail_once["done"]:
                    fail_once["done"] = True
                    raise OSError("injected promotion failure")
                return real_replace(source, destination)

            restarted = []
            with patch.object(helper.os, "replace", side_effect=failing_replace):
                with self.assertRaisesRegex(RuntimeError, "previous state restored"):
                    helper.apply_transaction(
                        [(first, "replacement-worker1\n", None, None), (second, "replacement-worker2\n", None, None)],
                        ["worker1", "gateway"],
                        restarted.append,
                        lambda: None,
                        lambda: self.assertEqual((first.read_text(), second.read_text()), ("previous-worker1\n", "previous-worker2\n")),
                    )
            self.assertEqual(first.read_text(), "previous-worker1\n")
            self.assertEqual(second.read_text(), "previous-worker2\n")
            self.assertEqual(restarted, ["worker1", "gateway"])

    def test_staging_failure_leaves_active_files_untouched_without_reconciliation(self):
        helper = load_script("aihost-vault-apply-credentials.py", "vault_platform_transaction_stage_failure")
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "worker1-key"
            second = Path(directory) / "worker2-key"
            first.write_text("previous-worker1\n")
            second.write_text("previous-worker2\n")
            first.chmod(0o400)
            second.chmod(0o400)
            restarts = []
            with patch.object(helper, "_stage_file", side_effect=OSError("injected staging failure")):
                with self.assertRaisesRegex(RuntimeError, "before promotion"):
                    helper.apply_transaction(
                        [(first, "replacement-worker1\n", None, None), (second, "replacement-worker2\n", None, None)],
                        ["worker1", "worker2", "gateway"],
                        restarts.append,
                        lambda: None,
                        lambda: None,
                    )
            self.assertEqual((first.read_text(), second.read_text()), ("previous-worker1\n", "previous-worker2\n"))
            self.assertEqual(restarts, [])

    def test_replacement_validation_failure_restores_and_reconciles_previous_state(self):
        helper = load_script("aihost-vault-apply-credentials.py", "vault_platform_transaction_validation_failure")
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "gateway-key"
            target.write_text("previous-gateway-key\n")
            target.chmod(0o400)
            restarts = []
            old_verified = []

            def verify_new():
                self.assertEqual(target.read_text(), "replacement-gateway-key\n")
                raise RuntimeError("injected replacement authentication/health validation failure")

            def verify_old():
                self.assertEqual(target.read_text(), "previous-gateway-key\n")
                old_verified.append(True)

            with self.assertRaisesRegex(RuntimeError, "previous state restored"):
                helper.apply_transaction(
                    [(target, "replacement-gateway-key\n", None, None)],
                    ["gateway"],
                    restarts.append,
                    verify_new,
                    verify_old,
                )
            self.assertEqual(target.read_text(), "previous-gateway-key\n")
            self.assertEqual(restarts, ["gateway", "gateway"])
            self.assertEqual(old_verified, [True])

    def test_opencode_local_credential_can_be_restored_without_emitting_value(self):
        helper = load_script("update-opencode-vault-credential.py", "vault_opencode_backup")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "opencode.env"
            backup = root / "tmpfs" / "previous"
            target.write_text("export T5820_CLIENT_TOKEN='prior-fixture'\n")
            target.chmod(0o600)
            helper.backup_output(target, backup)
            target.write_text("export T5820_CLIENT_TOKEN='new-fixture'\n")
            helper.restore_output(target, backup)
            self.assertEqual(target.read_text(), "export T5820_CLIENT_TOKEN='prior-fixture'\n")
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)

            missing = root / "missing.env"
            missing_backup = root / "tmpfs" / "missing"
            helper.backup_output(missing, missing_backup)
            missing.write_text("temporary\n")
            helper.restore_output(missing, missing_backup)
            self.assertFalse(missing.exists())


if __name__ == "__main__":
    unittest.main()


def test_production_worker_roster():
    import json
    import jinja2
    import yaml

    settings = yaml.safe_load((FILES.parent / "defaults/main.yml").read_text())
    settings.update(yaml.safe_load((ROOT / "inventory/production/host_vars/ai-5820-01.yml").read_text()))
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    env.filters["to_json"] = json.dumps
    template = env.from_string((FILES.parent / "templates/platform-credentials.json.j2").read_text())
    workers = json.loads(template.render(**settings))["workers"]
    settings["orchestrator_gateway_workers"].insert(0, {
        "engine": "strata", "port": 8001, "state": "stopped", "credential_source": "/retired",
    })
    assert json.loads(template.render(**settings))["workers"] == workers
    settings["llama_cpp_container_workers"]["worker2"] = {
        "state": "stopped", "config_dir": "/retired", "service_name": "retired.service", "port": 8001,
    }
    assert json.loads(template.render(**settings))["workers"] == workers
    helper = load_script("aihost-vault-apply-credentials.py", "roster")
    assert [(w["name"], w["unit"], w["port"], str(helper.worker_key_file(w))) for w in workers] == [
        ("worker1", "aihost-llama-gpu0.service", 8002, "/etc/local-ai/llama/ornith15-gpu0/worker-api-key"),
        ("worker2", "aihost-strata-worker.service", 8001, "/etc/local-ai/llama/worker2/worker-api-key"),
    ]


def test_rollback_uses_original_owner_and_mode(tmp_path):

    helper = load_script("aihost-vault-apply-credentials.py", "rollback_owner")
    target = tmp_path / "token"
    target.write_text("previous")
    target.chmod(0o400)
    original = target.stat()
    proposed = (original.st_uid + 1, original.st_gid + 1, 0o600)
    with patch.object(helper, "_desired_owner", return_value=proposed), patch.object(helper.os, "fchown") as chown:
        with pytest.raises(RuntimeError, match="previous state restored"):
            helper.apply_transaction([(target, "next", "new", "new")], [], None,
                                     lambda: (_ for _ in ()).throw(ValueError()), lambda: None)
    assert chown.call_args.args[1:] == (original.st_uid, original.st_gid)
    assert target.stat().st_mode == original.st_mode
    assert target.read_text() == "previous"


def test_rollback_replace_failure_cleans_private_stage(tmp_path):

    helper = load_script("aihost-vault-apply-credentials.py", "rollback_cleanup")
    target = tmp_path / "token"
    target.write_text("previous")
    replace = helper.os.replace

    def publish(source, dest):
        if Path(source).read_text() == "previous":
            raise OSError("rollback failed")
        replace(source, dest)

    with patch.object(helper.os, "replace", side_effect=publish):
        with pytest.raises(RuntimeError, match="rollback could not restore"):
            helper.apply_transaction([(target, "next", None, None)], [], None,
                                     lambda: (_ for _ in ()).throw(ValueError()), lambda: None)
    assert list(tmp_path.iterdir()) == [target]


def test_gateway_restart_uses_operator_credential():
    helper = load_script("aihost-vault-apply-credentials.py", "gateway_auth")
    with patch.object(helper, "http_status", return_value=200) as probe:
        helper.wait_until_healthy("http://127.0.0.1:8010/health", "gateway", key="fixture")
    assert probe.call_args.kwargs["key"] == "fixture"


def test_metadata_failure_closes_private_file_descriptors(tmp_path):
    import errno
    import os

    helper = load_script("aihost-vault-apply-credentials.py", "stage_metadata")
    target = tmp_path / "token"
    target.write_text("original")
    for write in (lambda: helper.atomic_write(target, "next"),
                  lambda: helper._stage_file(target, b"next", (0, 0, 0o400))):
        with patch.object(helper.os, "fchown", side_effect=PermissionError) as assign:
            with pytest.raises(PermissionError):
                write()
        fd = assign.call_args.args[0]
        with pytest.raises(OSError) as failure:
            os.fstat(fd)
        assert failure.value.errno == errno.EBADF
        assert list(tmp_path.iterdir()) == [target]
        assert target.read_text() == "original"


@pytest.mark.parametrize("drift", ["bytes", "mode", "link", "recreated"])
def test_rollback_detects_restart_drift_despite_healthy_probe(tmp_path, drift):
    helper = load_script("aihost-vault-apply-credentials.py", "rollback_drift")
    target = tmp_path / "worker"
    if drift != "recreated":
        target.write_text("previous")
        target.chmod(0o600)
    calls = []

    def restart(unit):
        calls.append(unit)
        if len(calls) == 1:
            raise RuntimeError("restart failed")
        if drift == "bytes":
            target.write_text("altered")
        elif drift == "mode":
            target.chmod(0o400)
        elif drift == "link":
            target.rename(tmp_path / "other")
            target.symlink_to("other")
        else:
            target.symlink_to("missing")

    with patch.object(helper.os, "fchown"), pytest.raises(RuntimeError, match="rollback could not restore"):
        helper.apply_transaction([(target, "next", None, None)], ["worker"], restart,
                                 lambda: None, lambda: None)
    assert calls == ["worker", "worker"]


@pytest.mark.parametrize("drift", ["bytes", "mode", "link"])
def test_migration_rechecks_promoted_files_after_healthy_restart(tmp_path, drift):
    helper = load_script("aihost-vault-apply-credentials.py", "promotion_drift")
    target = tmp_path / "worker"
    target.write_text("previous")
    target.chmod(0o600)
    calls = []

    def restart(unit):
        calls.append(unit)
        if len(calls) != 1:
            return
        if drift == "bytes":
            target.write_text("altered")
        elif drift == "mode":
            target.chmod(0o400)
        else:
            target.rename(tmp_path / "other")
            target.symlink_to("other")

    with pytest.raises(RuntimeError, match="previous state restored"):
        helper.apply_transaction([(target, "next", None, None)], ["worker"], restart,
                                 lambda: None, lambda: None)
    assert calls == ["worker", "worker"]
    assert not target.is_symlink() and target.read_text() == "previous"
    assert target.stat().st_mode & 0o777 == 0o600


def test_migration_cleanup_preserves_reused_stage_names(tmp_path):
    helper = load_script("aihost-vault-apply-credentials.py", "stage_reuse")
    target = tmp_path / "worker"
    target.write_text("previous")
    replace = helper.os.replace
    reused = []

    def publish(source, dest):
        replace(source, dest)
        reused.append(Path(source))
        Path(source).write_text("other writer")

    with patch.object(helper.os, "replace", side_effect=publish), pytest.raises(RuntimeError, match="previous state restored"):
        helper.apply_transaction([(target, "next", None, None)], [], None,
                                 lambda: (_ for _ in ()).throw(ValueError()), lambda: None)
    assert len(reused) == 2
    assert all(path.is_file() and path.read_text() == "other writer" for path in reused)


def test_migration_interruption_removes_unpublished_stage(tmp_path):
    helper = load_script("aihost-vault-apply-credentials.py", "stage_interrupt")
    target = tmp_path / "worker"
    target.write_text("previous")
    with patch.object(helper.os, "fsync", side_effect=KeyboardInterrupt), pytest.raises(RuntimeError, match="before promotion"):
        helper.apply_transaction([(target, "next", None, None)], [], None, lambda: None, lambda: None)
    assert list(tmp_path.iterdir()) == [target]
    assert target.read_text() == "previous"


@pytest.mark.parametrize("rollback", [False, True])
@pytest.mark.parametrize("observe", [False, True])
def test_mixed_migration_detects_unchanged_credential_drift(tmp_path, rollback, observe):
    helper = load_script("aihost-vault-apply-credentials.py", "mixed_drift")
    changed = tmp_path / "changed"
    unchanged = tmp_path / "unchanged"
    changed.write_text("previous")
    unchanged.write_text("matching")
    inode = unchanged.stat().st_ino
    calls = []

    def restart(unit):
        calls.append(unit)
        if rollback and len(calls) == 1:
            raise RuntimeError("restart failed")
        unchanged.write_text("other writer")

    targets = [(changed, "next", None, None)]
    if not observe:
        targets.append((unchanged, "matching", None, None))
    with pytest.raises(RuntimeError, match="rollback could not restore"):
        helper.apply_transaction(targets, ["worker"], restart, lambda: None, lambda: None,
                                 observed={unchanged: b"matching"} if observe else {})
    assert calls == ["worker", "worker"]
    assert changed.read_text() == "previous"
    assert unchanged.stat().st_ino == inode
    assert unchanged.read_text() == "other writer"
