"""Regression probes for independently reproduced ADA and EPQ review findings."""
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import zipfile

import pytest
import yaml

from tools.ada import assurance as ada
from tools.ada.invariants import require

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("review_assurance", ROOT / "scripts/assurance_case.py")
ac = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ac)


@pytest.mark.parametrize("manifest", [None, [], 3, {"signature": None}, {"signature": []}])
def test_manifest_scan_rejects_invalid_shapes(tmp_path, manifest):
    (tmp_path / "spec").mkdir()
    (tmp_path / "spec/aihost-system.spec.yml").write_text(yaml.safe_dump(
        {"release_binding": {"release_manifest_digest": "a" * 64}}))
    path = tmp_path / "evidence/releases/bad/release-manifest.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(manifest))
    with pytest.raises(ac.AssuranceError, match="manifest"):
        ac.latest_manifest(tmp_path)


def test_bundled_native_library_is_not_an_import():
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as wheel:
        wheel.writestr("demo/__init__.py", "")
        wheel.writestr("demo.libs/libfoo-123.so", b"\x7fELFsynthetic")
    item = {"id": "wheel:demo", "name": "demo", "kind": "wheel"}
    ada.verify_module_names([item], {"wheel:demo": output.getvalue()})


@pytest.mark.parametrize("path", ["generation with spaces", "x" * 130])
def test_relocated_launcher_executes_with_arguments(tmp_path, monkeypatch, path):
    stage = tmp_path / "stage"
    venv = stage / "custom"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin/python").symlink_to(sys.executable)
    launcher = venv / "bin/ansible-galaxy"
    launcher.write_text(f"#!{venv}/bin/python\nimport json,sys\nprint(json.dumps(sys.argv[1:]))\n")
    launcher.chmod(0o755)
    final = tmp_path / path / "custom"

    def validate(command, writable, *, aliases):
        source, target = aliases[0]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(source, target_is_directory=True)
        try:
            return subprocess.check_output(list(map(str, command)))
        finally:
            target.unlink()

    monkeypatch.setattr(ada, "sandbox", validate)
    ada.relocate_launchers(venv, final, stage)
    final.parent.mkdir(parents=True, exist_ok=True)
    venv.rename(final)
    args = ["two words", "'quoted'", "--flag"]
    result = subprocess.check_output([str(final / "bin/ansible-galaxy"), *args], text=True)
    assert json.loads(result) == args


def test_predecessor_chain_rejects_skipped_or_tampered_archive(tmp_path):
    import shutil
    shutil.copytree(ROOT / "assurance/history", tmp_path / "assurance/history")
    shutil.copytree(ROOT / "assurance/records", tmp_path / "assurance/records")
    shutil.copy2(ROOT / "assurance/history-index.json", tmp_path / "assurance/history-index.json")
    records = ac.load_records(tmp_path)
    ac.verify_history(tmp_path, records)
    records["EPQ-02"]["previous_record_digest"] = "a" * 64
    with pytest.raises(ac.AssuranceError, match="predecessor"):
        ac.verify_history(tmp_path, records)
    records = ac.load_records(tmp_path)
    archive = tmp_path / "assurance/history/before-local-source-a6b828588f3f/EPQ-02.json"
    archive.write_bytes(archive.read_bytes() + b" ")
    with pytest.raises(ac.AssuranceError, match="predecessor"):
        ac.verify_history(tmp_path, records)


def test_manifest_shape_invariant(tmp_path):
    from tools.ada.invariants import require
    (tmp_path / "spec").mkdir()
    (tmp_path / "spec/aihost-system.spec.yml").write_text(yaml.safe_dump(
        {"release_binding": {"release_manifest_digest": "a" * 64}}))
    path = tmp_path / "evidence/releases/bad/release-manifest.json"
    path.parent.mkdir(parents=True)
    path.write_text("null")
    try:
        ac.latest_manifest(tmp_path)
    except ac.AssuranceError:
        return
    except (AttributeError, TypeError):
        pass
    require(False, "REVIEW_MANIFEST_SHAPE")


def test_predecessor_binding_invariant():
    from tools.ada.invariants import require
    records = ac.load_records(ROOT)
    records["EPQ-02"]["previous_record_digest"] = "a" * 64
    try:
        ac.verify_history(ROOT, records)
    except ac.AssuranceError:
        return
    require(False, "REVIEW_PREDECESSOR")


def test_archive_integrity_invariant(tmp_path):
    import shutil
    from tools.ada.invariants import require
    shutil.copytree(ROOT / "assurance/history", tmp_path / "assurance/history")
    shutil.copy2(ROOT / "assurance/history-index.json", tmp_path / "assurance/history-index.json")
    records = ac.load_records(ROOT)
    path = tmp_path / "assurance/history/before-local-source-a6b828588f3f/EPQ-02.json"
    path.write_bytes(path.read_bytes() + b" ")
    try:
        ac.verify_history(tmp_path, records)
    except ac.AssuranceError:
        return
    require(False, "REVIEW_ARCHIVE_HASH")


