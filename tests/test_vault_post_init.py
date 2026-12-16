"""Contract tests for repeatable Vault post-initialization convergence."""
import importlib.machinery
import importlib.util
import json
import os
import stat
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "roles/vault_post_init/files/vault-post-init.py"


def load_helper(script=SCRIPT):
    loader = importlib.machinery.SourceFileLoader("vault_post_init_helper", str(script))
    spec = importlib.util.spec_from_loader("vault_post_init_helper", loader)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class ExistingVault:
    def __init__(self, helper):
        self.helper = helper
        self.writes = []

    def request(self, method, path, payload=None, allow_missing=False):
        helper = self.helper
        if method == "GET" and path == "sys/health":
            return 200, {"initialized": True, "sealed": False}
        if method == "GET" and path == "sys/mounts":
            return 200, {"data": {"secret/": {"type": "kv", "options": {"version": "2"}}}}
        if method == "GET" and path == "sys/auth":
            return 200, {"data": {"approle/": {"type": "approle"}}}
        if method == "GET" and path == "sys/audit":
            return 200, {"data": {"file/": {"type": "file", "options": {"file_path": helper.AUDIT_FILE}}}}
        if method == "GET" and path.startswith("sys/policies/acl/"):
            name = path.rsplit("/", 1)[-1]
            policy = helper.WORKLOAD_POLICY if name == "t5820-platform" else helper.SNAPSHOT_POLICY
            return 200, {"data": {"policy": policy}}
        if method == "GET" and path.startswith("auth/approle/role/") and path.endswith("/role-id"):
            return 200, {"data": {"role_id": "role-id-fixture"}}
        if method == "GET" and path.startswith("auth/approle/role/"):
            name = path.rsplit("/", 1)[-1]
            return 200, {"data": helper.APPROLES[name]}
        if method == "POST" and path == "auth/approle/login":
            return 200, {"auth": {"client_token": "synthetic-token", "lease_duration": 60}}
        if method == "GET" and path.startswith("secret/data/"):
            return 200, {"data": {}}
        if method in ("POST", "PUT"):
            self.writes.append((method, path, payload))
            return 200, {"data": {}}
        if allow_missing:
            return 404, {}
        raise AssertionError(f"Unexpected Vault API request: {method} {path}")


class FreshVault:
    def __init__(self, helper):
        self.helper = helper
        self.mounts = {}
        self.auth = {}
        self.audit = {}
        self.policies = {}
        self.roles = {}
        self.secrets = {}
        self.role_ids = {}
        self.secret_ids = {}
        self.writes = []

    def request(self, method, path, payload=None, allow_missing=False):
        if method == "GET" and path == "sys/health":
            return 200, {"initialized": True, "sealed": False}
        if method == "GET" and path == "sys/mounts":
            return 200, {"data": self.mounts}
        if method == "GET" and path == "sys/auth":
            return 200, {"data": self.auth}
        if method == "GET" and path == "sys/audit":
            return 200, {"data": self.audit}
        if method == "GET" and path.startswith("sys/policies/acl/"):
            name = path.rsplit("/", 1)[-1]
            if name not in self.policies:
                return 404, {}
            return 200, {"data": {"policy": self.policies[name]}}
        if method == "PUT" and path == "sys/audit/file":
            self.audit["file/"] = {"type": payload["type"], "options": payload["options"]}
        elif method in ("POST", "PUT") and path.startswith("sys/mounts/"):
            name = path.split("/", 2)[-1] + "/"
            self.mounts[name] = {"type": payload["type"], "options": payload.get("options", {})}
        elif method == "POST" and path == "sys/auth/approle":
            self.auth["approle/"] = {"type": "approle"}
        elif method == "PUT" and path.startswith("sys/policies/acl/"):
            self.policies[path.rsplit("/", 1)[-1]] = payload["policy"]
        elif method == "POST" and path.startswith("auth/approle/role/") and path.endswith("/secret-id"):
            name = path.split("/")[3]
            secret_id = f"new-{name}-secret-id"
            self.secret_ids[name] = secret_id
            self.writes.append(path)
            return 200, {"data": {"secret_id": secret_id}}
        elif method == "POST" and path.startswith("auth/approle/role/"):
            name = path.rsplit("/", 1)[-1]
            self.roles[name] = payload
            self.role_ids.setdefault(name, f"new-{name}-role-id")
        elif method == "GET" and path.startswith("auth/approle/role/") and path.endswith("/role-id"):
            name = path.split("/")[3]
            return 200, {"data": {"role_id": self.role_ids.get(name, f"new-{name}-role-id")}}
        elif method == "GET" and path.startswith("auth/approle/role/"):
            name = path.rsplit("/", 1)[-1]
            if name not in self.roles:
                return 404, {}
            return 200, {"data": self.roles[name]}
        elif method == "POST" and path == "auth/approle/login":
            for name, secret_id in self.secret_ids.items():
                if payload.get("secret_id") == secret_id and payload.get("role_id") == self.role_ids[name]:
                    return 200, {"auth": {"client_token": "synthetic-token"}}
            raise self.helper.VaultError("Vault API operation failed with HTTP 400")
        elif method == "GET" and path.startswith("secret/data/"):
            secret_path = path.removeprefix("secret/data/")
            if secret_path not in self.secrets:
                return 404, {}
            return 200, {"data": {}}
        elif method == "POST" and path.startswith("secret/data/"):
            secret_path = path.removeprefix("secret/data/")
            self.secrets[secret_path] = payload["data"]
        else:
            if allow_missing:
                return 404, {}
            raise AssertionError(f"Unexpected Vault API request: {method} {path}")
        self.writes.append(path)
        return 200, {"data": {}}


