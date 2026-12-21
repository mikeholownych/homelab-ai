from __future__ import annotations

import json
from pathlib import Path
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]


def load_yaml(relpath: str) -> object:
    return yaml.safe_load((REPO_ROOT / relpath).read_text(encoding="utf-8"))


def test_llama_cpp_commit_is_exact_sha():
    defaults = load_yaml("roles/llama_cpp_sycl/defaults/main.yml")
    commit = defaults["llama_cpp_sycl_git_commit"]
    assert len(commit) == 40
    assert all(c in "0123456789abcdefABCDEF" for c in commit)
    assert defaults["llama_cpp_sycl_install_enabled"] is False


def test_llama_cpp_cmake_sycl_options():
    defaults = load_yaml("roles/llama_cpp_sycl/defaults/main.yml")
    cmake_args = defaults["llama_cpp_sycl_cmake_args"]
    assert "-DGGML_SYCL=ON" in cmake_args
    assert any("INTEL" in arg.upper() or "SYCL" in arg.upper() for arg in cmake_args)


def test_llama_cpp_service_template_hardening():
    template = (REPO_ROOT / "roles/llama_cpp_sycl/templates/llama-server.service.j2").read_text()
    assert "Restart=on-failure" in template
    assert "ExecStart=" in template
    assert "LimitNOFILE=" in template
    assert "LimitMEMLOCK=" in template
    assert "EnvironmentFile=" in template


def test_llama_cpp_dual_gpu_validation_mandatory():
    defaults = load_yaml("roles/llama_cpp_sycl/defaults/main.yml")
    assert defaults["llama_cpp_sycl_dual_gpu_support_certified"] is False
    tasks = (REPO_ROOT / "roles/llama_cpp_sycl/tasks/main.yml").read_text()
    assert "tensor_split" in tasks or "split_mode" in tasks


def test_llama_cpp_validator_script_contract():
    validator = REPO_ROOT / "roles/llama_cpp_sycl/files/validate_llama.py"
    assert validator.exists()
    source = validator.read_text()
    assert "llama" in source
    assert "physical_acceptance" in source
    assert "PASS" in source
    assert "FAIL" in source
    assert "NOT_TESTED" in source
    assert "git_commit" in source


def test_llama_cpp_tasks_check_mode_aware():
    tasks = (REPO_ROOT / "roles/llama_cpp_sycl/tasks/main.yml").read_text()
    assert "ansible_check_mode" in tasks
    assert "ignore_errors" not in tasks
    assert "NOT_TESTED" in tasks


def test_llama_source_is_actually_built_from_pinned_commit():
    tasks = (REPO_ROOT / "roles/llama_cpp_sycl/tasks/main.yml").read_text()
    # Pinned clone
    assert "ansible.builtin.git:" in tasks
    assert "version: \"{{ llama_cpp_sycl_git_commit }}\"" in tasks
    # Configure with role-declared flags, then compile
    assert "llama_cpp_sycl_cmake_args }}" in tasks
    assert "--build" in tasks
    # Binary lands where the systemd unit expects it
    assert f"{REPO_ROOT.name}" not in tasks  # no accidental absolute repo refs
    assert "bin/llama-server" in tasks


def test_sycl_toolchain_absence_fails_closed_before_building():
    tasks = (REPO_ROOT / "roles/llama_cpp_sycl/tasks/main.yml").read_text()
    probe_pos = tasks.find("which\", \"icx")
    fail_pos = tasks.find("SYCL toolchain is absent")
    build_pos = tasks.find("Compile llama.cpp SYCL binaries")
    assert -1 < probe_pos < fail_pos < build_pos
    assert "unresolved vendor support decision" in tasks


