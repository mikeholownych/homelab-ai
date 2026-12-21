"""Tests for deterministic response caching in orchestrator runtime."""
from __future__ import annotations

import time
import pytest
from pathlib import Path

from orchestrator_runtime import (
    CapabilityRegistry,
    EvidenceStore,
    InMemoryAdapter,
    OrchestratorRuntime,
    ResponseCache,
)
from tests.test_orchestrator_runtime import worker

ROOT = Path(__file__).resolve().parents[1]
import yaml  # noqa: E402

_HRX_LOOM_ROLE = ROOT / "roles/hrx_loom"
_HRX_LOOM_DEFAULTS = yaml.safe_load((_HRX_LOOM_ROLE / "defaults/main.yml").read_text())
HRX_LOOM_MODEL_RELATIVE_PATHS = _HRX_LOOM_DEFAULTS["hrx_loom_model_relative_paths"]
HRX_LOOM_ARTIFACT_FILE_SHA256 = _HRX_LOOM_DEFAULTS["hrx_loom_artifact_file_sha256"]


def test_response_cache_is_cacheable():
    cache = ResponseCache()

    # Temperature 0 is cacheable
    assert cache.is_cacheable({"model": "test", "messages": [{"role": "user", "content": "hi"}], "temperature": 0})
    assert cache.is_cacheable({"model": "test", "messages": [{"role": "user", "content": "hi"}], "temperature": 0.0})

    # Explicit cache flag is cacheable
    assert cache.is_cacheable({"model": "test", "messages": [{"role": "user", "content": "hi"}], "cache": True})

    # High temperature is not cacheable by default
    assert not cache.is_cacheable({"model": "test", "messages": [{"role": "user", "content": "hi"}], "temperature": 0.8})

    # Streaming is not cacheable
    assert not cache.is_cacheable({"model": "test", "messages": [{"role": "user", "content": "hi"}], "temperature": 0, "stream": True})

    # Cache-Control no-cache bypasses
    assert not cache.is_cacheable(
        {"model": "test", "messages": [{"role": "user", "content": "hi"}], "temperature": 0},
        headers={"Cache-Control": "no-cache"},
    )


@pytest.mark.parametrize("body", [
    {"messages": [], "functions": [{"name": "demo"}]},
    {"messages": [], "function_call": "auto"},
    {"messages": [{"role": "assistant", "function_call": {"name": "demo", "arguments": "{}"}}]},
    {"messages": [{"role": "function", "name": "demo", "content": "state"}]},
    {"messages": [{"role": "function_call_output", "content": "state"}]},
    {"messages": [{"role": "user", "content": "act"}], "tools": [{"type": "function"}], "cache": True},
    {"messages": [{"role": "user", "content": "act"}], "tool_choice": "auto", "temperature": 0},
    {"messages": [{"role": "user", "content": "act"}], "parallel_tool_calls": True, "cache": True},
    {"messages": [{"role": "tool", "tool_call_id": "call-1", "content": "state"}], "cache": True},
    {"messages": [{"role": "assistant", "tool_calls": [{"id": "call-1"}]}], "temperature": 0},
])
def test_action_bearing_requests_bypass_cache_even_when_forced(body):
    cache = ResponseCache()
    assert not cache.is_cacheable(body, headers={"X-AIHost-Cache": "force"})


def test_disabled_function_call_allows_ordinary_cache_lookup():
    request = {"messages": [{"role": "user", "content": "hello"}], "function_call": "none", "temperature": 0}
    assert ResponseCache().is_cacheable(request, headers={"X-AIHost-Cache": "force"})


def test_response_cache_lru_and_ttl():
    cache = ResponseCache(max_entries=2, default_ttl=0.1)
    k1 = "key1"
    k2 = "key2"
    k3 = "key3"

    cache.set(k1, {"content": "resp1"})
    cache.set(k2, {"content": "resp2"})
    assert cache.size() == 2

    # Access k1 to make it most recently used
    assert cache.get(k1) is not None

    # Inserting k3 should evict k2 (LRU)
    cache.set(k3, {"content": "resp3"})
    assert cache.size() == 2
    assert cache.get(k2) is None
    assert cache.get(k1) is not None
    assert cache.get(k3) is not None

    # Test TTL expiration
    time.sleep(0.12)
    assert cache.get(k1) is None
    assert cache.get(k3) is None
    assert cache.size() == 0