class VaultPostInitTests(unittest.TestCase):
    def test_fresh_init_configuration_is_seeded_then_idempotent(self):
        helper = load_helper()
        fake = FreshVault(helper)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            handoff = root / "handoff"
            seed = root / "seed"
            handoff.mkdir(mode=0o700)
            seed.mkdir(mode=0o700)
            for name in helper.SEEDS:
                source = seed / name
                source.write_text(f"synthetic-{name}-credential\n")
                source.chmod(0o400)
            with patch.object(helper, "VaultAPI", return_value=fake):
                result = helper.converge("https://vault.invalid:8200", Path("ca"), Path("token"), handoff, seed)
                self.assertTrue(result["changed"])
                self.assertEqual(set(result["seeded_records"]), set(helper.SEEDS))
                self.assertTrue(result["workload_handoff_changed"])
                self.assertTrue(result["snapshot_handoff_changed"])
                first_write_count = len(fake.writes)
                for source in seed.iterdir():
                    source.unlink()
                seed.rmdir()
                result = helper.converge("https://vault.invalid:8200", Path("ca"), Path("token"), handoff, seed)
            self.assertFalse(result["changed"])
            self.assertEqual(len(fake.writes), first_write_count)
            self.assertEqual((handoff / "approle/secret-id").stat().st_mode & 0o777, 0o400)

    def test_converges_existing_configuration_without_writes_or_secret_rotation(self):
        helper = load_helper()
        fake = ExistingVault(helper)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            handoff = root / "handoff"
            seed = root / "seed"
            handoff.mkdir(mode=0o700)
            seed.mkdir(mode=0o700)
            for subdir in ("approle", "snapshot-approle"):
                (handoff / subdir).mkdir(mode=0o700)
                (handoff / subdir / "role-id").write_text("role-id-fixture\n")
                (handoff / subdir / "secret-id").write_text("secret-id-fixture\n")
                for path in (handoff / subdir).iterdir():
                    path.chmod(0o400)
            for name in helper.SEEDS:
                source = seed / name
                source.write_text("synthetic-bootstrap-value\n")
                source.chmod(0o400)
            with patch.object(helper, "VaultAPI", return_value=fake):
                result = helper.converge("https://vault.invalid:8200", Path("ca"), Path("token"), handoff, seed)
            self.assertFalse(result["changed"])
            self.assertFalse(result["workload_handoff_changed"])
            self.assertFalse(result["snapshot_handoff_changed"])
            self.assertEqual(fake.writes, [])
            self.assertEqual((handoff / "approle/secret-id").read_text(), "secret-id-fixture\n")

    def test_sealed_vault_is_unsealed_only_from_protected_file(self):
        helper = load_helper()

        class SealedVault:
            def __init__(self):
                self.sealed = True
                self.calls = []

            def request(self, method, path, payload=None, allow_missing=False):
                self.calls.append((method, path))
                if path == "sys/unseal":
                    self.sealed = False
                    return 200, {"sealed": False}
                return 200, {"initialized": True, "sealed": self.sealed}

        fake = SealedVault()
        with tempfile.TemporaryDirectory() as directory:
            key_file = Path(directory) / "share"
            key_file.write_text("fixture-unseal-share\n")
            key_file.chmod(0o400)
            result = helper.unseal_if_needed(fake, {"initialized": True, "sealed": True}, key_file)
            self.assertFalse(result["sealed"])
            self.assertEqual(fake.calls, [("POST", "sys/unseal"), ("GET", "sys/health")])

    def test_unseal_waits_through_raft_standby_until_active(self):
        # 2026-11-03 power-loss recovery: the unsealed node answered 429 (standby) once before electing itself.
        helper = load_helper()

        class ElectingVault:
            def __init__(self, standby_polls):
                self.standby_polls = standby_polls
                self.calls = []

            def request(self, method, path, payload=None, allow_missing=False):
                self.calls.append((method, path))
                if path == "sys/unseal":
                    return 200, {"sealed": False}
                if self.standby_polls:
                    self.standby_polls -= 1
                    return 429, {"initialized": True, "sealed": False, "standby": True}
                return 200, {"initialized": True, "sealed": False, "standby": False}

        with tempfile.TemporaryDirectory() as directory:
            key_file = Path(directory) / "share"
            key_file.write_text("fixture-unseal-share\n")
            key_file.chmod(0o400)
            fake = ElectingVault(standby_polls=2)
            with patch.object(helper.time, "sleep") as sleep:
                result = helper.unseal_if_needed(fake, {"initialized": True, "sealed": True}, key_file)
            self.assertFalse(result["standby"])
            self.assertEqual(fake.calls, [("POST", "sys/unseal")] + [("GET", "sys/health")] * 3)
            self.assertEqual(sleep.call_count, 2)

            stuck = ElectingVault(standby_polls=10**6)
            clock = iter(range(0, 10**6, 10))
            with patch.object(helper.time, "sleep"), patch.object(helper.time, "monotonic", lambda: next(clock)):
                with self.assertRaisesRegex(helper.VaultError, "no node became active"):
                    helper.unseal_if_needed(stuck, {"initialized": True, "sealed": True}, key_file)

    def test_converge_unseals_realistic_http_503_then_continues(self):
        helper = load_helper()

        class SealedFreshVault(FreshVault):
            def __init__(self, loaded_helper):
                super().__init__(loaded_helper)
                self.sealed = True
                self.health_statuses = []

            def request(self, method, path, payload=None, allow_missing=False):
                if method == "GET" and path == "sys/health":
                    status = 503 if self.sealed else 200
                    self.health_statuses.append(status)
                    return status, {"initialized": True, "sealed": self.sealed}
                if method == "POST" and path == "sys/unseal":
                    self.sealed = False
                    return 200, {"sealed": False}
                return super().request(method, path, payload, allow_missing)

        fake = SealedFreshVault(helper)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            handoff = root / "handoff"
            seed = root / "seed"
            handoff.mkdir(mode=0o700)
            seed.mkdir(mode=0o700)
            key_file = root / "unseal-share"
            key_file.write_text("fixture-unseal-share\n")
            key_file.chmod(0o400)
            for name in helper.SEEDS:
                source = seed / name
                source.write_text(f"synthetic-{name}-credential\n")
                source.chmod(0o400)
            with patch.object(helper, "VaultAPI", return_value=fake):
                result = helper.converge(
                    "https://vault.invalid:8200", Path("ca"), Path("token"), handoff, seed, key_file
                )
            self.assertTrue(result["changed"])
            self.assertEqual(fake.health_statuses, [503, 200])
            self.assertTrue(fake.mounts)
            self.assertIn("file/", fake.audit)

            for source in seed.iterdir():
                source.unlink()
            seed.rmdir()
            original = {path: fields.copy() for path, fields in fake.secrets.items()}
            with patch.object(helper, "VaultAPI", return_value=fake):
                fake.sealed = True
                args = ("https://vault.invalid:8200", Path("ca"), Path("token"), handoff, seed, key_file)
                result = helper.converge(*args)
                self.assertTrue(result["changed"])
                self.assertEqual(result["changed_resources"], ["unseal"])
                self.assertEqual(result["seeded_records"], [])
                key_file.unlink()
                self.assertFalse(helper.converge(*args)["changed"])
                self.assertEqual(fake.secrets, original)

                name = next(iter(helper.SEEDS))
                path, _ = helper.SEEDS[name]
                del fake.secrets[path]
                seed.mkdir(mode=0o700)
                source = seed / name
                source.write_text(f"synthetic-{name}-credential\n")
                source.chmod(0o400)
                result = helper.converge(*args)
                self.assertEqual(result["seeded_records"], [name])
                self.assertEqual(result["changed_resources"], ["workload-secret-bootstrap"])
                self.assertEqual(fake.secrets, original)

    def test_existing_records_need_no_bootstrap_files(self):
        helper = load_helper()
        fake = ExistingVault(helper)
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(helper.seed_missing_records(fake, Path(directory)), [])
        self.assertFalse(fake.writes)

    def test_missing_seed_required_for_absent_record(self):
        helper = load_helper()
        fake = FreshVault(helper)
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                helper.seed_missing_records(fake, Path(directory))
        self.assertFalse(fake.writes)

    def test_unexpected_health_503_fails_closed(self):
        helper = load_helper()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ca = root / "ca.crt"
            ca.write_text("test ca fixture")
            token = root / "token"
            token.write_text("fixture-token\n")
            token.chmod(0o400)
            with patch.object(helper.ssl, "create_default_context", return_value=object()):
                api = helper.VaultAPI("https://vault.invalid:8200", ca, token)
            error = urllib.error.HTTPError(
                "https://vault.invalid:8200/v1/sys/health", 503, "unavailable", {}, None
            )
            error.read = lambda: json.dumps({"initialized": True, "sealed": False}).encode()
            with patch.object(helper.urllib.request, "urlopen", side_effect=error):
                with self.assertRaisesRegex(helper.VaultError, "HTTP 503"):
                    api.request("GET", "sys/health")

            unrelated_error = urllib.error.HTTPError(
                "https://vault.invalid:8200/v1/sys/mounts", 503, "unavailable", {}, None
            )
            unrelated_error.read = lambda: b'{"initialized":true,"sealed":true}'
            with patch.object(helper.urllib.request, "urlopen", side_effect=unrelated_error):
                with self.assertRaisesRegex(helper.VaultError, "HTTP 503"):
                    api.request("GET", "sys/mounts")

    def test_health_api_accepts_only_documented_initialized_sealed_503(self):
        helper = load_helper()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ca = root / "ca.crt"
            ca.write_text("test ca fixture")
            token = root / "token"
            token.write_text("fixture-token\n")
            token.chmod(0o400)
            with patch.object(helper.ssl, "create_default_context", return_value=object()):
                api = helper.VaultAPI("https://vault.invalid:8200", ca, token)
            error = urllib.error.HTTPError(
                "https://vault.invalid:8200/v1/sys/health", 503, "sealed", {}, None
            )
            error.read = lambda: b'{"initialized":true,"sealed":true}'
            with patch.object(helper.urllib.request, "urlopen", side_effect=error):
                status, health = api.request("GET", "sys/health")
            self.assertEqual(status, 503)
            self.assertEqual(health, {"initialized": True, "sealed": True})


    def test_health_api_accepts_only_documented_unsealed_standby_429(self):
        helper = load_helper()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ca = root / "ca.crt"
            ca.write_text("test ca fixture")
            token = root / "token"
            token.write_text("fixture-token\n")
            token.chmod(0o400)
            with patch.object(helper.ssl, "create_default_context", return_value=object()):
                api = helper.VaultAPI("https://vault.invalid:8200", ca, token)
            for body, accepted in (
                (b'{"initialized":true,"sealed":false,"standby":true}', True),
                (b'{"initialized":true,"sealed":true,"standby":true}', False),
                (b'{"initialized":true,"sealed":false,"standby":false}', False),
                (b"not json", False),
            ):
                error = urllib.error.HTTPError(
                    "https://vault.invalid:8200/v1/sys/health", 429, "standby", {}, None
                )
                error.read = lambda body=body: body
                with patch.object(helper.urllib.request, "urlopen", side_effect=error):
                    if accepted:
                        self.assertEqual(api.request("GET", "sys/health")[0], 429)
                    else:
                        with self.assertRaisesRegex(helper.VaultError, "HTTP 429"):
                            api.request("GET", "sys/health")