def test_bundled_library_integrity_invariant():
    from tools.ada.invariants import require
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as wheel:
        wheel.writestr("demo.libs/libfoo-123.so", b"not an ELF library")
    item = {"id": "wheel:demo", "name": "demo", "kind": "wheel"}
    try:
        ada.verify_module_names([item], {"wheel:demo": output.getvalue()})
    except ValueError as exc:
        if "invalid bundled" in str(exc):
            return
    require(False, "REVIEW_NATIVE_INTEGRITY")


def test_launcher_unsafe_path_invariant():
    from tools.ada.invariants import require
    try:
        ada.validate_launcher_path(Path("/tmp/with'quote/venv"))
    except ValueError:
        return
    require(False, "ADA_LAUNCHER_PATH")


def test_relocated_activation_preserves_space_path(tmp_path, monkeypatch):
    import venv as venv_module
    stage = tmp_path / "stage"
    source = stage / "custom"
    venv_module.EnvBuilder(with_pip=False).create(source)
    launcher = source / "bin/ansible-galaxy"
    launcher.write_text(f"#!{source}/bin/python\n")
    launcher.chmod(0o755)
    destination = tmp_path / "generation with spaces" / "custom"
    monkeypatch.setattr(ada, "sandbox", lambda *args, **kwargs: None)
    ada.relocate_launchers(source, destination, stage)
    destination.parent.mkdir()
    source.rename(destination)
    try:
        result = subprocess.check_output(
            ["bash", "--noprofile", "--norc", "-eu", "-c",
             'source "$1/bin/activate"; printf "%s\\n" "$VIRTUAL_ENV"; command -v python',
             "bash", str(destination)], text=True)
    except subprocess.CalledProcessError:
        result = ""
    require(result.splitlines() == [str(destination), str(destination / "bin/python")],
            "ADA_ACTIVATION_PATH")


def test_readme_uses_authorized_offline_launcher():
    text = (ada.ROOT / "README.md").read_text()
    section = text.split("### 3. Run bootstrap", 1)[1].split("### 5.", 1)[0]
    assert '.venv/bin/ansible-playbook' not in section
    assert '"$ADA_QUALIFIED_VENV/bin/ansible-playbook"' in section
    assert 'ANSIBLE_COLLECTIONS_PATH' in section
    assert 'qualified_playbook()' in section
    assert 'ANSIBLE_COLLECTIONS_SCAN_SYS_PATH=false' in section


def test_mutation_selectors_exist_in_declared_modules():
    from tools.ada.mutations import register
    registry = {}
    register(registry)
    for key in ("ADA-M47", "ADA-M51", "ADA-M52", "ADA-M53", "ADA-M54"):
        node = registry[key]["test_command"][3]
        path, name = node.split("::")
        require(f"def {name}(" in (ada.ROOT / path).read_text(), "ADA_MUTATION_SELECTOR")


def test_python312_activation_assignment(tmp_path):
    import venv
    source = tmp_path / "source"
    venv.EnvBuilder(with_pip=False).create(source)
    script = source / "bin/activate"
    original = script.read_text()
    script.write_text(original.replace("export VIRTUAL_ENV=$(cygpath", "VIRTUAL_ENV=$(cygpath"))
    destination = tmp_path / "generation with spaces"
    try:
        ada.relocate_activation(script, destination)
    except ValueError:
        require(False, "ADA_PY312_ACTIVATION")
    text = script.read_text()
    require("VIRTUAL_ENV=$(cygpath " in text, "ADA_PY312_ACTIVATION")
    assert str(destination) in text
    assert subprocess.check_output(
        ["bash", "-eu", "-c", 'source "$1"; printf "%s" "$VIRTUAL_ENV"', "bash", str(script)],
        text=True) == str(destination)


def test_readme_qualified_playbook_gate(tmp_path):
    import os
    import re
    text = (ada.ROOT / "README.md").read_text()
    assert ".venv/bin/ansible-playbook" not in text
    function = re.search(r"(?ms)^qualified_playbook\(\) \{.*?^\}", text)
    assert function
    launcher = tmp_path / "qualified/bin/ansible-playbook"
    launcher.parent.mkdir(parents=True)
    launcher.write_text('#!/bin/sh\nprintf "%s|%s|%s" "$ANSIBLE_COLLECTIONS_PATH" "$ANSIBLE_COLLECTIONS_SCAN_SYS_PATH" "$1"\n')
    launcher.chmod(0o755)
    env = {"PATH": os.environ["PATH"]}
    command = function.group() + '\nqualified_playbook "argument with spaces"'
    missing = subprocess.run(["bash", "-c", command], env=env, capture_output=True, text=True)
    assert missing.returncode != 0 and not missing.stdout
    env.update(ADA_QUALIFIED_VENV=str(launcher.parents[1]), ANSIBLE_COLLECTIONS_PATH="/approved collections")
    result = subprocess.run(["bash", "-c", command], env=env, capture_output=True, text=True)
    assert result.returncode == 0 and result.stdout == "/approved collections|false|argument with spaces"