def test_orchestrator_runtime_cache_end_to_end(tmp_path):
    w1 = worker("w1")
    call_count = 0

    class CountingAdapter:
        supports_cancel = False
        supports_streaming = False

        def complete(self, request, timeout, **kwargs):
            nonlocal call_count
            call_count += 1
            return {
                "content": f"result-{call_count}",
                "tool_calls": [],
                "provider_status": 200,
                "provider_finish_reason": "stop",
            }

    adapter = CountingAdapter()
    runtime = OrchestratorRuntime(
        CapabilityRegistry([w1]),
        {"w1": adapter},
        EvidenceStore(tmp_path / "evidence.jsonl"),
        cache=ResponseCache(max_entries=50, default_ttl=3600.0),
    )

    req_deterministic = {
        "model": "engineering/w1",
        "messages": [{"role": "user", "content": "deterministic question"}],
        "temperature": 0,
    }

    # 1. First invocation: Cache MISS -> adapter called
    res1 = runtime.complete(req_deterministic)
    assert res1["status"] == "ok"
    assert call_count == 1
    assert res1["headers"]["X-AIHost-Cache"] == "MISS"
    content1 = res1["response"]["choices"][0]["message"]["content"]
    assert content1 == "result-1"

    # 2. Second identical invocation: Cache HIT -> adapter NOT called again!
    res2 = runtime.complete(req_deterministic)
    assert res2["status"] == "ok"
    assert call_count == 1  # Still 1! Zero GPU / adapter calls!
    assert res2["headers"]["X-AIHost-Cache"] == "HIT"
    content2 = res2["response"]["choices"][0]["message"]["content"]
    assert content2 == "result-1"
    assert res2["cached"] is True

    # 3. Third invocation with temperature > 0: Cache BYPASS -> adapter called
    req_stochastic = {
        "model": "engineering/w1",
        "messages": [{"role": "user", "content": "deterministic question"}],
        "temperature": 0.7,
    }
    res3 = runtime.complete(req_stochastic)
    assert res3["status"] == "ok"
    assert call_count == 2
    assert res3["headers"]["X-AIHost-Cache"] == "BYPASS"
    content3 = res3["response"]["choices"][0]["message"]["content"]
    assert content3 == "result-2"


