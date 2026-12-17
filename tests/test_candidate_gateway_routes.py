import json
import os
import subprocess
import sys
from pathlib import Path

import yaml

from filter_plugins.candidate_gateway import candidate_gateway_aliases, candidate_gateway_routes


def test_routes_prune_stopped_pool_and_promote_available_fallback():
    workers = [
        {"worker_id": "minicpm5", "pool": "minicpm5", "state": "stopped"},
        {"worker_id": "candidate", "pool": "candidate", "state": "started"},
        {"worker_id": "deep", "pool": "deep", "state": "started"},
        {"worker_id": "loom", "pool": "loom", "state": "started"},
    ]
    routes = [
        {"id": "minicpm5", "match": {"model": ["engineering/minicpm5"]}, "pool": "minicpm5"},
        {"id": "long", "pool": "loom", "fallback": ["minicpm5", "deep"], "reasoning": {"mode": "on"}},
        {"id": "auto", "pool": "minicpm5", "fallback": ["deep"], "fallback_on_saturation": True},
    ]
    assert candidate_gateway_routes(routes, workers) == [
        {"id": "long", "pool": "loom", "fallback": ["deep"], "reasoning": {"mode": "on"}},
        {"id": "auto", "pool": "deep", "fallback": [], "fallback_on_saturation": True},
    ]


def test_aliases_prune_stopped_pool_and_keep_active_candidate():
    workers = [
        {"worker_id": "minicpm5", "pool": "minicpm5", "state": "stopped"},
        {"worker_id": "candidate", "pool": "candidate", "state": "started"},
        {"worker_id": "deep", "pool": "deep", "state": "started"},
    ]
    aliases = {
        "engineering/minicpm5": {"pool": "minicpm5"},
        "engineering/deep": {"pool": "deep"},
        "candidate/fixture": {"pool": "candidate", "scope": "qualification"},
    }
    assert candidate_gateway_aliases(aliases, workers) == {
        "engineering/deep": {"pool": "deep"},
        "candidate/fixture": {"pool": "candidate", "scope": "qualification"},
    }


def _validate_route_task():
    tasks = yaml.safe_load(Path("roles/orchestrator_gateway/tasks/main.yml").read_text())
    task = next(t for t in tasks if t.get("name", "").startswith("Validate the model route table"))
    return task["ansible.builtin.command"]["argv"][2]


def test_gateway_route_validation_ignores_deliberately_stopped_workers():
    script = _validate_route_task()
    routes = [
        {"id": "stop", "match": {"model": ["engineering/minicpm5"]}, "pool": "minicpm5", "fallback": []},
        {"id": "default", "match": {}, "pool": "deep", "fallback": []},
    ]
    stopped = [
        {"worker_id": "minicpm5", "pool": "minicpm5", "state": "stopped"},
        {"worker_id": "deep", "pool": "deep", "state": "started"},
    ]
    active = [
        {"worker_id": "minicpm5", "pool": "minicpm5", "state": "started"},
        {"worker_id": "deep", "pool": "deep", "state": "started"},
    ]
    env = dict(os.environ, PYTHONPATH=str(Path(".").resolve()), R=json.dumps(routes), A="{}")
    bad = subprocess.run([sys.executable, "-c", script], env=dict(env, W=json.dumps(stopped)),
                         capture_output=True, text=True)
    assert bad.returncode != 0 and "minicpm5" in bad.stderr
    good = subprocess.run([sys.executable, "-c", script], env=dict(env, W=json.dumps(active)),
                          capture_output=True, text=True)
    assert good.returncode == 0, good.stderr
