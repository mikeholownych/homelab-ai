"""Regression boundaries for ADA-CR01 through ADA-CR04."""
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import sysconfig
import zipfile

import pytest

from tools.ada import assurance as ada
from tools.ada.invariants import require


def test_contained_harness(monkeypatch):
    monkeypatch.delenv("ADA_CI_SEAL", raising=False)
    path = ada.ROOT / "tests/integration/baseline_container_harness.py"
    spec = importlib.util.spec_from_file_location("contained_harness", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(sys, "argv", [str(path)])
    contacted = []
    monkeypatch.setattr(module, "DockerBaselineHarness", lambda **kw: contacted.append(kw))
    require(module.main() != 0 and not contacted, "ADA_HARNESS_CONTAINMENT")


@pytest.mark.parametrize("name", ["baseline", "resolute"])
def test_contained_dockerfile(name):
    text = (ada.ROOT / ("tests/integration/Dockerfile." + name)).read_text()
    require("RUN --network=none python3 /tmp/incident_guard.py" in text
            and "ansible-galaxy collection install" not in text, "ADA_DOCKER_CONTAINMENT")


@pytest.mark.parametrize("depth", [64, 65, 2000])
def test_json_depth(depth):
    data = ("[" * depth + "0" + "]" * depth).encode()
    if depth == 64:
        assert ada.decode(data)
    else:
        try:
            ada.decode(data)
        except ValueError as exc:
            require("nesting" in str(exc), "ADA_JSON_DEPTH")
        else:
            require(False, "ADA_JSON_DEPTH")


@pytest.mark.parametrize("data", [b'{"a":1,"a":2}', b'{', b'\xff', b' ' * (8 * 1024 * 1024 + 1)])
def test_bad_json(data):
    with pytest.raises(ValueError):
        ada.decode(data)


@pytest.mark.parametrize("module", ["tools.ada", "tools.ada.candidate"])
def test_nested_cli(tmp_path, module):
    path = tmp_path / "input"
    path.write_text("[" * 2000 + "0" + "]" * 2000)
    args = (["verify", "--artifacts", str(tmp_path), "--manifest", str(path),
             "--policy", str(path), "--approval", str(path), "--signature", str(path),
             "--policy-pin", "x"] if module == "tools.ada" else
            ["--artifacts", str(tmp_path), "--descriptors", str(path), "--resolver", "test",
             "--output", str(tmp_path / "output")])
    result = subprocess.run([sys.executable, "-m", module, *args], capture_output=True, text=True)
    assert result.returncode and "rejected" in result.stderr and "Traceback" not in result.stderr
    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize("path", ["/tmp/with'quote/venv", "/tmp/with\nnewline/venv"])
def test_launcher_path(path):
    try:
        ada.validate_launcher_path(Path(path))
    except ValueError as exc:
        require("launcher path" in str(exc), "ADA_LAUNCHER_PATH")
    else:
        require(False, "ADA_LAUNCHER_PATH")
    ada.validate_launcher_path(Path("/tmp/normal/venv"))


def payload(files):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return output.getvalue()


def test_python_extension_fallback(tmp_path):
    import _sqlite3
    extension = Path(_sqlite3.__file__)
    files = {extension.name: extension.read_bytes(), "_sqlite3.py": b"raise RuntimeError('fallback')"}
    item = {"id": "wheel:math", "kind": "wheel"}
    ada.verify_module_names([item], {item["id"]: payload(files)})
    for name, content in files.items():
        (tmp_path / name).write_bytes(content)
    subprocess.run([sys.executable, "-I", "-c",
                    "import sys;sys.path.insert(0,sys.argv[1]);import _sqlite3;assert _sqlite3.connect(':memory:')",
                    str(tmp_path)], check=True)


@pytest.mark.parametrize("case", ["owner", "package", "shadow", "platform"])
def test_import_collisions(case):
    suffix = sysconfig.get_config_var("EXT_SUFFIX")
    files = {"owner": ({"pkg/mod.py": b""}, {"pkg/mod" + suffix: b""}),
             "package": ({"pkg/mod.py": b"", "pkg/mod/__init__.py": b""}, {}),
             "shadow": ({"pkg.py": b""}, {"pkg/sub.py": b""}),
             "platform": ({"pkg/mod.invalid.so": b""}, {})}
    a, b = files[case]
    items = [{"id": "a", "kind": "wheel"}, {"id": "b", "kind": "wheel"}]
    try:
        ada.verify_module_names(items, {"a": payload(a), "b": payload(b)})
    except ValueError as exc:
        expected = {"owner": "cross-owner", "package": "module package",
                    "shadow": "foreign import", "platform": "unsupported extension"}
        require(expected[case] in str(exc), "ADA_IMPORT_" + case.upper())
    else:
        require(False, "ADA_IMPORT_" + case.upper())


def test_launcher_validation_failure(tmp_path, monkeypatch):
    venv = tmp_path / "stage" / "custom"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin/ansible-galaxy").write_text("invalid launcher")
    def fail(*args, **kwargs):
        raise ValueError("launcher failed")
    monkeypatch.setattr(ada, "sandbox", fail)
    try:
        ada.relocate_launchers(venv, tmp_path / "final/custom", venv.parent)
    except ValueError as exc:
        require("launcher failed" in str(exc), "ADA_LAUNCHER_VALIDATION")
    else:
        require(False, "ADA_LAUNCHER_VALIDATION")
    assert not (tmp_path / "final").exists()