def test_loom_dependency_restart_notifications(tmp_path):
    import json
    import re
    import os
    from pathlib import Path
    import subprocess
    import sys

    import yaml

    role = Path(__file__).resolve().parents[1] / "roles/hrx_loom"
    tasks = yaml.safe_load((role / "tasks/main.yml").read_text())
    block = next(task for task in tasks if task["name"].startswith("Install and run pinned Qwen4"))
    steps = block["block"]
    pip = next(task for task in steps if task.get("register") == "hrx_loom_pip")
    units = [task for task in steps if task.get("ansible.builtin.template", {}).get("src") == "hrx-loom.service.j2"]
    unit = units[-1]
    flush = next(task for task in steps if task.get("ansible.builtin.meta") == "flush_handlers")
    validation = next(task for task in steps if task["name"].startswith("Refuse to start"))
    start = next(task for task in steps if task["name"].startswith("Start Loom"))
    assert steps.index(pip) < steps.index(validation) < steps.index(unit) < steps.index(flush) < steps.index(start)

    # Keep real change detection, notification ordering and guards. Simulate pip and systemd locally.
    pip.pop("async")
    pip.pop("poll")
    pip["ansible.builtin.command"] = {"argv": [sys.executable, "-c", "print('{{ pip_output }}')"]}
    pip["failed_when"] = "pip_failed | default(false)"
    for render in units:
        render.pop("ansible.builtin.template")
        render["ansible.builtin.debug"] = {"msg": "render unit"}
        render["changed_when"] = "unit_changed"
    handlers = yaml.safe_load((role / "handlers/main.yml").read_text())
    for handler in handlers:
        service = handler.pop("ansible.builtin.systemd_service")
        action = "reload" if service.get("daemon_reload") else service["state"]
        handler["ansible.builtin.debug"] = {"msg": f"observed-{action}"}
        if action == "reload":
            handler["failed_when"] = "reload_failed | default(false)"
        if action == "restarted":
            handler["failed_when"] = "restart_failed | default(false)"
    fetch = next(task for task in steps if task.get("register") == "hrx_loom_fetch")
    before_fetch = steps[steps.index(pip) + 1:steps.index(fetch)]
    after_flush = steps[steps.index(flush) + 1:steps.index(start)]
    assert all("ansible.builtin.file" in task for task in before_fetch + after_flush)
    block["block"] = [pip, *before_fetch, *steps[steps.index(validation):steps.index(flush) + 1], *after_flush]
    fixture = tmp_path / "loom.yml"
    fixture.write_text(yaml.safe_dump([{
        "hosts": "localhost", "connection": "local", "become": False, "gather_facts": False,
        "vars": {"ansible_python_interpreter": sys.executable,
                 "hrx_loom_restart_marker": str(tmp_path / "restart.pending")}, "tasks": [block], "handlers": handlers,
    }]))
    env = dict(os.environ, ANSIBLE_NOCOLOR="1", ANSIBLE_CACHE_PLUGIN="memory", ANSIBLE_BECOME="false")
    for enabled, installed, changed, check, expected in [
        (True, True, False, False, ["restarted"]),
        (True, True, True, False, ["reload", "restarted"]),
        (True, False, True, False, ["reload", "restarted"]),
        (True, False, False, False, []),
        (False, True, True, False, []),
        (True, True, True, True, []),
    ]:
        variables = {**_HRX_LOOM_DEFAULTS, "hrx_loom_enabled": enabled, "unit_changed": changed,
                     "hrx_loom_restart_marker": str(tmp_path / "restart.pending"),
                     "hrx_loom_model_files": {"results": [{"item": "model.json", "stat": {"exists": True}}]},
                     "hrx_loom_model_relative_paths": [],
                     "hrx_loom_artifact_file_sha256": [],
                     "pip_output": "Successfully installed loom" if installed else "Requirement already satisfied"}
        cmd = [str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,", str(fixture),
               "-e", json.dumps(variables)]
        if check:
            cmd.append("--check")
        run = subprocess.run(cmd, cwd=tmp_path, env=env, text=True, capture_output=True, timeout=30)
        assert run.returncode == 0, run.stdout + run.stderr
        assert re.findall(r"observed-(\w+)", run.stdout) == expected

    variables = {**_HRX_LOOM_DEFAULTS, "hrx_loom_enabled": True, "unit_changed": False, "pip_output": "Successfully installed loom",
                 "hrx_loom_restart_marker": str(tmp_path / "restart.pending"),
                 "hrx_loom_model_files": {"results": [{"item": "model.json", "stat": {"exists": False}}]},
                 "hrx_loom_model_relative_paths": [],
                 "hrx_loom_artifact_file_sha256": []}
    cmd = [str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,", str(fixture),
           "--force-handlers", "-e", json.dumps(variables)]
    run = subprocess.run(cmd, cwd=tmp_path, env=env, text=True, capture_output=True, timeout=30)
    assert run.returncode != 0 and "Missing verified Loom model package file" in run.stdout
    assert "observed-restarted" not in run.stdout

    variables["hrx_loom_model_files"]["results"][0]["stat"]["exists"] = True
    variables["pip_output"] = "Requirement already satisfied"
    marker = tmp_path / "restart.pending"
    assert marker.is_file()
    cmd[-1] = json.dumps(dict(variables, restart_failed=True))
    run = subprocess.run(cmd, cwd=tmp_path, env=env, text=True, capture_output=True, timeout=30)
    assert run.returncode != 0 and "observed-restarted" in run.stdout
    assert marker.is_file()
    for expected in (["restarted"], []):
        cmd[-1] = json.dumps(variables)
        run = subprocess.run(cmd, cwd=tmp_path, env=env, text=True, capture_output=True, timeout=30)
        assert run.returncode == 0, run.stdout + run.stderr
        assert re.findall(r"observed-(\w+)", run.stdout) == expected
        assert not marker.exists()

    cmd[-1] = json.dumps(dict(variables, pip_failed=True, pip_output="Successfully installed loom"))
    run = subprocess.run(cmd, cwd=tmp_path, env=env, text=True, capture_output=True, timeout=30)
    assert run.returncode != 0 and "observed-restarted" not in run.stdout
    assert not marker.exists()

    unit_marker = tmp_path / "restart.pending.unit"
    for failure in ("reload_failed", "restart_failed"):
        cmd[-1] = json.dumps(dict(variables, unit_changed=True, **{failure: True}))
        run = subprocess.run(cmd, cwd=tmp_path, env=env, text=True, capture_output=True, timeout=30)
        assert run.returncode != 0 and "observed-reload" in run.stdout
        actions = ["reload"] if failure == "reload_failed" else ["reload", "restarted"]
        assert re.findall(r"observed-(\w+)", run.stdout) == actions
        retained = unit_marker.is_file()
        for expected in (["reload", "restarted"], []):
            cmd[-1] = json.dumps(variables)
            run = subprocess.run(cmd, cwd=tmp_path, env=env, text=True, capture_output=True, timeout=30)
            assert run.returncode == 0, run.stdout + run.stderr
            assert re.findall(r"observed-(\w+)", run.stdout) == expected
            assert retained and not unit_marker.exists()