def test_t5820_ornith15_is_gpu0_only_and_routed_explicitly():
    host = load_yaml("inventory/production/host_vars/ai-5820-01.yml")
    assert host["llama_cpp_container_enabled"] is True
    workers = host["llama_cpp_container_workers"]
    assert set(workers) == {"worker1"}
    worker = workers["worker1"]
    assert worker["worker_id"] == "b0-live-ornith15-gpu0"
    assert worker["container_name"] == "llama-ornith15-gpu0"
    assert worker["service_name"] == "aihost-llama-gpu0.service"
    assert worker["gpu"] == 0 and worker["port"] == 8002
    assert worker["oneapi_device_selector"] == "level_zero:0"
    assert worker["model_file"] == "ornith-1.5-35b-a3b/Ornith-1.5-35B-Q4_K_M.gguf"
    assert worker["artifact_file_sha256"] == [
        "42739874cc2ccfdb8523b23fbe52e29b2a7555c8176737ca9ca0b5d59859d41f"
    ]
    assert worker["context"] == 65536
    assert worker["reasoning_budget"] == 4096
    assert "--device" in worker["args"] and "--parallel" in worker["args"]
    assert worker["args"][worker["args"].index("--parallel") + 1] == "1"
    assert worker["args"][worker["args"].index("-fa") + 1] == "on"
    assert worker["args"][worker["args"].index("--reasoning-format") + 1] == "deepseek"
    assert worker["args"][worker["args"].index("--spec-type") + 1] == "none"
    assert host["llama_cpp_container_image"] == "localhost/sycl-research/llama"
    digest = "sha256:6cd97c37c443c47f095424ef443c9a3eaa0bad3cbf9dbbc5f3136b3256c163e9"
    assert host["llama_cpp_container_digest"] == digest
    assert worker["image_ref"] == f"{host['llama_cpp_container_image']}@{digest}"

    aliases = host["orchestrator_gateway_model_aliases"]
    assert "engineering/minicpm5" not in aliases
    assert aliases["engineering/ornith15"]["pool"] == "ornith15"
    assert aliases["engineering/fast"]["pool"] == "ornith15"
    for alias in ("engineering/ornith15", "engineering/fast"):
        assert aliases[alias]["reasoning"] == {
            "mode": "on", "budget": 4096, "answer_allowance": 8192,
        }
    assert aliases["engineering/qwen4-loom"]["reasoning"] == {
        "mode": "on", "budget": 4096, "answer_allowance": 8192,
    }
    peer_worker = next(
        entry for entry in host["orchestrator_gateway_workers"]
        if entry["worker_id"] == "ms-s1-hrx-loom-qwen4-peer"
    )
    assert peer_worker["reasoning_budget"] == 4096
    route = next(route for route in host["orchestrator_gateway_routes"] if route["id"] == "ornith15")
    assert route["match"] == {"model": ["engineering/ornith15"]}
    assert route["pool"] == "ornith15" and route["fallback"] == []
    routes = {entry["id"]: entry for entry in host["orchestrator_gateway_routes"]}
    assert routes["engineering-auto"]["pool"] == "ornith15"
    assert routes["engineering-auto"]["fallback"] == ["loom", "deep"]
    assert routes["engineering-auto-prefill"]["fallback"] == ["ornith15", "deep"]
    assert routes["engineering-auto-long"]["fallback"] == ["deep"]
    assert routes["engineering-auto-mid"]["fallback"] == ["deep"]
    assert routes["engineering-auto-mid"]["match"] == {
        "model": ["engineering/auto"], "min_prompt_tokens": 32769, "max_prompt_tokens": 48000,
    }
    assert routes["engineering-auto-prefill"]["match"]["max_prompt_tokens"] == 32768
    gateway_worker = next(
        entry for entry in host["orchestrator_gateway_workers"] if entry["worker_id"] == worker["worker_id"]
    )
    assert gateway_worker["pool"] == "ornith15"
    assert gateway_worker["public_model_id"] == "engineering/ornith15"
    assert gateway_worker["endpoint"] == "http://127.0.0.1:8002"
    assert gateway_worker["gpu_assignment"] == ["0"]
    assert gateway_worker["context_limit"] == 65536
    assert gateway_worker["max_concurrency"] == 1
    assert gateway_worker["runtime_image_digest"] == host["llama_cpp_container_digest"]
    assert gateway_worker["resource_envelope"] == {"expected_vram_gib": 22, "vram_limit_gib": 24}
    assert all(entry.get("port") != 8001 for entry in workers.values())
    evidence = host["orchestrator_gateway_capability_evidence"][gateway_worker["artifact_digest"]]
    assert evidence["tools"]["result"] == "pass"
    assert evidence["parallel_tool_calls"]["result"] == "pass"
    assert evidence["structured_output"]["result"] == "pass"
    assert evidence["streaming"]["result"] == "pass"
    assert evidence["reasoning_controllable"]["result"] == "pass"
    assert evidence["output_contract_compliance"]["result"] == "fail"

