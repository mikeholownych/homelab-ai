"""Regression contract: the worker sandbox must allow rootless podman storage writes.

Podman's graphroot can live outside the service home. With ProtectSystem=strict
and ReadWritePaths missing that directory, the worker exits 125 at boot with
"read-only file system" before the engine ever starts. The ReadWritePaths line
must also stay terminated so systemd never concatenates it with PrivateTmp.
"""
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/inference_service"
STORAGE_ROOT = "/var/lib/local-ai/podman-aihost-runtime"


def load(path: str):
    return yaml.safe_load((ROOT / path).read_text())


def render_unit(**overrides) -> str:
    worker = {
        "name": "aihost-gufo-worker.service",
        "worker_id": "ms-s1-gufo-qwen38-27b",
        "description": "test worker",
        "container_name": "gufo-test",
        "backend": "amd",
        "userns": True,
        "image": "example.invalid/worker@sha256:" + "0" * 64,
        "command": ["serve", "--port", "8101"],
        "env": {"HOME": "/home/gufo"},
        "mounts": [{"src": "gufo-state", "dst": "/var/lib/gufo", "mode": ":rw"}],
    }
    variables = {
        "inference_service_user": "aihost-runtime",
        "inference_service_home": "/var/lib/aihost-runtime",
        "inference_service_uid": 999,
        "inference_service_log_dir": "/var/log/local-ai/engines",
        "inference_service_storage_root": STORAGE_ROOT,
        "inference_service_start_timeout": 1200,
        "w": worker,
    }
    variables.update(overrides)
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    return env.from_string((ROLE / "templates/inference-worker.service.j2").read_text()).render(**variables)


def test_storage_root_is_opt_in() -> None:
    defaults = load("roles/inference_service/defaults/main.yml")
    assert defaults["inference_service_storage_root"] == ""


def test_sandbox_allows_podman_storage_writes() -> None:
    unit = render_unit()
    lines = unit.splitlines()
    index = next(i for i, line in enumerate(lines) if line.startswith("ReadWritePaths="))
    paths = lines[index].split("=", 1)[1].split()
    assert STORAGE_ROOT in paths
    assert "/var/lib/aihost-runtime" in paths
    assert "/run/user/999" in paths
    assert "ProtectSystem=strict" in unit
    # systemd parses drop-ins as a stream: an unterminated line swallows the next directive.
    assert lines[index + 1] == ""


def test_production_host_sets_the_storage_root() -> None:
    host_vars = load("inventory/production/host_vars/ai-ms-s1-max-01.yml")
    assert host_vars["inference_service_storage_root"] == STORAGE_ROOT