def routed_cache(tmp_path, rules=None):
    from dataclasses import replace
    from orchestrator_runtime import Router

    pools = ["lead", "deep"]
    workers = [replace(worker(pool), pool=pool) for pool in pools]
    rules = rules or [{"id": "retry", "match": {"attempt_gte": 2}, "pool": "deep"},
                      {"id": "failed", "match": {"previous_outcome": ["fail"]}, "pool": "deep"},
                      {"id": "normal", "match": {}, "pool": "lead"}]
    return OrchestratorRuntime(CapabilityRegistry(workers), {p: InMemoryAdapter(p) for p in pools},
                               EvidenceStore(tmp_path / "chain"), cache=ResponseCache(),
                               router=Router.from_config(rules))


def question():
    return {"model": "engineering/b0", "temperature": 0, "messages": [{"role": "user", "content": "hello"}]}


@pytest.mark.parametrize("change", ["attempt", "feedback", "reload"])
def test_warm_cache_respects_escalation(tmp_path, change):
    runtime = routed_cache(tmp_path)
    first = runtime.complete(question())
    assert first["response"]["model"] == "engineering/lead"
    kwargs = {}
    if change == "attempt":
        kwargs["attempt"] = 2
    elif change == "feedback":
        runtime.report_outcome(None, first["request_id"], "fail")
        kwargs["previous_request"] = first["request_id"]
    else:
        runtime.reload_configuration(routes=[{"match": {}, "pool": "deep"}])
    warm = runtime.complete(question(), **kwargs)
    repeated = runtime.complete(question(), **kwargs)
    assert repeated["cached"]
    assert repeated["response"]["model"] == "engineering/deep"
    runtime.cache.clear()
    cold = runtime.complete(question(), **kwargs)
    assert warm["response"]["model"] == cold["response"]["model"] == "engineering/deep"


@pytest.mark.parametrize("accepted", [True, False])
def test_cache_write_after_route_reload(tmp_path, monkeypatch, accepted):
    runtime = routed_cache(tmp_path)
    lead = runtime.adapters["lead"]
    publish = runtime.cache.set

    def reload_before_write(*args, **kwargs):
        monkeypatch.setattr(runtime.cache, "set", publish)
        if accepted:
            runtime.reload_configuration(routes=[{"match": {}, "pool": "deep"}])
        else:
            with pytest.raises(ValueError, match="unregistered pools"):
                runtime.reload_configuration(routes=[{"match": {}, "pool": "absent"}])
        return publish(*args, **kwargs)

    monkeypatch.setattr(runtime.cache, "set", reload_before_write)
    first = runtime.complete(question())
    assert first["response"]["model"] == "engineering/lead"
    following = runtime.complete(question())
    assert following["response"]["model"] == ("engineering/deep" if accepted else "engineering/lead")
    assert following["headers"]["X-AIHost-Cache"] == ("MISS" if accepted else "HIT")
    repeated = runtime.complete(question())
    assert repeated["cached"]
    assert repeated["response"]["model"] == following["response"]["model"]
    assert lead.calls == 1
    assert runtime.adapters["deep"].calls == int(accepted)