class VaultRotationAndPolicyTests(unittest.TestCase):
    def test_workload_policy_grants_engine_neutral_worker_slots_read_only(self):
        helper = load_helper()
        policy = helper.WORKLOAD_POLICY
        for slot in ("worker1", "worker2"):
            self.assertIn(f"secret/data/local-ai/services/inference/{slot}-api-key", policy)
        self.assertNotIn("services/vllm/worker", policy)
        for client in ("operator", "qualification", "ansible-admin"):
            self.assertIn(f'path "secret/data/local-ai/services/orchestrator-gateway/clients/{client}-token" '
                          '{ capabilities = ["read"] }', policy)
        self.assertNotIn("create", policy)
        self.assertNotIn("update", policy)

    def test_rotation_writes_a_fresh_value_per_record_and_returns_only_names(self):
        helper = load_helper()
        fake = ExistingVault(helper)
        rotated = helper.rotate_records(fake, ["worker1", "worker2"])
        self.assertEqual(rotated, ["worker1", "worker2"])
        written = {path: payload["data"]["key"] for _, path, payload in fake.writes}
        self.assertEqual(set(written), {"secret/data/local-ai/services/inference/worker1-api-key",
                                        "secret/data/local-ai/services/inference/worker2-api-key"})
        values = list(written.values())
        self.assertTrue(all(len(v) == 43 and v.isalnum() for v in values))
        self.assertNotEqual(values[0], values[1])

    def test_retired_vllm_worker_records_are_removed_only_when_present(self):
        helper = load_helper()

        class Fake(ExistingVault):
            def request(self, method, path, payload=None, allow_missing=False):
                if method == "GET" and path.startswith("secret/metadata/"):
                    return (200, {}) if path.endswith("worker1-api-key") else (404, {})
                if method == "DELETE":
                    self.writes.append((method, path, payload))
                    return 204, {}
                return super().request(method, path, payload, allow_missing)

        fake = Fake(helper)
        self.assertEqual(helper.remove_retired_records(fake), ["local-ai/services/vllm/worker1-api-key"])
        self.assertEqual(fake.writes, [("DELETE", "secret/metadata/local-ai/services/vllm/worker1-api-key", None)])

    def test_rotation_rejects_unknown_records(self):
        helper = load_helper()
        with self.assertRaises(helper.VaultError):
            helper.rotate_records(ExistingVault(helper), ["not-a-record"])