@pytest.mark.parametrize("bad", ["health", "models", "completion", "malformed", "oversized", "wrong_model",
                                 "extra_choice", "choice_error", "overflow",
                                 "short", "interrupted", "duplicate_model", "NaN", "Infinity", "-Infinity", None])
def test_sycl_readiness_never_certifies_hardware(monkeypatch, bad):
    import io
    import runpy
    import urllib.request

    validate = runpy.run_path(str(REPO_ROOT / "roles/llama_cpp_sycl/files/validate_llama.py"))["validate_llama"]
    replies = {
        "/health": {"status": "loading" if bad == "health" else "ok"},
        "/v1/models": {"data": [{"id": "other" if bad == "models" else "fallback.gguf"}]},
        "/v1/completions": {"model": "fallback.gguf", "choices": [{"text": "" if bad == "completion" else "ok"}]},
    }
    choices = replies["/v1/completions"]["choices"]
    if bad == "extra_choice":
        choices.append({"text": ""})
    if bad == "choice_error":
        choices[0]["error"] = "failed"
    if bad == "wrong_model":
        replies["/v1/completions"]["model"] = "other"
    seen = []

    def respond(request, timeout):
        seen.append(request.selector)
        assert timeout > 0
        if request.data:
            assert json.loads(request.data)["model"] == "fallback.gguf"
        body = b"invalid" if bad == "malformed" else json.dumps(replies[request.selector]).encode()
        if bad == "oversized":
            body = body.ljust(1048577) + b"invalid"
        if bad in ("NaN", "Infinity", "-Infinity") and request.data:
            body = b'{"score":' + bad.encode() + b"," + body[1:]
        if request.data and bad in ("overflow", None):
            score = b"1e999" if bad else b"1e-3"
            body = b'{"metadata":{"score":' + score + b"}," + body[1:]
        if bad == "duplicate_model" and request.data:
            body = b'{"model":"other",' + body[1:]
        if bad == "interrupted":
            from http.client import IncompleteRead
            raise IncompleteRead(body, 1)
        stream = io.BytesIO(body)
        stream.headers = {"Content-Length": str(len(body) + (bad == "short"))}
        stream.getcode = lambda: 200
        return stream

    monkeypatch.setattr(urllib.request, "urlopen", respond)
    result = validate(dual_gpu=True, git_commit="a" * 40)
    assert result["physical_acceptance"] is False
    assert result["dual_gpu_supported"] is result["dual_gpu_tested"] is False
    assert result["git_commit"] == "unknown"
    assert result["status"] == ("FAIL" if bad else "PASS")
    if not bad:
        assert seen == list(replies)
    assert not validate(simulated=True, dual_gpu=True)["dual_gpu_supported"]


def test_sycl_fresh_install_creates_bin():
    tasks = load_yaml("roles/llama_cpp_sycl/tasks/main.yml")
    copy = next(i for i, t in enumerate(tasks) if t["name"].startswith("Install compiled"))
    assert any(t.get("ansible.builtin.file", {}).get("path") == "{{ llama_cpp_sycl_install_dir }}/bin"
               and t["ansible.builtin.file"]["state"] == "directory" for t in tasks[:copy])


def test_sycl_default_model_and_alias():
    import json
    from jinja2 import Environment

    env = Environment()
    env.filters["to_json"] = json.dumps
    env.filters["basename"] = lambda p: Path(p).name
    unit = env.from_string((REPO_ROOT / "roles/llama_cpp_sycl/templates/llama-server.service.j2").read_text())
    assert '-m "/var/lib/local-ai/models/fallback.gguf" --alias "fallback.gguf" ' in unit.render(llama_cpp_sycl_model_path=None)