def test_canary_cache_is_scoped_to_session(tmp_path):
    from orchestrator_runtime.runtime import _split_hit

    runtime = routed_cache(tmp_path, [{"match": {}, "pool": "lead", "canary": {"pool": "deep", "percent": 10}}])
    for hit, model in [(True, "deep"), (False, "lead")]:
        session = next(str(i) for i in range(1000) if _split_hit("session:" + str(i), 10) == hit)
        result = runtime.complete(question(), affinity=session)
        assert result["response"]["model"] == "engineering/" + model


def test_cache_hit_accepts_feedback(tmp_path):
    runtime = routed_cache(tmp_path)
    first = runtime.complete(question())
    hit = runtime.complete(question())
    assert hit["cached"] and first["request_id"] != hit["request_id"]
    assert runtime.report_outcome(None, hit["request_id"], "fail")["status"] == "recorded"
    assert runtime.outcome_summary()[0]["pool"] == "lead"
    assert runtime.previous_outcome(first["request_id"], "default") is None


def test_cache_hit_preserves_serving_headers(tmp_path):
    runtime = routed_cache(tmp_path)
    first = runtime.complete(question())
    hit = runtime.complete(question())
    assert hit["cached"]
    assert first["headers"]["X-AIHost-Termination"]
    for key, value in first["headers"].items():
        if key.startswith("X-AIHost-") and key != "X-AIHost-Cache":
            assert hit["headers"][key] == value


def test_retired_public_alias_misses_cache(tmp_path):
    from dataclasses import replace

    runtime = routed_cache(tmp_path)
    runtime.router = None
    request = dict(question(), model="engineering/lead")
    assert runtime.complete(request)["status"] == "ok"
    runtime.registry.register(replace(runtime.registry.record("lead"), public_model_id="new"))
    assert runtime.complete(request)["status"] != "ok"


def test_provider_actions_never_replayed(tmp_path, monkeypatch):
    runtime = routed_cache(tmp_path)
    calls = []

    def action(request, timeout):
        calls.append(request)
        return {"content": "", "provider_finish_reason": "tool_calls",
                "tool_calls": [{"id": "one", "type": "function", "function": {"name": "demo", "arguments": "{}"}}]}

    monkeypatch.setattr(runtime.adapters["lead"], "complete", action)
    for _ in range(2):
        assert runtime.complete(question())["status"] == "ok"
    assert len(calls) == 2


def test_expired_mru_evicted_before_live_lru(monkeypatch):
    now = 10
    monkeypatch.setattr(time, "monotonic", lambda: now)
    cache = ResponseCache(max_entries=2)
    cache.set("live", {}, ttl=10)
    cache.set("expired", {}, ttl=1)
    now += 2
    cache.set("new", {})
    assert cache.get("live") is not None


def test_custom_auto_rule(tmp_path):
    runtime = routed_cache(tmp_path, [{"id": "engineering-auto-site", "match": {}, "pool": "lead"}])
    assert runtime.complete(dict(question(), model="engineering/auto"))["status"] == "ok"


def test_outcomes_are_client_scoped_and_once_only(tmp_path):
    from types import SimpleNamespace

    runtime = routed_cache(tmp_path)
    for client in ("one", "two"):
        runtime._remember("shared", dict(client_id=client, rule="r", pool="lead", model="m",
                                         worker_id="w", artifact="a", outcome=None))
    for client in ("one", "two"):
        caller = SimpleNamespace(client_id=client)
        for _ in range(2):
            assert runtime.report_outcome(caller, "shared", "pass")["status"] == "recorded"
        assert runtime.report_outcome(caller, "shared", "fail")["status"] == "rejected"
    assert runtime.outcome_summary()[0]["total"] == 2


