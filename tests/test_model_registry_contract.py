from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

ROLE_DIR = REPO_ROOT / "roles" / "model_registry"


def load_yaml(path: Path) -> object:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_filters():
    spec = importlib.util.spec_from_file_location(
        "aihost_validators_under_test", REPO_ROOT / "filter_plugins" / "aihost_validators.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module.FilterModule().filters()


class ModelRegistryStructureTests(unittest.TestCase):
    REQUIRED_ROLE_FILES = (
        "defaults/main.yml",
        "tasks/main.yml",
        "tasks/catalog.yml",
        "tasks/materialize.yml",
        "tasks/download_model.yml",
        "tasks/disk_budget.yml",
        "tasks/gc.yml",
        "tasks/prune_model_revisions.yml",
        "tasks/evidence.yml",
        "handlers/main.yml",
        "meta/main.yml",
    )

    def test_role_files_present(self) -> None:
        for relative in self.REQUIRED_ROLE_FILES:
            self.assertTrue((ROLE_DIR / relative).exists(), relative)

    def test_role_defaults_are_safe(self) -> None:
        defaults = load_yaml(ROLE_DIR / "defaults" / "main.yml")
        self.assertFalse(defaults["model_registry_enabled"])
        self.assertEqual({}, defaults["model_registry_models"])
        self.assertGreater(defaults["model_registry_min_free_disk_gib"], 0)
        self.assertGreaterEqual(defaults["model_registry_keep_revisions_per_model"], 1)
        # Undeclared caches are never touched without an explicit operator flag.
        self.assertFalse(defaults["model_registry_prune_undeclared"])

    def test_role_tasks_avoid_shell_module_and_blanket_ignore_errors(self) -> None:
        for path in sorted((ROLE_DIR / "tasks").glob("*.yml")):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("ansible.builtin.shell:", text, path.name)
            self.assertNotIn("ignore_errors", text, path.name)
            self.assertNotIn("state: latest", text, path.name)

    def test_downloads_enforce_checksums_via_native_module(self) -> None:
        text = (ROLE_DIR / "tasks" / "download_model.yml").read_text(encoding="utf-8")
        self.assertIn("get_url:", text)
        self.assertIn("checksum: \"sha256:{{ artifact.sha256 }}\"", text)
        # No curl|sh patterns anywhere in the role.
        for path in sorted((ROLE_DIR / "tasks").glob("*.yml")):
            role_text = path.read_text(encoding="utf-8")
            self.assertNotIn("curl", role_text, path.name)


class ModelStampFilterTests(unittest.TestCase):
    def test_stamp_is_stable_and_hash_sensitive(self) -> None:
        filters = load_filters()
        model = {
            "repo_id": "org/model",
            "revision": "v1",
            "artifacts": [
                {"path": "b.safetensors", "sha256": "b" * 64},
                {"path": "a.json", "sha256": "a" * 64},
            ],
        }
        stamp_one = filters["aihost_model_stamp"](model)
        stamp_two = filters["aihost_model_stamp"]({**model, "artifacts": list(reversed(model["artifacts"]))})
        self.assertEqual(stamp_one, stamp_two, "artifact order must not change the stamp")
        changed = {**model, "revision": "v2"}
        self.assertNotEqual(stamp_one, filters["aihost_model_stamp"](changed))
        self.assertEqual(stamp_one.count("|"), 2)

    def test_stamp_changes_when_any_artifact_hash_changes(self) -> None:
        filters = load_filters()
        model = {"repo_id": "o/m", "revision": "r", "artifacts": [{"sha256": "a" * 64}]}
        tampered = {"repo_id": "o/m", "revision": "r", "artifacts": [{"sha256": "f" * 64}]}
        self.assertNotEqual(filters["aihost_model_stamp"](model), filters["aihost_model_stamp"](tampered))


class ModelCatalogContractTests(unittest.TestCase):
    CATALOG = ROLE_DIR / "files" / "model-catalog.yml"

    def _catalog_yaml(self) -> object:
        return yaml.safe_load(self.CATALOG.read_text(encoding="utf-8"))

    def test_catalog_is_curated_advisory_data(self) -> None:
        catalog = self._catalog_yaml()
        self.assertIsInstance(catalog["model_catalog_entries"], list)
        self.assertGreater(len(catalog["model_catalog_entries"]), 0)
        self.assertIn("model_catalog_revision_policy", catalog)
        self.assertGreater(catalog["model_catalog_per_device_vram_gib"], 0)
        self.assertGreaterEqual(catalog["model_catalog_kv_cache_reserve_gib"], 0)

    def test_catalog_carries_no_fabricated_hashes_or_revisions(self) -> None:
        text = self.CATALOG.read_text(encoding="utf-8")
        self.assertNotIn("sha256:", text)
        self.assertNotIn("revision:", text)
        self.assertIn("never main/master/HEAD", text)

    def test_catalog_variants_honor_per_device_vram_pool(self) -> None:
        filters = load_filters()
        excess = filters["aihost_catalog_excess_variants"](self._catalog_yaml())
        self.assertEqual([], excess)

    def test_catalog_structure_is_valid(self) -> None:
        filters = load_filters()
        problems = filters["aihost_catalog_invalid_entries"](self._catalog_yaml())
        self.assertEqual([], problems)

    def test_catalog_does_not_alter_desired_state_defaults(self) -> None:
        defaults = load_yaml(ROLE_DIR / "defaults" / "main.yml")
        self.assertFalse(defaults["model_registry_enabled"])
        self.assertEqual({}, defaults["model_registry_models"])
        tasks = load_yaml(ROLE_DIR / "tasks" / "main.yml")
        self.assertTrue(any(isinstance(task, dict) and task.get("ansible.builtin.include_tasks") == "catalog.yml"
                            for task in tasks))

    def test_catalog_validated_via_filters_in_role(self) -> None:
        catalog_tasks = load_yaml(ROLE_DIR / "tasks" / "catalog.yml")
        joined = " ".join(str(task.get("ansible.builtin.assert", {}).get("that"))
                          for task in catalog_tasks
                          if isinstance(task, dict) and "ansible.builtin.assert" in task
                          if task.get("ansible.builtin.assert") is not None)
        self.assertIn("aihost_catalog_invalid_entries", joined)
        self.assertIn("aihost_catalog_excess_variants", joined)


class ModelRegistryIntegrationTests(unittest.TestCase):
    def test_site_playbook_includes_models_before_runtime_roles(self) -> None:
        site = (REPO_ROOT / "playbooks/site.yml").read_text(encoding="utf-8")
        models_position = site.find("name: model_registry")
        vllm_position = site.find("name: vllm_xpu")
        self.assertGreater(models_position, -1)
        self.assertGreater(vllm_position, models_position)

    def test_host_feature_flag_defaults_off_until_models_are_declared(self) -> None:
        host_vars = load_yaml(REPO_ROOT / "inventory/production/host_vars/ai-p620-01.yml")
        self.assertFalse(host_vars["features"]["model_registry"])

    def test_disk_budget_refuses_without_headroom(self) -> None:
        budget = (ROLE_DIR / "tasks" / "disk_budget.yml").read_text(encoding="utf-8")
        self.assertIn("model_registry_min_free_disk_gib", budget)
        self.assertIn("model_registry_declared_demand_gib", budget)


if __name__ == "__main__":
    unittest.main()


def test_model_paths_and_hashes_form_pairs():
    stamp = load_filters()["aihost_model_stamp"]
    items = [{"path": "a/x", "sha256": "a"*64}, {"path": "b/x", "sha256": "b"*64}]
    original = stamp({"artifacts": items})
    items[0]["path"], items[1]["path"] = items[1]["path"], items[0]["path"]
    assert stamp({"artifacts": items}) != original


def test_registry_relative_paths():
    safe = load_filters()["aihost_safe_model_paths"]
    assert safe(["a/x", "b/x", ".config/data"])
    for paths in [["../x"], ["/x"], ["a//x"], ["a/./x"], ["x", "x"], ["a", "a/x"], [""]]:
        assert not safe(paths)


def test_registry_download_rendering():
    from jinja2 import Environment

    tasks = load_yaml(ROLE_DIR / "tasks/download_model.yml")
    block = next(t for t in tasks if "block" in t)
    download = next(t for t in block["block"] if "ansible.builtin.get_url" in t)
    assert download["loop_control"]["loop_var"] == "artifact"
    assert block["always"][0]["ansible.builtin.file"]["state"] == "absent"
    env = Environment()
    for path in ("a/x", "b/x"):
        context = dict(model_registry_hf_endpoint="https://example.org",
                       model_entry={"value": {"repo_id": "org/model", "revision": "abc"}},
                       artifact={"path": path}, model_registry_stage={"path": "/stage"})
        args = download["ansible.builtin.get_url"]
        assert env.from_string(args["url"]).render(context) == f"https://example.org/org/model/resolve/abc/{path}"
        assert env.from_string(args["dest"]).render(context) == f"/stage/{path}"


def test_atomic_model_directory_replacement(tmp_path):
    import subprocess

    tasks = load_yaml(ROLE_DIR / "tasks/download_model.yml")
    block = next(t["block"] for t in tasks if "block" in t)
    cmd = next(t["ansible.builtin.command"]["argv"] for t in block if t["name"].startswith("Promote"))
    target = tmp_path / "rev"
    for name in ("old", "new"):
        stage = tmp_path / name
        stage.mkdir()
        (stage / name).write_text(name)
        subprocess.run([*cmd[:3], str(stage), str(target)], check=True)
        assert list(target.iterdir()) == [target / name]
    assert (stage / "old").read_text() == "old"


def test_cache_capacity_uses_actual_path(monkeypatch):
    import os
    import sys
    from types import SimpleNamespace

    tasks = load_yaml(ROLE_DIR / "tasks/disk_budget.yml")
    argv = tasks[0]["ansible.builtin.command"]["argv"]
    assert argv[-1] == "{{ model_registry_cache_root }}"
    seen = []

    def capacity(path):
        seen.append(str(path))
        return SimpleNamespace(f_bavail=5 if str(path) == "/cache" else 500, f_frsize=1024**3)

    monkeypatch.setattr(sys, "argv", ["probe", "/cache"])
    monkeypatch.setattr(Path, "exists", lambda self: True)
    monkeypatch.setattr(os, "statvfs", capacity)
    output = []
    exec(argv[2], {"print": output.append})
    assert float(output[0]) == 5 and seen == ["/cache"]


def test_rollback_reserves_slot_for_selected_revision():
    from jinja2.nativetypes import NativeEnvironment

    task = load_yaml(ROLE_DIR / "tasks/prune_model_revisions.yml")[-1]
    env = NativeEnvironment()
    files = [{"path": "/cache/m/" + name, "mtime": n} for n, name in enumerate(["selected", "middle", "latest"])]
    paths = env.from_string(task["vars"]["sorted_revision_paths"]).render(
        model_registry_revisions={"files": files}, model_registry_cache_root="/cache/",
        model_entry={"key": "m", "value": {"revision": "selected"}})
    assert paths == ["/cache/m/selected", "/cache/m/latest", "/cache/m/middle"]


def test_managed_stamps_require_complete_revision(tmp_path):
    import subprocess
    import json

    for name in ["materialize", "evidence"]:
        tasks = load_yaml(ROLE_DIR / f"tasks/{name}.yml")
        assert tasks[0].get("ansible.builtin.include_tasks") == "read_stamps.yml"
        assert "lookup(" not in str(tasks)
    probe = load_yaml(ROLE_DIR / "tasks/read_stamps.yml")[0]["ansible.builtin.command"]
    model = {"repo_id": "org/m", "revision": "old", "artifacts": [{"path": "a/x", "sha256": "a"*64}]}
    stamp = load_filters()["aihost_model_stamp"](model)
    root = tmp_path / "cache/m/old/a"
    root.mkdir(parents=True)

    def inspect():
        return json.loads(subprocess.check_output(
            [*probe["argv"][:3], str(tmp_path), str(tmp_path / "cache")],
            input=json.dumps({"m": model}), text=True))

    assert inspect() == {}
    (tmp_path / "m.stamp").write_text(stamp + "\n")
    assert inspect() == {}
    (root / "x").write_text("fixture")
    assert inspect() == {"m": stamp}
    (root / "x").rename(tmp_path / "outside")
    (root / "x").symlink_to(tmp_path / "outside")
    assert inspect() == {}
    root.rename(tmp_path / "external_dir")
    (tmp_path / "external_dir/x").unlink()
    (tmp_path / "external_dir/x").write_text("fixture")
    root.symlink_to(tmp_path / "external_dir", target_is_directory=True)
    assert inspect() == {}
    root.unlink()
    (tmp_path / "external_dir").rename(root)
    (tmp_path / "m.stamp").rename(tmp_path / "other.stamp")
    (tmp_path / "m.stamp").symlink_to(tmp_path / "other.stamp")
    assert inspect() == {}


def test_stage_preserves_case_distinct_directories():
    import posixpath
    from jinja2.nativetypes import NativeEnvironment

    tasks = load_yaml(ROLE_DIR / "tasks/download_model.yml")
    prepare = next(t["block"][0] for t in tasks if "block" in t)
    env = NativeEnvironment()
    env.filters["dirname"] = posixpath.dirname
    artifacts = [{"path": path} for path in ("Weights/x", "weights/x", "weights/y")]
    parents = env.from_string(prepare["loop"]).render(model_entry={"value": {"artifacts": artifacts}})
    assert parents == [".", "Weights", "weights"]


def test_fractional_cache_headroom():
    from jinja2.nativetypes import NativeEnvironment

    tasks = load_yaml(ROLE_DIR / "tasks/disk_budget.yml")
    env = NativeEnvironment()
    env.filters["dict2items"] = lambda models: [dict(value=m) for m in models.values()]
    demand = env.from_string(tasks[2]["ansible.builtin.set_fact"]["model_registry_declared_demand_gib"])
    fits = env.compile_expression(tasks[3]["ansible.builtin.assert"]["that"][0])
    for size, reserve, free, expected in [(120.004, 1, 121, False), (120, 1.5, 121, False),
                                          (120.25, 1.5, 121.75, True)]:
        total = demand.render(model_registry_models={"m": {"size_gib": size}})
        assert fits(model_registry_declared_demand_gib=total, model_registry_min_free_disk_gib=reserve,
                    model_registry_cache_free_gib=free) is expected


def test_rollback_preserves_revision_with_redundant_separators():
    from jinja2.nativetypes import NativeEnvironment

    task = load_yaml(ROLE_DIR / "tasks/prune_model_revisions.yml")[-1]
    files = [{"path": "/cache//m/" + name, "mtime": n} for n, name in enumerate(["rev", "REV", "latest"])]
    paths = NativeEnvironment().from_string(task["vars"]["sorted_revision_paths"]).render(
        model_registry_revisions={"files": files}, model_registry_cache_root="/cache/",
        model_entry={"key": "m", "value": {"revision": "rev"}})
    assert paths == [files[i]["path"] for i in (0, 2, 1)]


def test_download_requires_observed_capacity():
    from jinja2 import Environment

    tasks = load_yaml(ROLE_DIR / "tasks/download_model.yml")
    gate = next(t for t in tasks if t["name"].startswith("Verify disk budget"))
    conditions = [Environment().compile_expression(expr) for expr in gate["ansible.builtin.assert"]["that"]]
    for capacity, expected in [({}, False), ({"model_registry_cache_free_gib": 119}, False),
                               ({"model_registry_cache_free_gib": 120}, True)]:
        assert all(condition(model_entry={"value": {"size_gib": 1}}, **capacity)
                   for condition in conditions) is expected


def test_model_parent_must_not_redirect_writes_or_retention(tmp_path: Path) -> None:
    import os
    import subprocess

    cache = tmp_path / "cache"
    cache.mkdir()
    outside = tmp_path / "unmanaged"
    for revision in ("selected", "other"):
        (outside / revision).mkdir(parents=True)
    outside.chmod(0o700)
    (cache / "m").symlink_to(outside, target_is_directory=True)
    download = load_yaml(ROLE_DIR / "tasks/download_model.yml")
    start = next(i for i, task in enumerate(download) if task["name"].startswith("Verify credential"))
    stop = next(i for i, task in enumerate(download) if "ansible.builtin.tempfile" in task)
    (tmp_path / "check_model_root.yml").write_text((ROLE_DIR / "tasks/check_model_root.yml").read_text())

    def run(phase: list[dict]) -> subprocess.CompletedProcess[str]:
        play = dict(hosts="localhost", connection="local", gather_facts=False, tasks=phase,
                    vars=dict(model_registry_cache_root=str(cache), model_registry_keep_revisions_per_model=1,
                              model_entry=dict(key="m", value=dict(revision="selected"))))
        local = tmp_path / "guard.yml"
        local.write_text(yaml.safe_dump([play]))
        return subprocess.run([REPO_ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", local],
                              cwd=tmp_path, capture_output=True, text=True, timeout=30,
                              env={**os.environ, "ANSIBLE_BECOME": "false", "ANSIBLE_CACHE_PLUGIN": "memory"})

    phases = (load_yaml(ROLE_DIR / "tasks/prune_model_revisions.yml"), download[start:stop])
    for phase in phases:
        result = run(phase)
        assert outside.stat().st_mode & 0o777 == 0o700
        assert (outside / "other").is_dir()
        assert result.returncode != 0 and "real directory" in result.stdout, result.stdout + result.stderr

    (cache / "m").unlink()
    for phase in reversed(phases):
        result = run(phase)
        assert result.returncode == 0, result.stdout + result.stderr
        assert (cache / "m").is_dir()


def test_model_pin_requires_exact_strings():
    from ansible.plugins.test.core import match
    from jinja2 import Environment

    env = Environment()
    env.tests["match"] = match
    env.filters.update(load_filters())
    task = load_yaml(ROLE_DIR / "tasks/main.yml")[2]
    checks = [env.compile_expression(expr) for expr in task["ansible.builtin.assert"]["that"]]

    def valid(key="model", revision="v1", digest="a" * 64):
        model = {"repo_id": "org/model", "revision": revision, "size_gib": 1,
                 "artifacts": [{"path": "nested/x", "sha256": digest}]}
        return all(check(item={"key": key, "value": model}) for check in checks)

    assert valid()
    assert not valid(revision="main\n")
    assert not valid(key="model\n")
    assert not valid(digest="a" * 64 + "\n")