def test_build_probe_requires_complete_matching_install(tmp_path):
    import hashlib
    import subprocess
    import sys

    tasks = load_yaml("roles/llama_cpp_sycl/tasks/main.yml")
    probe = next(t for t in tasks if t["name"].startswith("Verify installed SYCL build"))
    code = probe["ansible.builtin.command"]["argv"][2]
    commit = "a" * 40
    flags = ["-DGGML_SYCL=ON", "-DF16=ON"]
    binary = tmp_path / "bin/llama-server"
    binary.parent.mkdir()
    binary.write_bytes(b"server")
    binary.chmod(0o755)
    stamp = tmp_path / "BUILD_STAMP.json"
    plain = tmp_path / "BUILD_COMMIT"

    def check(args=flags):
        return subprocess.run([sys.executable, "-c", code, str(tmp_path), commit, json.dumps(args)]).returncode

    assert check() == 3
    stamp.write_text("broken")
    plain.write_text(commit)
    assert check() == 3
    stamp.write_text(json.dumps({"git_commit": commit, "cmake_args": flags,
                                 "sha256": hashlib.sha256(binary.read_bytes()).hexdigest()}))
    assert check() == 0
    assert check(flags[:1]) == 3
    plain.write_text("old")
    assert check() == 3
    plain.write_text(commit)
    binary.write_bytes(b"replacement")
    assert check() == 3
    binary.unlink()
    assert check() == 3


def test_build_activation_precedes_provenance_and_validation():
    tasks = load_yaml("roles/llama_cpp_sycl/tasks/main.yml")

    def index(prefix):
        return next(i for i, t in enumerate(tasks) if t["name"].startswith(prefix))

    configure = index("Configure llama.cpp")
    install = index("Install compiled")
    assert tasks[install]["notify"] == "Restart llama-server service"
    flush = index("Apply pending llama")
    stamp = index("Record the exact build")
    assert index("Invalidate incomplete") < configure < install < flush
    assert flush < index("Establish llama-server") < index("Write plain commit") < stamp < index("Run llama.cpp")
    assert tasks[flush]["ansible.builtin.meta"] == "flush_handlers"
    assert "llama_cpp_sycl_build is changed" in tasks[index("Write plain commit")]["when"]
    assert "llama_cpp_sycl_rebuild" in " ".join(tasks[configure]["when"])