def test_cached_shared_id_retains_each_clients_serving_identity(tmp_path):
    from orchestrator_runtime.clients import Client

    runtime = routed_cache(tmp_path)
    clients = [Client(name, "0" * 64, frozenset({"inference"})) for name in ("one", "two")]
    for attempt, client in enumerate(clients, start=1):
        runtime.complete(question(), client=client, attempt=attempt)
        hit = runtime.complete(dict(question(), request_id="shared"), client=client, attempt=attempt)
        assert hit["cached"] and hit["headers"]["X-Request-ID"] == "shared"
    assert runtime.report_outcome(None, "shared", "pass")["status"] == "not_found"
    for client, outcome in zip(clients, ("fail", "pass")):
        assert runtime.report_outcome(client, "shared", outcome)["status"] == "recorded"
        assert runtime.report_outcome(client, "shared", outcome)["status"] == "recorded"
        assert runtime.report_outcome(client, "shared", "partial")["status"] == "rejected"
    events = [e for e in runtime.evidence.records() if e["event"] == "outcome_reported"]
    assert [(e["client_id"], e["route_pool"], e["worker_id"], e["outcome"]) for e in events] == [
        ("one", "lead", "lead", "fail"), ("two", "deep", "deep", "pass"),
    ]
    assert runtime.metrics.outcomes_total.get_partial() == 2
    for client, pool in zip(clients, ("deep", "lead")):
        followup = runtime.complete(question(), client=client, previous_request="shared")
        assert followup["response"]["model"] == "engineering/" + pool


def test_failed_outcome_write_leaves_no_routing_effect(tmp_path, monkeypatch):
    runtime = routed_cache(tmp_path)
    rid = runtime.complete(question())["request_id"]

    def fail(*args, **kwargs):
        raise OSError("offline")

    with monkeypatch.context() as patch:
        patch.setattr(runtime.evidence, "append", fail)
        with pytest.raises(OSError):
            runtime.report_outcome(None, rid, "fail")
    assert runtime.previous_outcome(rid, "default") is None
    assert not runtime.outcome_summary()
    assert runtime.metrics.outcomes_total.get_partial() == 0
    runtime.cache.clear()
    retry = runtime.complete(question(), previous_request=rid)
    assert retry["response"]["model"] == "engineering/lead"
    for _ in range(2):
        assert runtime.report_outcome(None, rid, "fail")["status"] == "recorded"
    assert runtime.metrics.outcomes_total.get_partial(outcome="fail") == 1
    assert runtime.outcome_summary()[0]["total"] == 1
    assert runtime.complete(question(), previous_request=rid)["response"]["model"] == "engineering/deep"
    events = [e for e in runtime.evidence.records() if e["event"] == "outcome_reported"]
    assert [e["request_id"] for e in events] == [rid]


