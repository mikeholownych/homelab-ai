#!/usr/bin/env python3
"""Validate, render, and reconcile the EPQ-01 authoritative system specification."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = REPO_ROOT / "spec/aihost-system.spec.yml"
SCHEMA_PATH = REPO_ROOT / "schemas/system-spec.schema.json"
DEFAULT_DOC_PATH = REPO_ROOT / "docs/system-spec.md"
HEX64 = re.compile(r"^[0-9a-f]{64}$")
PREFIXED_HEX64 = re.compile(r"^sha256:[0-9a-f]{64}$")
COMMITISH = {"main", "master", "HEAD", "latest"}

REQUIRED_UNSUPPORTED = {
    "no-direct-worker-access",
    "no-floating-model-pins",
    "no-gpu1-llama-on-t5820",
    "no-local-origin-inference",
    "no-retired-engine-activation",
    "no-unbounded-output",
    "no-workload-worker-pinning",
}

ENGINE_RETIRED = {"vllm-xpu", "gufo", "llama.cpp-hip", "llama.cpp-vulkan"}
ENGINE_MAP = {
    "vllm": "vllm-xpu",
    "strata": "strata",
    "hrx_loom": "hrx-loom",
}


class SpecError(ValueError):
    """Raised when specification validation or inventory parity fails."""


def load_yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalize_engine(worker: dict[str, Any]) -> str:
    raw = str(worker.get("engine", ""))
    topology = str(worker.get("topology", ""))
    if raw in ENGINE_MAP:
        return ENGINE_MAP[raw]
    if raw == "llama.cpp":
        if topology in {"vulkan", "llama_cpp_vulkan"}:
            return "llama.cpp-vulkan"
        if topology == "gufo":
            return "gufo"
        if topology in {"hip", "llama_cpp_hip"}:
            return "llama.cpp-hip"
        return "llama.cpp-sycl"
    if raw in {"llama_cpp_sycl", "llama.cpp-sycl"}:
        return "llama.cpp-sycl"
    if raw in {"llama_cpp_hip", "llama.cpp-hip"}:
        return "llama.cpp-hip"
    if raw in {"llama_cpp_vulkan", "llama.cpp-vulkan"}:
        return "llama.cpp-vulkan"
    if raw in {"vllm_xpu", "vllm-xpu"}:
        return "vllm-xpu"
    if raw in {"hrx-loom", "loom"}:
        return "hrx-loom"
    raise SpecError(f"unmapped inventory worker engine {raw!r}")


def normalize_worker(host: str, worker: dict[str, Any]) -> dict[str, Any]:
    stopped = worker.get("state") == "stopped"
    model_id = str(worker.get("remote_model_id") or worker.get("model_id"))
    if stopped:
        state = "stopped"
    elif worker.get("role") == "candidate":
        state = "candidate"
    else:
        state = "running"
    record: dict[str, Any] = {
        "host": host,
        "lifecycle": "retired" if stopped else "active",
        "pool": str(worker.get("pool", "lead")),
        "engine": normalize_engine(worker),
        "model_id": model_id,
        "public_model_id": str(worker.get("public_model_id", "")),
        "state": state,
        "gpu_assignment": [str(item) for item in worker.get("gpu_assignment", [])],
        "context_limit": int(worker["context_limit"]),
        "max_concurrency": int(worker["max_concurrency"]),
        "artifact_digest": str(worker["artifact_digest"]),
        "runtime_image_digest": str(worker["runtime_image_digest"]),
        "revision": str(worker["revision"]),
        "reasoning_budget": worker.get("reasoning_budget"),
        "endpoint": str(worker.get("endpoint", "")),
        "capabilities": list(worker.get("capabilities", [])),
        "valid_until": str(worker.get("valid_until", "")),
    }
    if "evidence_ids" in worker:
        record["evidence_ids"] = list(worker["evidence_ids"])
    return record


def inventory_hosts(root: Path) -> tuple[dict[str, set[str]], dict[str, dict[str, Any]]]:
    hosts_path = root / "inventory/production/hosts.yml"
    data = load_yaml(hosts_path) or {}
    groups: dict[str, set[str]] = {}
    host_vars_from_inventory: dict[str, dict[str, Any]] = {}

    def walk(name: str, node: dict[str, Any], parents: tuple[str, ...]) -> None:
        chain = (*parents, name)
        groups.setdefault(name, set()).update(chain)
        for host, host_data in (node.get("hosts") or {}).items():
            groups.setdefault(host, set()).update(chain)
            if isinstance(host_data, dict):
                host_vars_from_inventory[host] = host_data
        for child, child_node in (node.get("children") or {}).items():
            if isinstance(child_node, dict):
                walk(child, child_node, chain)

    root = data.get("all")
    if not isinstance(root, dict):
        raise SpecError("inventory/production/hosts.yml must define an all group")
    groups.setdefault("all", {"all"})
    for host, host_data in (root.get("hosts") or {}).items():
        groups.setdefault(host, set()).update({"all", "all"})
        if isinstance(host_data, dict):
            host_vars_from_inventory[host] = host_data
    for group_name, group_node in (root.get("children") or {}).items():
        if isinstance(group_node, dict):
            walk(group_name, group_node, ("all",))
    # Keep only actual hosts (drop group-only keys from the host map later).
    host_keys = set(host_vars_from_inventory)
    for group_name in list(groups):
        group_node = None
        if group_name not in host_keys:
            # A key is a group if it never appeared as a host under hosts: sections.
            # Determine by whether walk added it as a group entry.
            pass
    host_groups = {host: groups[host] for host in host_vars_from_inventory}
    if not host_groups:
        raise SpecError("inventory/production/hosts.yml contains no hosts")
    return host_groups, host_vars_from_inventory


def load_inventory(root: Path) -> dict[str, Any]:
    base = root / "inventory/production"
    groups, host_vars_from_inventory = inventory_hosts(root)
    hosts: dict[str, dict[str, Any]] = {}
    for host in sorted(groups):
        path = base / "host_vars" / f"{host}.yml"
        doc = load_yaml(path) if path.exists() else {}
        doc = doc or {}
        meta = doc.get("node_metadata") if isinstance(doc.get("node_metadata"), dict) else {}
        inventory_entry = host_vars_from_inventory.get(host, {})
        hosts[host] = {
            "doc": doc,
            "groups": sorted(groups[host]),
            "ansible_host": doc.get("ansible_host", inventory_entry.get("ansible_host")),
            "hardware_profile": doc.get("hardware_profile", meta.get("hardware_profile")),
            "platform_release": doc.get("platform_release"),
            "platform_codename": doc.get("platform_codename"),
            "node_roles": doc.get("node_roles", {}),
            "capabilities": doc.get("capabilities", {}),
            "features": doc.get("features", {}),
            "has_host_vars": path.exists(),
        }
    return {"hosts": hosts}


def active_workers(inventory: dict[str, Any]) -> dict[str, dict[str, Any]]:
    workers: dict[str, dict[str, Any]] = {}
    for host, info in inventory["hosts"].items():
        for worker in info["doc"].get("orchestrator_gateway_workers", []) or []:
            normalized = normalize_worker(host, worker)
            workers[f"{host}/{worker['worker_id']}"] = normalized
    return workers


def expected_pools(workers: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for worker in workers.values():
        if worker["lifecycle"] != "active":
            continue
        grouped.setdefault((worker["host"], worker["pool"]), []).append(worker)
    pools: dict[str, dict[str, Any]] = {}
    for (host, pool_name), members in sorted(grouped.items()):
        pools[f"{host}/{pool_name}"] = {
            "host": host,
            "workers": sorted(member_id for member in members
                              for member_id, candidate in workers.items()
                              if candidate is member),
            "context_limit": min(member["context_limit"] for member in members),
            "max_concurrency": sum(member["max_concurrency"] for member in members),
            "fallback": [],
        }
    return pools


def load_spec(path: Path) -> dict[str, Any]:
    spec = load_yaml(path)
    if not isinstance(spec, dict):
        raise SpecError(f"{path} must contain a YAML mapping")
    return spec


VALID_UNTIL_WARNING_DAYS = 14


def _parse_valid_until(raw: Any) -> datetime:
    deadline = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=timezone.utc)
    return deadline


def _utc(as_of: datetime | None) -> datetime:
    value = as_of or datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def active_worker_valid_until_warnings(
    spec: dict[str, Any],
    *,
    as_of: datetime | None = None,
    warning_days: int = VALID_UNTIL_WARNING_DAYS,
) -> list[str]:
    """Return warnings for active workers whose qualification expires soon."""
    now = _utc(as_of)
    horizon = now + timedelta(days=warning_days)
    warnings: list[str] = []
    for worker_id, worker in sorted(spec.get("workers", {}).items()):
        if worker.get("lifecycle") != "active":
            continue
        raw = worker.get("valid_until")
        if not raw:
            continue
        try:
            deadline = _parse_valid_until(raw)
        except ValueError:
            warnings.append(f"active worker {worker_id} has malformed valid_until {raw!r}")
            continue
        if deadline <= now:
            warnings.append(
                f"active worker {worker_id} qualification valid_until expired at {deadline.isoformat()}"
            )
        elif deadline <= horizon:
            days = (deadline - now).total_seconds() / 86400
            warnings.append(
                f"active worker {worker_id} qualification valid_until expires in "
                f"{days:.1f} days at {deadline.isoformat()}"
            )
    return warnings


def validate_cross_references(
    spec: dict[str, Any], *, as_of: datetime | None = None
) -> list[str]:
    errors: list[str] = []
    hosts = spec.get("hosts", {})
    profiles = spec.get("hardware_profiles", {})
    engines = spec.get("engines", {})
    models = spec.get("models", {})
    workers = spec.get("workers", {})
    pools = spec.get("pools", {})
    routes = spec.get("routes", {})
    aliases = spec.get("model_aliases", {})

    for host_name, host in hosts.items():
        profile = host.get("hardware_profile")
        if profile and profile not in profiles:
            errors.append(f"host {host_name} references unknown hardware_profile {profile!r}")
        if host.get("lifecycle") == "uncommissioned":
            if host_name in routes and routes[host_name]:
                errors.append(f"uncommissioned host {host_name} must not have active routes")

    for profile_name, profile in profiles.items():
        rel = profile.get("path")
        if rel and not (REPO_ROOT / rel).exists():
            errors.append(f"profile {profile_name} path does not exist: {rel}")
        if profile.get("profile_sha256") and not HEX64.fullmatch(str(profile["profile_sha256"])):
            errors.append(f"profile {profile_name} has invalid profile_sha256")

    for engine_name, engine in engines.items():
        digest = str(engine.get("runtime_digest", ""))
        if not PREFIXED_HEX64.fullmatch(digest):
            errors.append(f"engine {engine_name} runtime_digest must be sha256:<64 hex>")
        if engine_name in ENGINE_RETIRED and engine.get("lifecycle") != "retired":
            errors.append(f"engine {engine_name} must be lifecycle retired")
        if engine.get("lifecycle") == "active" and engine_name in ENGINE_RETIRED:
            errors.append(f"retired engine {engine_name} cannot be active")

    for model_name, model in models.items():
        if model.get("lifecycle") not in {"active", "retired"}:
            errors.append(f"model {model_name} has invalid lifecycle")
        for digest in model.get("artifact_sha256", []):
            if not HEX64.fullmatch(str(digest)):
                errors.append(f"model {model_name} artifact_sha256 invalid: {digest!r}")
        revision = str(model.get("source_revision", ""))
        if revision.lower() in COMMITISH or revision == "":
            errors.append(f"model {model_name} has floating/empty source_revision {revision!r}")
        if int(model.get("answer_allowance", 0)) < 1:
            errors.append(f"model {model_name} answer_allowance must be positive")
        if int(model.get("context_length", 0)) < 1 or int(model.get("max_concurrency", 0)) < 1:
            errors.append(f"model {model_name} context_concurrency envelope invalid")

    for worker_id, worker in workers.items():
        host_name = worker.get("host")
        if host_name not in hosts:
            errors.append(f"worker {worker_id} references unknown host {host_name!r}")
        engine_name = worker.get("engine")
        if engine_name not in engines:
            errors.append(f"worker {worker_id} references unknown engine {engine_name!r}")
        else:
            engine = engines[engine_name]
            if worker.get("lifecycle") == "active" and engine.get("lifecycle") != "active":
                errors.append(f"active worker {worker_id} cannot use retired engine {engine_name}")
            if worker.get("runtime_image_digest") != engine.get("runtime_digest"):
                errors.append(
                    f"worker {worker_id} runtime_image_digest != engine {engine_name} runtime_digest"
                )
        model_name = worker.get("model_id")
        if model_name not in models:
            errors.append(f"worker {worker_id} references unknown model {model_name!r}")
        else:
            model = models[model_name]
            raw_digest = str(worker.get("artifact_digest", "")).removeprefix("sha256:")
            if raw_digest not in model.get("artifact_sha256", []):
                errors.append(
                    f"worker {worker_id} artifact_digest is not attested by model {model_name}"
                )
            if int(worker["context_limit"]) > int(model["context_length"]):
                errors.append(
                    f"worker {worker_id} context_limit exceeds model {model_name} context_length"
                )
            if int(worker["max_concurrency"]) > int(model["max_concurrency"]):
                errors.append(
                    f"worker {worker_id} max_concurrency exceeds model {model_name} max_concurrency"
                )
            if worker.get("lifecycle") == "active" and model.get("lifecycle") != "active":
                errors.append(f"active worker {worker_id} cannot use retired model {model_name}")
            if worker.get("lifecycle") == "active":
                budget = worker.get("reasoning_budget")
                model_budget = model.get("reasoning_budget")
                if budget is not None and model_budget is not None and int(budget) > int(model_budget):
                    errors.append(
                        f"worker {worker_id} reasoning_budget exceeds model {model_name} cap"
                    )
        if not PREFIXED_HEX64.fullmatch(str(worker.get("artifact_digest", ""))):
            errors.append(f"worker {worker_id} artifact_digest invalid")
        if not PREFIXED_HEX64.fullmatch(str(worker.get("runtime_image_digest", ""))):
            errors.append(f"worker {worker_id} runtime_image_digest invalid")
        if str(worker.get("revision", "")).lower() in COMMITISH or not worker.get("revision"):
            errors.append(f"worker {worker_id} revision must be pinned")
        if not PREFIXED_HEX64.fullmatch(str(worker.get("runtime_image_digest", ""))):
            errors.append(f"worker {worker_id} runtime_image_digest invalid")
        if not worker.get("valid_until"):
            errors.append(f"worker {worker_id} needs valid_until")
        elif worker.get("lifecycle") == "active":
            try:
                deadline = _parse_valid_until(worker["valid_until"])
            except ValueError:
                errors.append(
                    f"active worker {worker_id} has malformed valid_until "
                    f"{worker['valid_until']!r}"
                )
            else:
                if deadline <= _utc(as_of):
                    errors.append(
                        f"active worker {worker_id} qualification valid_until expired at "
                        f"{deadline.isoformat()}"
                    )

    for pool_key, pool in pools.items():
        host_name = pool.get("host")
        if host_name not in hosts:
            errors.append(f"pool {pool_key} references unknown host {host_name!r}")
        members = pool.get("workers", [])
        if not members:
            errors.append(f"pool {pool_key} has no workers")
            continue
        for worker_id in members:
            worker = workers.get(worker_id)
            if worker is None:
                errors.append(f"pool {pool_key} references unknown worker {worker_id!r}")
                continue
            if worker.get("host") != host_name:
                errors.append(f"pool {pool_key} worker {worker_id} belongs to another host")
            if worker.get("pool") != pool_key.split("/", 1)[1]:
                errors.append(f"pool {pool_key} worker {worker_id} belongs to another pool")
            if worker.get("lifecycle") != "active":
                errors.append(f"pool {pool_key} includes retired worker {worker_id}")
        context_limit = int(pool.get("context_limit", 0))
        max_concurrency = int(pool.get("max_concurrency", 0))
        member_records = [workers[w] for w in members if w in workers]
        model_contexts = [int(models[w["model_id"]]["context_length"])
                          for w in member_records if w.get("model_id") in models]
        model_limits = [int(w["context_limit"]) for w in member_records]
        concurrency_sum = sum(int(w["max_concurrency"]) for w in member_records)
        if model_limits and context_limit > min(model_limits):
            errors.append(f"pool {pool_key} context_limit exceeds min(worker context_limit)")
        if model_contexts and context_limit > min(model_contexts):
            errors.append(f"pool {pool_key} context_limit exceeds min(model context_length)")
        if max_concurrency > concurrency_sum:
            errors.append(
                f"pool {pool_key} max_concurrency {max_concurrency} exceeds sum of workers {concurrency_sum}"
            )
        if max_concurrency < 1:
            errors.append(f"pool {pool_key} max_concurrency must be positive")
        for fallback in pool.get("fallback", []):
            if f"{host_name}/{fallback}" not in pools:
                errors.append(f"pool {pool_key} fallback references unknown pool {fallback!r}")

    for host_name, host_routes in routes.items():
        if host_name not in hosts:
            errors.append(f"routes reference unknown host {host_name!r}")
            continue
        for route in host_routes:
            pool_name = route.get("pool")
            if f"{host_name}/{pool_name}" not in pools:
                errors.append(f"route {route.get('id')} on {host_name} references unknown pool {pool_name!r}")
            for fallback in route.get("fallback", []):
                if f"{host_name}/{fallback}" not in pools:
                    errors.append(
                        f"route {route.get('id')} on {host_name} fallback references unknown pool {fallback!r}"
                    )
            if not route.get("id") or not isinstance(route.get("match"), dict):
                errors.append(f"route on {host_name} missing id/match")
            reasoning = route.get("reasoning")
            if isinstance(reasoning, dict) and "answer_allowance" in reasoning:
                if int(reasoning["answer_allowance"]) < 1:
                    errors.append(f"route {route.get('id')} on {host_name} needs finite output bound")

    for host_name, host_aliases in aliases.items():
        if host_name not in hosts:
            errors.append(f"model_aliases reference unknown host {host_name!r}")
            continue
        for alias_name, alias in host_aliases.items():
            pool_name = alias.get("pool")
            if f"{host_name}/{pool_name}" not in pools:
                errors.append(
                    f"alias {alias_name} on {host_name} references unknown pool {pool_name!r}"
                )
            if not isinstance(alias.get("reasoning"), dict):
                errors.append(f"alias {alias_name} on {host_name} needs reasoning policy")

    unsupported_ids = {rule.get("id") for rule in spec.get("unsupported_configurations", [])}
    missing = sorted(REQUIRED_UNSUPPORTED - unsupported_ids)
    if missing:
        errors.append(f"missing mandatory unsupported_configurations rules: {missing}")

    seen_triggers = {trigger.get("type") for trigger in spec.get("requalification_triggers", [])}
    for required in _REQUIRED_TRIGGERS:
        if required not in seen_triggers:
            errors.append(f"missing requalification trigger type {required!r}")

    binding = spec.get("release_binding", {})
    manifest_digest = binding.get("release_manifest_digest")
    if manifest_digest is not None and not HEX64.fullmatch(str(manifest_digest)):
        errors.append("release_binding.release_manifest_digest must be 64 hex or null")
    return errors


_REQUIRED_TRIGGERS = {
    "release_change",
    "config_change",
    "engine_change",
    "model_change",
    "hardware_change",
    "policy_change",
    "schema_change",
}


def validate_spec(spec_path: Path, schema_path: Path, root: Path = REPO_ROOT) -> list[str]:
    try:
        import jsonschema
    except ImportError as exc:  # pragma: no cover - environment guard
        raise SpecError("jsonschema is required to validate the system spec") from exc
    spec = load_spec(spec_path)
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    errors = [f"schema: {error.json_path}: {error.message}" for error in validator.iter_errors(spec)]
    if errors:
        return errors
    errors.extend(validate_cross_references(spec))
    # Verify profile file hashes against the working tree.
    for profile_name, profile in spec.get("hardware_profiles", {}).items():
        rel = profile.get("path")
        if not rel:
            errors.append(f"profile {profile_name} has no path")
            continue
        path = root / rel
        if not path.exists():
            errors.append(f"profile {profile_name} missing file {rel}")
        elif profile.get("profile_sha256") != sha256_file(path):
            errors.append(
                f"profile {profile_name} profile_sha256 does not match {rel}"
            )
    return errors


def diff_inventory(spec_path: Path, root: Path = REPO_ROOT) -> list[str]:
    spec = load_spec(spec_path)
    inventory = load_inventory(root)
    errors: list[str] = []

    # Hosts and basic host variables.
    spec_hosts = spec.get("hosts", {})
    inv_hosts = inventory["hosts"]
    if set(spec_hosts) != set(inv_hosts):
        errors.append(
            f"hosts mismatch: spec={sorted(spec_hosts)} inventory={sorted(inv_hosts)}"
        )
    for host_name in sorted(set(spec_hosts) & set(inv_hosts)):
        host = spec_hosts[host_name]
        info = inv_hosts[host_name]
        if set(host.get("inventory_groups", [])) != set(info["groups"]):
            errors.append(
                f"host {host_name} inventory_groups mismatch: "
                f"spec={sorted(host.get('inventory_groups', []))} inventory={info['groups']}"
            )
        for field in ("ansible_host", "hardware_profile", "platform_release",
                      "platform_codename", "node_roles", "capabilities", "features"):
            if host.get(field) != info[field]:
                errors.append(
                    f"host {host_name} {field} mismatch: spec={host.get(field)!r} "
                    f"inventory={info[field]!r}"
                )
        doc = info["doc"]
        if "orchestrator_gateway_enabled" in doc and doc["orchestrator_gateway_enabled"]:
            gateway = host.get("gateway") or {}
            expected_gateway = {
                "release_id": doc.get("orchestrator_gateway_release_id"),
                "release_dir": doc.get("orchestrator_gateway_release_dir"),
                "local_port": doc.get("orchestrator_gateway_port"),
                "remote_host": doc.get("orchestrator_gateway_remote_host"),
                "remote_port": doc.get("orchestrator_gateway_remote_port"),
                "local_listener_mode": doc.get("orchestrator_gateway_local_listener_mode"),
                "tls_sans": doc.get("orchestrator_gateway_tls_sans"),
                "allowed_client_cidrs": doc.get("orchestrator_gateway_remote_client_cidrs"),
            }
            for key, expected in expected_gateway.items():
                if gateway.get(key) != expected:
                    errors.append(
                        f"host {host_name} gateway.{key} mismatch: "
                        f"spec={gateway.get(key)!r} inventory={expected!r}"
                    )
        routes = doc.get("orchestrator_gateway_routes", [])
        if routes:
            if spec.get("routes", {}).get(host_name) != routes:
                errors.append(f"host {host_name} routes do not match inventory")
        aliases = doc.get("orchestrator_gateway_model_aliases", {})
        if aliases:
            if spec.get("model_aliases", {}).get(host_name) != aliases:
                errors.append(f"host {host_name} model_aliases do not match inventory")

    # Hardware profiles parity.
    profiles_dir = root / "profiles/hardware"
    profile_files = {
        path.stem: path for path in profiles_dir.glob("*.yml") if path.name != "template.yml"
    }
    spec_profiles = spec.get("hardware_profiles", {})
    if set(spec_profiles) != set(profile_files):
        errors.append(
            f"hardware_profiles mismatch: spec={sorted(spec_profiles)} inventory={sorted(profile_files)}"
        )
    for profile_name in sorted(set(spec_profiles) & set(profile_files)):
        path = profile_files[profile_name]
        profile_doc = load_yaml(path)
        profile_spec = spec_profiles[profile_name]
        if profile_spec.get("path") != str(path.relative_to(root)):
            errors.append(f"profile {profile_name} path mismatch")
        if profile_spec.get("profile_sha256") != sha256_file(path):
            errors.append(f"profile {profile_name} hash mismatch")
        for key in ("platform", "cpu", "gpu", "memory", "pcie", "firmware"):
            if profile_spec.get(key) != (profile_doc.get(key) or {}):
                errors.append(f"profile {profile_name} {key} mismatch with {path}")

    # Workers parity.
    expected_workers = active_workers(inventory)
    spec_workers = spec.get("workers", {})
    if set(spec_workers) != set(expected_workers):
        errors.append(
            f"workers mismatch: spec={sorted(spec_workers)} inventory={sorted(expected_workers)}"
        )
    for worker_id in sorted(set(spec_workers) & set(expected_workers)):
        expected = expected_workers[worker_id]
        actual = spec_workers[worker_id]
        for key in expected:
            if key == "evidence_ids":
                # Optional evidence list; if present it must contain inventory values.
                if key in actual and set(expected.get(key, [])) - set(actual[key]):
                    errors.append(f"worker {worker_id} evidence_ids missing inventory values")
                continue
            if actual.get(key) != expected.get(key):
                errors.append(
                    f"worker {worker_id} {key} mismatch: spec={actual.get(key)!r} "
                    f"inventory={expected.get(key)!r}"
                )

    # Pools parity.
    expected = expected_pools(expected_workers)
    spec_pools = spec.get("pools", {})
    if set(spec_pools) != set(expected):
        errors.append(f"pools mismatch: spec={sorted(spec_pools)} expected={sorted(expected)}")
    for pool_key in sorted(set(spec_pools) & set(expected)):
        if spec_pools[pool_key] != expected[pool_key]:
            errors.append(
                f"pool {pool_key} mismatch: spec={spec_pools[pool_key]!r} expected={expected[pool_key]!r}"
            )

    # Models parity: all worker models exist, lifecycle and artifact attestation match.
    spec_models = spec.get("models", {})
    expected_model_ids = {worker["model_id"] for worker in expected_workers.values()}
    if set(spec_models) != expected_model_ids:
        errors.append(
            f"models mismatch: spec={sorted(spec_models)} workers={sorted(expected_model_ids)}"
        )
    for model_id in sorted(set(spec_models) & expected_model_ids):
        model = spec_models[model_id]
        related = [worker for worker in expected_workers.values() if worker["model_id"] == model_id]
        expected_lifecycle = "active" if any(w["lifecycle"] == "active" for w in related) else "retired"
        if model.get("lifecycle") != expected_lifecycle:
            errors.append(
                f"model {model_id} lifecycle {model.get('lifecycle')!r} != expected {expected_lifecycle!r}"
            )
        for worker in related:
            if worker["artifact_digest"].removeprefix("sha256:") not in model.get("artifact_sha256", []):
                errors.append(f"model {model_id} missing worker {worker['worker_id']} artifact digest")

    # Engines parity.
    spec_engines = spec.get("engines", {})
    used_engines = {worker["engine"] for worker in expected_workers.values()}
    required_engines = used_engines | ENGINE_RETIRED
    missing_engines = required_engines - set(spec_engines)
    if missing_engines:
        errors.append(f"engines missing required entries: {sorted(missing_engines)}")
    for engine_name in sorted(used_engines & set(spec_engines)):
        active = any(w["engine"] == engine_name and w["lifecycle"] == "active"
                     for w in expected_workers.values())
        expected_lifecycle = "active" if active else "retired"
        if spec_engines[engine_name].get("lifecycle") != expected_lifecycle:
            errors.append(
                f"engine {engine_name} lifecycle {spec_engines[engine_name].get('lifecycle')!r} "
                f"!= expected {expected_lifecycle!r}"
            )
    return errors


def _fmt(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (list, tuple)):
        return ", ".join(_fmt(item) for item in value) or "—"
    if isinstance(value, dict):
        return ", ".join(f"{k}={_fmt(v)}" for k, v in sorted(value.items())) or "—"
    return str(value).replace("|", "\\|")


def render_markdown(spec: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# AIHost Authoritative System Specification")
    lines.append("")
    lines.append("<!-- Generated by scripts/system_spec.py render. Do not edit by hand. -->")
    lines.append("")
    lines.append(f"- **Spec ID:** `{spec['spec_id']}`")
    lines.append(f"- **Spec revision:** `{spec['spec_revision']}`")
    lines.append(f"- **Status:** `{spec['status']}`")
    lines.append(f"- **Baseline commit:** `{spec['release_binding']['baseline_commit']}`")
    manifest = spec["release_binding"].get("release_manifest_digest") or "not yet bound"
    lines.append(f"- **Release manifest digest:** `{manifest}`")
    lines.append("")
    lines.append("## Platform baseline")
    lines.append("")
    pb = spec["platform_baseline"]
    lines.append(f"- **Production OS:** {pb['production_os']}")
    lines.append(f"- **Platform release / codename:** `{pb['platform_release']}` / `{pb['platform_codename']}`")
    lines.append(f"- **Kernel minimum:** `{pb['kernel_minimum']}`")
    lines.append("")
    lines.append("## Hosts")
    lines.append("")
    lines.append("| Host | Lifecycle | Address | Hardware profile | OS | Node roles | Gateway release |")
    lines.append("|---|---|---|---|---|---|---|")
    for host_name, host in sorted(spec["hosts"].items()):
        gw = host.get("gateway", {})
        lines.append(
            f"| `{host_name}` | `{host['lifecycle']}` | `{_fmt(host['ansible_host'])}` | "
            f"`{_fmt(host['hardware_profile'])}` | "
            f"`{_fmt(host['platform_release'])}`/`{_fmt(host['platform_codename'])}` | "
            f"`{_fmt(host['node_roles'])}` | `{_fmt(gw.get('release_id'))}` |"
        )
    lines.append("")
    lines.append("## Hardware profiles")
    lines.append("")
    lines.append("| Profile | Status | Platform | GPU | Memory | PCIe | Profile SHA-256 |")
    lines.append("|---|---|---|---|---|---|---|")
    for name, profile in sorted(spec["hardware_profiles"].items()):
        platform = profile["platform"]
        memory = profile.get("memory", {}).get("installed_gib", {})
        pcie = profile.get("pcie", {}).get("host_link", {})
        gpu_count = profile.get("gpu", {}).get("count_expected")
        lines.append(
            f"| `{name}` | `{profile['qualification_status']}` | "
            f"{platform.get('manufacturer')} {platform.get('product_family')} | "
            f"{gpu_count}× {profile.get('gpu', {}).get('expected_models', [{}])[0].get('model', '—') if profile.get('gpu', {}).get('expected_models') else '—'} | "
            f"{_fmt(memory.get('expected'))} GiB ±{_fmt(memory.get('tolerance_gib'))} | "
            f"Gen{_fmt(pcie.get('expected_negotiated_generation'))} (max Gen{_fmt(pcie.get('max_generation'))}) | "
            f"`{profile['profile_sha256']}` |"
        )
    lines.append("")
    lines.append("## Engines")
    lines.append("")
    lines.append("| Engine | Lifecycle | Type | Version / revision | Runtime digest | Adapter |")
    lines.append("|---|---|---|---|---|---|")
    for name, engine in sorted(spec["engines"].items()):
        lines.append(
            f"| `{name}` | `{engine['lifecycle']}` | `{engine['type']}` | "
            f"`{_fmt(engine['version_or_revision'])}` | `{engine['runtime_digest']}` | "
            f"`{engine['adapter']}` |"
        )
    lines.append("")
    lines.append("## Models")
    lines.append("")
    lines.append("| Model | Lifecycle | Served name | Quant | Context | Max concurrency | Reasoning / answer | Artifact SHA-256 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for name, model in sorted(spec["models"].items()):
        lines.append(
            f"| `{name}` | `{model['lifecycle']}` | `{model['served_name']}` | "
            f"`{model['quantization']}` | {model['context_length']} | {model['max_concurrency']} | "
            f"{_fmt(model['reasoning_budget'])} / {model['answer_allowance']} | "
            f"`{', '.join(model['artifact_sha256'])}` |"
        )
    lines.append("")
    lines.append("## Workers")
    lines.append("")
    lines.append("| Worker | Host | Lifecycle | Pool | Engine | Model | State | GPU | Context | Max conc | Endpoint |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for worker_id, worker in sorted(spec["workers"].items()):
        lines.append(
            f"| `{worker_id}` | `{worker['host']}` | `{worker['lifecycle']}` | "
            f"`{worker['pool']}` | `{worker['engine']}` | `{worker['model_id']}` | "
            f"`{worker['state']}` | `{', '.join(worker['gpu_assignment']) or '—'}` | "
            f"{worker['context_limit']} | {worker['max_concurrency']} | `{worker['endpoint']}` |"
        )
    lines.append("")
    lines.append("## Pools")
    lines.append("")
    lines.append("| Pool key | Host | Workers | Context limit | Max concurrency |")
    lines.append("|---|---|---|---|---|")
    for pool_key, pool in sorted(spec["pools"].items()):
        lines.append(
            f"| `{pool_key}` | `{pool['host']}` | {_fmt(pool['workers'])} | "
            f"{pool['context_limit']} | {pool['max_concurrency']} |"
        )
    lines.append("")
    lines.append("## Routes and aliases")
    lines.append("")
    for host_name in sorted(spec["routes"]):
        lines.append(f"### `{host_name}` routes")
        lines.append("")
        lines.append("| Route | Match | Pool | Fallback | Reasoning |")
        lines.append("|---|---|---|---|---|")
        for route in spec["routes"][host_name]:
            lines.append(
                f"| `{route['id']}` | `{_fmt(route.get('match'))}` | `{route['pool']}` | "
                f"`{_fmt(route.get('fallback', []))}` | `{_fmt(route.get('reasoning'))}` |"
            )
        lines.append("")
        aliases = spec.get("model_aliases", {}).get(host_name, {})
        if aliases:
            lines.append(f"### `{host_name}` aliases")
            lines.append("")
            lines.append("| Alias | Pool | Reasoning |")
            lines.append("|---|---|---|")
            for alias_name, alias in sorted(aliases.items()):
                lines.append(
                    f"| `{alias_name}` | `{alias['pool']}` | `{_fmt(alias.get('reasoning'))}` |"
                )
            lines.append("")
    lines.append("## API capabilities")
    lines.append("")
    api = spec["api_capabilities"]
    lines.append(f"- **Endpoints:** `{', '.join(api['endpoints'])}`")
    lines.append(f"- **Streaming:** `{_fmt(api['streaming'])}`")
    lines.append(f"- **Tools:** `{_fmt(api['tools'])}`")
    lines.append(f"- **Structured output:** `{_fmt(api['structured_output'])}`")
    lines.append(f"- **Reasoning:** `{_fmt(api['reasoning'])}`")
    lines.append(f"- **Unsupported:** `{', '.join(api['unsupported'])}`")
    lines.append("")
    lines.append("## Security boundaries")
    lines.append("")
    for section, value in sorted(spec["security_boundaries"].items()):
        lines.append(f"- **{section}:** `{_fmt(value)}`")
    lines.append("")
    lines.append("## Unsupported configurations")
    lines.append("")
    lines.append("| ID | Rule | Enforced by | Reason |")
    lines.append("|---|---|---|---|")
    for rule in spec["unsupported_configurations"]:
        lines.append(
            f"| `{rule['id']}` | {_fmt(rule['rule'])} | {_fmt(rule['enforced_by'])} | "
            f"{_fmt(rule['reason'])} |"
        )
    lines.append("")
    lines.append("## Requalification triggers")
    lines.append("")
    lines.append("| Type | Condition | Paths |")
    lines.append("|---|---|---|")
    for trigger in spec["requalification_triggers"]:
        lines.append(
            f"| `{trigger['type']}` | {_fmt(trigger['condition'])} | {_fmt(trigger['paths'])} |"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, default=SPEC_PATH)
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    sub = parser.add_subparsers(dest="command", required=True)

    validate_parser = sub.add_parser("validate", help="schema and cross-reference validation")
    validate_parser.add_argument("--schema", type=Path, default=SCHEMA_PATH)

    diff_parser = sub.add_parser("diff-inventory", help="verify parity with production inventory")
    diff_parser.add_argument("--json", action="store_true")

    render_parser = sub.add_parser("render", help="render docs/system-spec.md")
    render_parser.add_argument("--output", type=Path, default=None)

    args = parser.parse_args(argv)
    try:
        if args.command == "validate":
            errors = validate_spec(args.spec, args.schema, args.root)
            if not errors:
                for warning in active_worker_valid_until_warnings(load_spec(args.spec)):
                    print(f"WARNING: {warning}", file=sys.stderr)
        elif args.command == "diff-inventory":
            errors = diff_inventory(args.spec, args.root)
        else:
            spec = load_spec(args.spec)
            errors = validate_cross_references(spec)
            if not errors:
                rendered = render_markdown(spec)
                if args.output:
                    args.output.parent.mkdir(parents=True, exist_ok=True)
                    args.output.write_text(rendered, encoding="utf-8")
                else:
                    print(rendered, end="")
                return 0
    except SpecError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if errors:
        if args.command == "diff-inventory" and getattr(args, "json", False):
            print(json.dumps({"ok": False, "errors": errors}, indent=2))
        else:
            for error in errors:
                print(f"ERROR: {error}", file=sys.stderr)
        return 1
    if args.command == "diff-inventory" and getattr(args, "json", False):
        print(json.dumps({"ok": True, "errors": []}))
    else:
        print(f"{args.command}: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