def test_predecessor_path_shape_invariant(tmp_path):
    (tmp_path / "assurance").mkdir()
    (tmp_path / "assurance/history-index.json").write_text(
        json.dumps({"EPQ-01": [{"path": None, "sha256": "0" * 64}]}))
    try:
        ac.verify_history(tmp_path, {"EPQ-01": {"previous_record_digest": None}})
    except ac.AssuranceError as exc:
        require("invalid predecessor path" in str(exc), "REVIEW_PREDECESSOR_PATH")
    except TypeError:
        require(False, "REVIEW_PREDECESSOR_PATH")
    else:
        require(False, "REVIEW_PREDECESSOR_PATH")


def test_ada_exact_mutation_targets_apply_invariant():
    from pathlib import Path
    from tools.ada.mutations import register
    from tools.ada.invariants import require
    root = Path(__file__).resolve().parents[2]
    registry = {}
    register(registry)
    for mutation in registry.values():
        if mutation["mutation_type"] == "replace_exact":
            source = (root / mutation["target_file"]).read_text()
            require(source.count(mutation["mutation_value"]["old"]) == 1,
                    "ADA_EXACT_MUTATION_TARGET")


@pytest.mark.parametrize("missing", ["ADA-M01", "ADA-M51", "ADA-M77", "ADA-M86", "ADA-M91", "ADA-M96", "ADA-M97", "ADA-M98", "ADA-M99", "ADA-M100", "ADA-M107", "ADA-M108", "ADA-M111", "ADA-M112", "ADA-M113", "ADA-M114", "ADA-M115", "ADA-M116", None])
def test_adapter_requires_complete_registry(tmp_path, monkeypatch, missing):
    from tools.ada import qualify_mutations

    registry = {f"ADA-M{i:02d}": {} for i in range(1, 117)}
    if missing:
        del registry[missing]

    def run():
        assert missing is None, "incomplete registry reached the mutation runner"
        return {"mutations_killed": len(registry), "total_mutations": len(registry), "all_killed": True}

    harness = SimpleNamespace(CRITICAL_MUTATIONS=registry, run_all_mutations=run)
    monkeypatch.setitem(sys.modules, "scripts.mutation_test", harness)
    output = tmp_path / "result.json"
    monkeypatch.setattr(sys, "argv", ["qualify_mutations", "--output", str(output)])
    assert qualify_mutations.main() == (2 if missing else 0)
    assert output.exists() == (missing is None)


@pytest.mark.parametrize("case", ["VALID", "ABI", "ELF", "OWNER", "NAME", "NESTED", "PACKAGE"])
def test_mypyc_identity(case):
    stem = "1" * 20 + "__mypyc"
    suffix = ada.EXTENSION_SUFFIXES[0]
    path = stem + suffix
    if case == "ABI":
        path = stem + ".abi3.so"
    if case == "NAME":
        path = "1invalid" + suffix
    if case == "NESTED":
        path = "pkg/" + path
    files = [{path: b"bad" if case == "ELF" else b"\x7fELFfixture"}]
    if case == "OWNER":
        files.append({stem + ".py": b""})
    if case == "PACKAGE":
        files.append({stem + "/__init__.py": b""})
    blobs = {}
    for index, members in enumerate(files):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            for name, data in members.items():
                archive.writestr(name, data)
        blobs[str(index)] = stream.getvalue()
    items = [{"kind": "wheel", "id": key} for key in blobs]
    try:
        ada.verify_module_names(items, blobs)
    except ValueError as exc:
        expected = "cross-owner import identity" if case in ("OWNER", "PACKAGE") else "unsupported extension platform"
        assert case != "VALID" and str(exc) == expected
    else:
        require(case == "VALID", "ADA_MYPYC_" + case)


@pytest.mark.parametrize("case", ["stub", "data", "python", "foreign"])
def test_module_sidecar(case):
    suffix = ada.EXTENSION_SUFFIXES[0]
    members = {"a": {"pkg/mod" + suffix: b"fixture"}, "b": {}}
    sidecar = {"stub": "__init__.pyi", "data": "issue.json",
               "python": "helper.py", "foreign": "issue.json"}[case]
    members["b" if case == "foreign" else "a"]["pkg/mod/" + sidecar] = b""
    blobs = {}
    for key, files in members.items():
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            for name, data in files.items():
                archive.writestr(name, data)
        blobs[key] = stream.getvalue()
    try:
        ada.verify_module_names([{"kind": "wheel", "id": key} for key in blobs], blobs)
    except ValueError as exc:
        assert str(exc) == {"python": "module package collision",
                            "foreign": "foreign import namespace"}[case]
    else:
        require(case in ("stub", "data"), "ADA_SIDECAR_" + case.upper())