def test_concurrent_feedback_counts_once(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    runtime = routed_cache(tmp_path)
    rid = runtime.complete(question())["request_id"]
    barrier = Barrier(4)

    def submit(outcome):
        barrier.wait(timeout=3)
        return runtime.report_outcome(None, rid, outcome)["status"]

    with ThreadPoolExecutor(max_workers=4) as executor:
        statuses = list(executor.map(submit, ["pass", "fail"] * 2))
    assert statuses.count("recorded") == statuses.count("rejected") == 2
    assert runtime.outcome_summary()[0]["total"] == 1
    events = [e for e in runtime.evidence.records() if e["event"] == "outcome_reported"]
    assert len(events) == 1
    assert events[0]["outcome"] == runtime.previous_outcome(rid, "default")


def test_replayed_completion_cannot_reset_retained_feedback(tmp_path):
    runtime = routed_cache(tmp_path)
    request = dict(question(), request_id="retained")
    first = runtime.complete(request)
    assert first["request_id"] == "retained"
    assert runtime.report_outcome(None, "retained", "fail")["status"] == "recorded"
    assert runtime.complete(request)["cached"]
    assert runtime.previous_outcome("retained", "default") == "fail"
    assert runtime.report_outcome(None, "retained", "pass")["status"] == "rejected"
    assert runtime.report_outcome(None, "retained", "fail")["status"] == "recorded"
    assert runtime.outcome_summary()[0]["total"] == 1
    runtime.cache.clear()
    assert runtime.complete(request, attempt=2)["response"]["model"] == "engineering/deep"
    assert runtime.previous_outcome("retained", "default") == "fail"
    assert runtime._outcome_index[("default", "retained")]["pool"] == "lead"


def test_semantic_lookup_cannot_return_session_scoped_canary():
    cache = ResponseCache(semantic_enabled=True)
    request = {"temperature": 0, "model": "engineering/auto",
               "messages": [{"role": "user", "content": "Explain the model routing policy"}]}
    scoped = cache.compute_key(request, scope={"client": "a", "affinity": "canary"})
    cache.set(scoped, {"model": "candidate"}, request=request)
    assert cache.get_semantic(request) == (None, 0.0)
    cache.set(cache.compute_key(request), {"model": "production"}, request=request)
    assert cache.get(scoped)["model"] == "candidate"
    hit, similarity = cache.get_semantic(request)
    assert hit["model"] == "production"
    assert similarity == 1.0


def test_loom_attention_program_pin_and_restart_identity():
    from pathlib import Path

    import jinja2
    import yaml

    role = Path(__file__).resolve().parents[1] / "roles/hrx_loom"
    config = yaml.safe_load((role / "defaults/main.yml").read_text())
    assert config["hrx_loom_card_revision"] == "b3db17de10560f6b5001dbe9f8297e15a4773de3"
    tasks = yaml.safe_load((role / "tasks/main.yml").read_text())
    steps = next(t["block"] for t in tasks if t["name"].startswith("Install and run pinned Qwen4"))
    fetch = next(t for t in steps if t.get("register") == "hrx_loom_fetch")
    verify = next(t for t in steps if t.get("register") == "hrx_loom_program")
    preview = next(t for t in steps if t.get("register") == "hrx_loom_unit_preview")
    assert steps.index(fetch) < steps.index(verify) < steps.index(preview)
    assert verify["ansible.builtin.stat"]["path"] == "{{ hrx_loom_model_dir }}/program/llm.loom"
    assert verify["ansible.builtin.stat"]["checksum_algorithm"] == "sha256"
    env = jinja2.Environment()
    fails = env.compile_expression(verify["failed_when"])
    for digest, rejected in [
        ("7b397ac4dfd657c41ea6ea65f6d552c47aaffca09a2135360ae098ffd485c3ac", True),
        ("d37534144655b199794cb32881686bbff13f6c22e0d27769437f703bfbb644fc", False),
        ("", True),
    ]:
        stat = {"checksum": digest} if digest else {}
        assert fails(hrx_loom_program={"stat": stat}, **config) is rejected
    unit = env.from_string((role / "templates/hrx-loom.service.j2").read_text())
    old = dict(config, hrx_loom_card_revision="807a999fec6b69c119c64e624366cd482c56dcb0")
    directory = env.from_string(config["hrx_loom_model_dir"])
    target = directory.render(config)
    assert target != directory.render(old)
    assert target == "/var/lib/local-ai/models/loom/Qwen4-35B-A3B-" + config["hrx_loom_card_revision"]
    rendered = dict(config, hrx_loom_model_dir=target)
    args = [env.from_string(arg).render(rendered) for arg in fetch["ansible.builtin.command"]["argv"]]
    assert f"--output={target}" in args
    assert f"--model={target} " in unit.render(rendered)
    assert f"WorkingDirectory={target}\n" in unit.render(rendered)
    assert unit.render(old) != unit.render(config)
    assert config["hrx_loom_card_revision"] in unit.render(config)
    for host in ("ai-ms-s1-max-01", "ai-5820-01"):
        inventory = role.parents[1] / "inventory/production/host_vars" / f"{host}.yml"
        workers = yaml.safe_load(inventory.read_text())["orchestrator_gateway_workers"]
        loom = next(w for w in workers if w.get("remote_gateway_worker_id", w["worker_id"]) == "ms-s1-hrx-loom-qwen4")
        assert loom["revision"].startswith(f"card-{config['hrx_loom_card_revision']}-")
        assert loom["max_concurrency"] == 8