def test_sycl_install_and_identical_rebuild(tmp_path: Path) -> None:
    import os
    import subprocess

    source = tmp_path / "build-sycl/bin/llama-server"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"fixture")
    prefix = tmp_path / "install"
    log = tmp_path / "notifications"
    tasks = [t for t in load_yaml("roles/llama_cpp_sycl/tasks/main.yml")
             if t["name"].startswith(("Create the llama.cpp executable", "Install compiled"))]
    for task in tasks:
        module = task.get("ansible.builtin.file") or task["ansible.builtin.copy"]
        module.pop("owner")
        module.pop("group")
    play = dict(hosts="localhost", connection="local", gather_facts=False, tasks=tasks,
                vars=dict(llama_cpp_sycl_install_enabled=True, llama_cpp_sycl_build_dir=str(tmp_path),
                          llama_cpp_sycl_install_dir=str(prefix), llama_cpp_sycl_build={"changed": True}),
                handlers=[{"name": "Restart llama-server service",
                           "ansible.builtin.shell": f'echo restart >> "{log}"'}])
    local = tmp_path / "install.yml"
    local.write_text(yaml.safe_dump([play, play]))
    result = subprocess.run([REPO_ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", local],
                            cwd=tmp_path, capture_output=True, text=True, timeout=30,
                            env={**os.environ, "ANSIBLE_BECOME": "false", "ANSIBLE_CACHE_PLUGIN": "memory"})
    assert result.returncode == 0, result.stdout + result.stderr
    installed = prefix / "bin/llama-server"
    assert installed.read_bytes() == source.read_bytes()
    assert installed.stat().st_mode & 0o777 == 0o755
    assert log.read_text().splitlines() == ["restart", "restart"]


def test_sycl_rebuild_requires_fresh_output_and_activation(tmp_path: Path) -> None:
    import hashlib
    import os
    import subprocess

    source = tmp_path / "source"
    output = source / "build-sycl/bin/llama-server"
    output.parent.mkdir(parents=True)
    output.write_bytes(b"obsolete")
    prefix = tmp_path / "install"
    prefix.mkdir()
    commit = "a" * 40
    stamp = prefix / "BUILD_STAMP.json"
    plain = prefix / "BUILD_COMMIT"
    plain.write_text(commit)
    stamp.write_text("{}")
    cmake = tmp_path / "cmake"
    cmake.write_text("""#!/bin/sh
set -eu
if [ "$1" = --build ] && [ -f produce ]; then
    printf rebuilt > "$2/bin/llama-server"
fi
""")
    cmake.chmod(0o755)
    tasks = []
    for task in load_yaml("roles/llama_cpp_sycl/tasks/main.yml"):
        if task["name"].startswith("Verify installed SYCL"):
            tasks.append(task)
            continue
        if not tasks or any(key in task for key in ("ansible.builtin.template", "ansible.builtin.systemd_service")):
            continue
        if "async" in task:
            task.pop("async")
            task.pop("poll")
        for key in ("ansible.builtin.copy", "ansible.builtin.file"):
            if key in task:
                task[key].pop("owner", None)
                task[key].pop("group", None)
        tasks.append(task)
        if task["name"].startswith("Record the exact build"):
            break
    ready = tmp_path / "ready"
    drift = tmp_path / "drift"
    activate = tmp_path / "activate"
    activate.write_text("""#!/bin/sh
set -eu
test -f "$1"
if test -f "$2"; then
    printf replacement > "$3"
fi
""")
    activate.chmod(0o755)
    play = dict(hosts="localhost", connection="local", gather_facts=False, tasks=tasks,
                environment={"PATH": f"{tmp_path}:{os.environ['PATH']}"},
                vars=dict(llama_cpp_sycl_install_enabled=True, llama_cpp_sycl_build_dir=str(source),
                          llama_cpp_sycl_install_dir=str(prefix), llama_cpp_sycl_git_commit=commit,
                          llama_cpp_sycl_clone={"changed": False}, llama_cpp_sycl_force_rebuild=False,
                          llama_cpp_sycl_cmake_args=["-DGGML_SYCL=ON"]),
                handlers=[{"name": "Restart llama-server service",
                           "ansible.builtin.command": {"argv": [str(activate), str(ready), str(drift),
                                                               str(prefix / "bin/llama-server")]}}])
    local = tmp_path / "rebuild.yml"
    local.write_text(yaml.safe_dump([play]))

    def run():
        return subprocess.run([REPO_ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", local],
                              cwd=tmp_path, capture_output=True, text=True, timeout=35,
                              env={**os.environ, "ANSIBLE_BECOME": "false", "ANSIBLE_CACHE_PLUGIN": "memory"})

    ready.touch()
    missing = run()
    assert missing.returncode != 0 and not output.exists(), missing.stdout + missing.stderr
    assert not (prefix / "bin/llama-server").exists()
    ready.unlink()
    assert not stamp.exists() and not plain.exists()
    (source / "produce").touch()
    failed = run()
    assert failed.returncode != 0 and "RUNNING HANDLER" in failed.stdout, failed.stdout + failed.stderr
    assert (prefix / "bin/llama-server").read_bytes() == b"rebuilt"
    assert not stamp.exists() and not plain.exists()
    ready.touch()
    drift.touch()
    replaced = run()
    assert (prefix / "bin/llama-server").read_bytes() == b"replacement"
    assert replaced.returncode != 0, replaced.stdout + replaced.stderr
    assert not stamp.exists() and not plain.exists()
    drift.unlink()
    retry = run()
    assert retry.returncode == 0 and "RUNNING HANDLER" in retry.stdout, retry.stdout + retry.stderr
    assert plain.read_text().strip() == commit
    assert json.loads(stamp.read_text())["sha256"] == hashlib.sha256(b"rebuilt").hexdigest()


def test_llama_model_digest_verification_fails_closed(tmp_path: Path) -> None:
    import hashlib
    import os
    import subprocess

    tasks = load_yaml("roles/llama_cpp_sycl/tasks/main.yml")
    verify_index = next(
        i for i, task in enumerate(tasks)
        if task["name"].startswith("Verify the pinned llama.cpp model artifact digest")
    )
    flush_index = next(
        i for i, task in enumerate(tasks)
        if task["name"].startswith("Apply pending llama-server changes")
    )
    assert verify_index < flush_index
    verify_task = tasks[verify_index]

    model = tmp_path / "model.gguf"
    model.write_bytes(b"verified-model-bytes")
    digest = hashlib.sha256(model.read_bytes()).hexdigest()

    def run(path: str, expected: str) -> subprocess.CompletedProcess[str]:
        play = dict(
            hosts="localhost",
            connection="local",
            gather_facts=False,
            tasks=[verify_task],
            vars=dict(
                llama_cpp_sycl_model_path=path,
                llama_cpp_sycl_model_sha256=expected,
                llama_cpp_sycl_service_enabled=True,
            ),
        )
        playbook = tmp_path / "digest.yml"
        playbook.write_text(yaml.safe_dump([play]))
        return subprocess.run(
            [REPO_ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", str(playbook)],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=30,
            env={**os.environ, "ANSIBLE_BECOME": "false", "ANSIBLE_CACHE_PLUGIN": "memory"},
        )

    assert run(str(model), digest).returncode == 0
    mismatch = run(str(model), "0" * 64)
    assert mismatch.returncode != 0 and "Fail-closed model artifact digest check" in mismatch.stdout
    model.unlink()
    missing = run(str(model), digest)
    assert missing.returncode != 0 and "Fail-closed model artifact digest check" in missing.stdout


def test_sycl_service_and_validator_agree_on_model_arguments(tmp_path: Path):
    import os
    import shlex
    import subprocess

    role = REPO_ROOT / "roles/llama_cpp_sycl"
    validator = next(task for task in load_yaml("roles/llama_cpp_sycl/tasks/main.yml")
                     if task["name"].startswith("Run llama.cpp SYCL live validator"))
    paths = [None, "/srv/models/Model A/Case Sensitive.gguf", "/srv/models/星🌙.gguf"]
    plays = []
    for index, path in enumerate(paths):
        settings = load_yaml("roles/llama_cpp_sycl/defaults/main.yml")
        if path is not None:
            settings["llama_cpp_sycl_model_path"] = path
        plays.append(dict(hosts="localhost", connection="local", gather_facts=False, vars=settings,
                          tasks=[{"ansible.builtin.template": {
                              "src": str(role / "templates/llama-server.service.j2"),
                              "dest": str(tmp_path / f"{index}.service"), "mode": "0600"}},
                              {"ansible.builtin.debug": {"msg": validator["ansible.builtin.command"]["argv"]},
                               "register": "probe"},
                              {"ansible.builtin.assert": {"that": [
                                  "probe.msg[probe.msg.index('--model') + 1] == " +
                                  repr(Path(path or "fallback.gguf").name)]}}]))
    playbook = tmp_path / "render.yml"
    playbook.write_text(yaml.safe_dump(plays))
    result = subprocess.run([REPO_ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", playbook],
                            cwd=tmp_path, capture_output=True, text=True, timeout=30,
                            env={**os.environ, "ANSIBLE_BECOME": "false", "ANSIBLE_CACHE_PLUGIN": "memory"})
    assert result.returncode == 0, result.stdout + result.stderr
    for index, path in enumerate(paths):
        unit = (tmp_path / f"{index}.service").read_text()
        argv = shlex.split(next(line for line in unit.splitlines() if line.startswith("ExecStart=")))
        expected = path or "/var/lib/local-ai/models/fallback.gguf"
        assert argv[argv.index("-m") + 1] == expected
        assert argv[argv.index("--alias") + 1] == Path(expected).name