class VaultInitHandoffTests(unittest.TestCase):
    def test_ambiguous_health_never_invokes_init(self):
        helper = load_helper(SCRIPT.with_name("vault-init-handoff.py"))
        with tempfile.TemporaryDirectory() as directory:
            for health in ({"sealed": True}, {"sealed": True, "initialized": 0}, None):
                run = Mock()
                with patch.object(helper, "read_health", return_value=health), self.assertRaises(helper.InitError):
                    helper.initialize("unused", Path("ca"), "vault", Path(directory), run=run)
                run.assert_not_called()

    def test_blank_recovery_values_are_never_published(self):
        helper = load_helper(SCRIPT.with_name("vault-init-handoff.py"))
        for share, token in (("", "token"), ("  ", "token"), ("share", "  ")):
            with tempfile.TemporaryDirectory() as directory:
                with self.assertRaises(helper.InitError):
                    helper.persist_record({"unseal_keys_b64": [share], "root_token": token}, Path(directory))
                self.assertFalse(list(Path(directory).iterdir()))

    def test_recovery_publication_preserves_concurrent_record(self):
        helper = load_helper(SCRIPT.with_name("vault-init-handoff.py"))
        sync = os.fsync
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            record = root / "vault-init-record.json"

            def publish_other(fd):
                if stat.S_ISREG(os.fstat(fd).st_mode):
                    record.write_bytes(b"other")
                    record.chmod(0o400)
                sync(fd)

            with patch.object(helper.os, "fsync", side_effect=publish_other):
                with self.assertRaises(helper.InitError):
                    helper.atomic_private_write(record, b"new")
            self.assertEqual(record.read_bytes(), b"other")
            self.assertEqual(list(root.iterdir()), [record])

    def test_failed_publication_sync_preserves_reused_temporary_name(self):
        helper = load_helper(SCRIPT.with_name("vault-init-handoff.py"))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            destination = root / "record"
            link = os.link
            staged = []

            def publish(source, target):
                staged.append(Path(source))
                link(source, target)

            def fail_sync(parent):
                staged[0].write_bytes(b"other writer")
                raise OSError("sync failed")

            with patch.object(helper.os, "link", side_effect=publish), patch.object(
                helper, "sync_directory", side_effect=fail_sync
            ), self.assertRaisesRegex(OSError, "sync failed"):
                helper.atomic_private_write(destination, b"fixture")
            self.assertEqual(destination.read_bytes(), b"fixture")
            self.assertEqual(staged[0].read_bytes(), b"other writer")

    def test_preflight_collision_preserves_other_writers_file(self):
        helper = load_helper(SCRIPT.with_name("vault-init-handoff.py"))
        link = os.link
        run = Mock()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            occupied = []

            def collide(source, destination):
                target = Path(destination)
                with target.open("xb") as stream:
                    stream.write(b"other writer")
                occupied.append(target)
                link(source, destination)

            with patch.object(helper, "read_health", return_value={"initialized": False, "sealed": True}), patch.object(
                helper.os, "link", side_effect=collide
            ), self.assertRaises(helper.InitError):
                helper.initialize("unused", Path("ca"), "vault", root, run=run)
            run.assert_not_called()
            self.assertEqual(len(occupied), 1)
            self.assertEqual(list(root.iterdir()), occupied)
            self.assertEqual(occupied[0].read_bytes(), b"other writer")

    def test_preflight_checks_exclusive_publication_before_init(self):
        helper = load_helper(SCRIPT.with_name("vault-init-handoff.py"))
        with tempfile.TemporaryDirectory() as directory:
            health = {"initialized": False, "sealed": True}
            with patch.object(helper, "read_health", return_value=health), patch.object(
                helper.os, "link", side_effect=OSError("unsupported")
            ), patch.object(helper.subprocess, "run") as run:
                with self.assertRaises(helper.InitError):
                    helper.initialize("unused", Path("ca"), "vault", Path(directory), run=run)
                run.assert_not_called()
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_recovery_publication_syncs_directory_after_each_rename(self):
        helper = load_helper(SCRIPT.with_name("vault-init-handoff.py"))
        sync = os.fsync
        events = []
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def observe(fd):
                info = os.fstat(fd)
                if stat.S_ISDIR(info.st_mode):
                    self.assertTrue(os.path.samestat(root.stat(), info))
                    events.append(len(list(root.iterdir())))
                else:
                    events.append("file")
                sync(fd)

            with patch.object(helper.os, "fsync", side_effect=observe):
                helper.persist_record({"unseal_keys_b64": ["share"], "root_token": "token"}, root)
            self.assertEqual(events, ["file", 1, "file", 2, "file", 3])

    def test_resume_rejects_foreign_handoff_before_publication(self):
        helper = load_helper(SCRIPT.with_name("vault-init-handoff.py"))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            record = {"unseal_keys_b64": ["share"], "root_token": "token"}
            with patch.object(helper.os, "geteuid", return_value=os.geteuid() + 1):
                with self.assertRaises(helper.InitError):
                    helper.persist_record(record, root)
            self.assertEqual(list(root.iterdir()), [])

    def test_resume_record_validates_before_read_and_completes_once(self):
        helper = load_helper(SCRIPT.with_name("vault-init-handoff.py"))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "vault-init-record.json"
            path.symlink_to(root / "missing")
            with self.assertRaises(helper.InitError):
                helper.resume_record(root)
            path.unlink()
            path.write_text('{"unseal_keys_b64":["share"],"root_token":"token"}\n')
            path.chmod(0o600)
            with self.assertRaises(helper.InitError):
                helper.resume_record(root)
            path.chmod(0o400)
            inode = path.stat().st_ino
            self.assertTrue(helper.resume_record(root)["changed"])
            self.assertFalse(helper.resume_record(root)["changed"])
            self.assertEqual(path.stat().st_ino, inode)
            self.assertEqual((root / "vault-unseal.key").read_text(), "share\n")
            self.assertEqual((root / "vault-root-token").read_text(), "token\n")

    def test_resume_retries_failed_final_directory_sync(self):
        helper = load_helper(SCRIPT.with_name("vault-init-handoff.py"))
        record = {"unseal_keys_b64": ["share"], "root_token": "token"}
        sync = os.fsync
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def fail_final(fd):
                if stat.S_ISDIR(os.fstat(fd).st_mode) and len(list(root.iterdir())) == 3:
                    raise OSError("directory sync failed")
                sync(fd)

            with patch.object(helper.os, "fsync", side_effect=fail_final):
                with self.assertRaisesRegex(OSError, "directory sync failed"):
                    helper.persist_record(record, root)
                originals = {path: path.stat().st_ino for path in root.iterdir()}
                self.assertEqual(len(originals), 3)
                with self.assertRaisesRegex(OSError, "directory sync failed"):
                    helper.persist_record(record, root)
            self.assertFalse(helper.persist_record(record, root)["changed"])
            self.assertEqual(originals, {path: path.stat().st_ino for path in root.iterdir()})

    def test_init_response_schema_is_saved_without_exposing_values(self):
        path = ROOT / "roles/vault_post_init/files/vault-init-handoff.py"
        loader = importlib.machinery.SourceFileLoader("vault_init_handoff", str(path))
        spec = importlib.util.spec_from_loader("vault_init_handoff", loader)
        helper = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(helper)
        with tempfile.TemporaryDirectory() as directory:
            handoff = Path(directory) / "handoff"
            handoff.mkdir(mode=0o700)
            with patch.object(helper, "read_health", return_value={"initialized": False, "sealed": True}):
                result = helper.initialize(
                    "https://vault.invalid:8200",
                    Path("ca"),
                    "vault",
                    handoff,
                    run=lambda *_args, **_kwargs: type("Result", (), {"stdout": '{"unseal_keys_b64":["fixture-share"],"root_token":"fixture-root"}'})(),
                )
            self.assertTrue(result["recovery_material_saved"])
            self.assertEqual((handoff / "vault-unseal.key").read_text(), "fixture-share\n")
            self.assertEqual((handoff / "vault-root-token").read_text(), "fixture-root\n")
            self.assertEqual((handoff / "vault-init-record.json").stat().st_mode & 0o777, 0o400)
            self.assertEqual(
                {entry.name for entry in handoff.iterdir()},
                {"vault-init-record.json", "vault-unseal.key", "vault-root-token"},
            )

    def test_init_refuses_an_already_initialized_vault_before_running_cli(self):
        path = ROOT / "roles/vault_post_init/files/vault-init-handoff.py"
        loader = importlib.machinery.SourceFileLoader("vault_init_guard", str(path))
        spec = importlib.util.spec_from_loader("vault_init_guard", loader)
        helper = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(helper)
        with tempfile.TemporaryDirectory() as directory:
            handoff = Path(directory) / "handoff"
            handoff.mkdir(mode=0o700)
            with patch.object(helper, "read_health", return_value={"initialized": True, "sealed": False}):
                with self.assertRaisesRegex(helper.InitError, "already initialized"):
                    helper.initialize("https://vault.invalid:8200", Path("ca"), "vault", handoff, run=lambda *_args, **_kwargs: self.fail("init CLI must not run"))

    def test_refuses_to_initialize_or_mutate_a_sealed_vault(self):
        helper = load_helper()

        class SealedVault(ExistingVault):
            def request(self, method, path, payload=None, allow_missing=False):
                if method == "GET" and path == "sys/health":
                    return 200, {"initialized": True, "sealed": True}
                return super().request(method, path, payload, allow_missing)

        fake = SealedVault(helper)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            handoff = root / "handoff"
            seed = root / "seed"
            handoff.mkdir()
            seed.mkdir()
            with patch.object(helper, "VaultAPI", return_value=fake):
                with self.assertRaisesRegex(helper.VaultError, "must already be initialized and unsealed"):
                    helper.converge("https://vault.invalid:8200", Path("ca"), Path("token"), handoff, seed)
            self.assertEqual(fake.writes, [])

    def test_init_never_runs_with_unsafe_mode_0755_handoff_directory(self):
        path = ROOT / "roles/vault_post_init/files/vault-init-handoff.py"
        loader = importlib.machinery.SourceFileLoader("vault_init_unsafe_handoff", str(path))
        spec = importlib.util.spec_from_loader("vault_init_unsafe_handoff", loader)
        helper = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(helper)
        with tempfile.TemporaryDirectory() as directory:
            handoff = Path(directory) / "handoff"
            handoff.mkdir(mode=0o700)
            handoff.chmod(0o755)
            calls = []

            def run(*_args, **_kwargs):
                calls.append(True)
                return type("Result", (), {"stdout": '{"unseal_keys_b64":["fixture-share"],"root_token":"fixture-root"}'})()

            with patch.object(helper, "read_health", return_value={"initialized": False, "sealed": True}):
                with self.assertRaisesRegex(helper.InitError, "mode 0700"):
                    helper.initialize("https://vault.invalid:8200", Path("ca"), "vault", handoff, run=run)
            self.assertEqual(calls, [])
            self.assertEqual(list(handoff.iterdir()), [])

    def test_init_never_runs_when_atomic_persistence_preflight_fails(self):
        path = ROOT / "roles/vault_post_init/files/vault-init-handoff.py"
        loader = importlib.machinery.SourceFileLoader("vault_init_unwritable_handoff", str(path))
        spec = importlib.util.spec_from_loader("vault_init_unwritable_handoff", loader)
        helper = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(helper)
        with tempfile.TemporaryDirectory() as directory:
            handoff = Path(directory) / "handoff"
            handoff.mkdir(mode=0o700)
            calls = []

            def run(*_args, **_kwargs):
                calls.append(True)
                return type("Result", (), {"stdout": '{"unseal_keys_b64":["fixture-share"],"root_token":"fixture-root"}'})()

            with patch.object(helper, "read_health", return_value={"initialized": False, "sealed": True}), patch.object(
                helper, "sync_directory", side_effect=[None, OSError("injected publication sync failure")]
            ):
                with self.assertRaisesRegex(helper.InitError, "persistence preflight"):
                    helper.initialize("https://vault.invalid:8200", Path("ca"), "vault", handoff, run=run)
            self.assertEqual(calls, [])
            self.assertEqual(list(handoff.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
