from __future__ import annotations

import hashlib
import json
import ipaddress
import math
import posixpath
import re
import stat
from pathlib import Path, PurePosixPath
from typing import Iterable


def invalid_cidrs(values: Iterable[object]) -> list[str]:
    invalid: list[str] = []
    for value in values:
        try:
            ipaddress.ip_network(str(value), strict=False)
        except ValueError:
            invalid.append(str(value))
    return invalid


def invalid_ports(values: Iterable[object]) -> list[str]:
    invalid: list[str] = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int):
            invalid.append(str(value))
            continue
        port = value
        if port < 1 or port > 65535:
            invalid.append(str(value))
    return invalid


def invalid_logrotate_paths(values: Iterable[object]) -> list[str]:
    invalid: list[str] = []
    allowed_root = PurePosixPath("/var/log/local-ai")

    for value in values:
        if not isinstance(value, str):
            invalid.append(str(value))
            continue

        candidate = PurePosixPath(value)
        if not candidate.is_absolute():
            invalid.append(value)
            continue

        if candidate == PurePosixPath("/var/log/*.log"):
            invalid.append(value)
            continue

        if candidate.parent != allowed_root:
            invalid.append(value)
            continue

        if candidate.name in {"", ".", ".."}:
            invalid.append(value)
            continue

        if "/" in candidate.name:
            invalid.append(value)
            continue

    return invalid


def path_is_safe_descendant(value: object, allowed_root: object) -> bool:
    if not isinstance(value, str) or not isinstance(allowed_root, str):
        return False
    if not value or not allowed_root or "\x00" in value or "\x00" in allowed_root:
        return False

    candidate = PurePosixPath(value)
    root = PurePosixPath(allowed_root)
    if not candidate.is_absolute() or ".." in candidate.parts:
        return False
    if not root.is_absolute() or ".." in root.parts:
        return False
    if value != posixpath.normpath(value) or allowed_root != posixpath.normpath(allowed_root):
        return False

    candidate_path = Path(value)
    allowed_root_path = Path(allowed_root)
    if allowed_root_path not in candidate_path.parents:
        return False

    if allowed_root_path == Path("/"):
        return True

    try:
        if allowed_root_path.resolve(strict=False) != allowed_root_path:
            return False
    except (OSError, RuntimeError, ValueError):
        return False

    current = allowed_root_path
    for part in candidate_path.relative_to(allowed_root_path).parts:
        try:
            current_stat = current.lstat()
        except FileNotFoundError:
            break
        except OSError:
            return False
        if stat.S_ISLNK(current_stat.st_mode):
            return False
        current /= part
    else:
        try:
            current_stat = current.lstat()
        except FileNotFoundError:
            return True
        except OSError:
            return False
        if stat.S_ISLNK(current_stat.st_mode):
            return False

    return True


def path_is_strictly_within(value: object, allowed_root: object) -> bool:
    if not path_is_safe_descendant(value, allowed_root):
        return False

    try:
        allowed_root_stat = Path(str(allowed_root)).lstat()
    except (OSError, ValueError):
        return False
    return stat.S_ISDIR(allowed_root_stat.st_mode)


_CLIENT_SCOPES = {"workload", "qualification", "monitoring", "admin", "telemetry"}
_PRIORITIES = {"interactive", "batch", "background"}


def client_registry(clients: Iterable[dict], tokens: dict) -> dict:
    """Gateway client registry (R6) from inventory clients and their tokens: digests only, never a token."""
    import hashlib

    entries = []
    seen: set[str] = set()
    for client in clients:
        client_id = str(client["client_id"])
        if client_id in seen:
            raise ValueError(f"duplicate gateway client {client_id!r}")
        seen.add(client_id)
        scopes = list(client.get("scopes") or [])
        if not scopes or set(scopes) - _CLIENT_SCOPES:
            raise ValueError(f"gateway client {client_id!r}: scopes must be a non-empty subset of {sorted(_CLIENT_SCOPES)}")
        default_priority = client.get("default_priority", "interactive")
        max_priority = client.get("max_priority", default_priority)
        if default_priority not in _PRIORITIES or max_priority not in _PRIORITIES:
            raise ValueError(f"gateway client {client_id!r}: unknown priority class")
        token = str(tokens[client_id])
        entry = {"client_id": client_id, "token_sha256": hashlib.sha256(token.encode()).hexdigest(), "scopes": scopes,
                 "default_priority": default_priority, "max_priority": max_priority}
        if client.get("quota"):
            entry["quota"] = dict(client["quota"])
        entries.append(entry)
    return {"clients": entries}


class FilterModule:
    def filters(self) -> dict[str, object]:
        return {
            "aihost_invalid_cidrs": invalid_cidrs,
            "aihost_invalid_ports": invalid_ports,
            "aihost_invalid_logrotate_paths": invalid_logrotate_paths,
            "aihost_path_is_safe_descendant": path_is_safe_descendant,
            "aihost_path_is_strictly_within": path_is_strictly_within,
            "aihost_boot_param_allowed": self.boot_param_allowed,
            "aihost_model_stamp": model_stamp,
            "aihost_safe_model_paths": safe_model_paths,
            "aihost_catalog_invalid_entries": catalog_invalid_entries,
            "aihost_catalog_excess_variants": catalog_excess_variants,
            "aihost_drift_classify": drift_classify,
            "aihost_client_registry": client_registry,
        }

    @staticmethod
    def boot_param_allowed(value: object, patterns: Iterable[object]) -> bool:
        import re

        string_value = str(value)
        return any(re.match(str(pattern), string_value) for pattern in patterns)


def safe_model_paths(paths: Iterable[str]) -> bool:
    """Require distinct relative files with no file/directory collisions."""
    seen: set[str] = set()
    for path in paths:
        if not isinstance(path, str) or not path.isprintable() or path in seen:
            return False
        if any(part in ("", ".", "..") for part in path.split("/")):
            return False
        seen.add(path)
    return not any(str(parent) in seen for path in seen for parent in PurePosixPath(path).parents)


def model_stamp(model: dict) -> str:
    """Bind each artifact digest to its relative path, independent of order."""
    pairs = sorted((item.get("path", ""), item["sha256"]) for item in model.get("artifacts", []))
    digest = hashlib.sha256(json.dumps(pairs, separators=(",", ":")).encode()).hexdigest()
    return f"{model.get('repo_id', '')}|{model.get('revision', '')}|{digest}"


def as_positive_float(value: object, *, allow_zero: bool = False) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    if not math.isfinite(number) or number < 0 or (number == 0 and not allow_zero):
        return None
    return number


def _valid_tensor_parallel(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value in (1, 2)


def catalog_invalid_entries(catalog: dict) -> list[str]:
    """Return human-readable problems with the curated model catalog structure."""
    problems: list[str] = []
    per_device = as_positive_float(catalog.get("model_catalog_per_device_vram_gib"))
    reserve = catalog.get("model_catalog_kv_cache_reserve_gib")
    if per_device is None:
        problems.append("model_catalog_per_device_vram_gib must be a positive number")
    if as_positive_float(reserve, allow_zero=True) is None:
        problems.append("model_catalog_kv_cache_reserve_gib must be a non-negative number")
    entries = catalog.get("model_catalog_entries", [])
    if not entries:
        problems.append("model_catalog_entries must be non-empty")
        return problems
    seen_ids: set[str] = set()
    for entry in entries:
        entry_id = str(entry.get("id", ""))
        if not entry_id:
            problems.append("catalog entry missing id")
            continue
        if entry_id in seen_ids:
            problems.append(f"duplicate catalog id: {entry_id}")
        seen_ids.add(entry_id)
        repo_id = str(entry.get("repo_id", ""))
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]+", repo_id):
            problems.append(f"{entry_id}: invalid repo_id {repo_id!r}")
        variants = entry.get("variants", [])
        if not variants:
            problems.append(f"{entry_id}: must declare at least one variant")
            continue
        for variant in variants:
            quant = str(variant.get("quant", ""))
            label = f"{entry_id}/{quant}"
            if as_positive_float(variant.get("size_gib")) is None:
                problems.append(f"{label}: size_gib must be a positive number")
            tp = variant.get("recommended_tensor_parallel")
            if tp is not None and not _valid_tensor_parallel(tp):
                problems.append(f"{label}: recommended_tensor_parallel must be 1, 2, or null")
    return problems


def drift_classify(validation_document: object, numa_stability: object = "PASS") -> str:
    """Classify coarse drift state honestly from validation outcome.

    Returns one of: blocking_drift, unresolved_drift, unknown_drift, no_drift.
    Fail-closed: a missing/unparsed document, an unexpected status, or
    NOT_TESTED are never reported as no_drift, because "we could not verify"
    is not the same as "nothing drifted".
    """
    if not isinstance(validation_document, dict):
        return "unknown_drift"
    status = validation_document.get("status")
    if status == "BLOCKED":
        return "blocking_drift"
    if status == "FAIL" or numa_stability == "FAIL":
        return "unresolved_drift"
    if status == "PASS":
        return "no_drift"
    return "unknown_drift"


def catalog_excess_variants(catalog: dict) -> list[str]:
    """Return deployable catalog variants whose per-device share exceeds the VRAM pool.

    A variant is deployable when recommended_tensor_parallel is set; tp=null marks
    an intentionally excluded size (listed for honesty). The two B65 cards form a
    multi-device pool, and each variant must fit its per-device share plus a
    KV-cache/runtime reserve inside one card's memory.
    """
    per_device = as_positive_float(catalog.get("model_catalog_per_device_vram_gib"))
    reserve = as_positive_float(catalog.get("model_catalog_kv_cache_reserve_gib"), allow_zero=True)
    if per_device is None or reserve is None:
        return []
    excess: list[str] = []
    for entry in catalog.get("model_catalog_entries", []):
        entry_id = str(entry.get("id", ""))
        for variant in entry.get("variants", []):
            tp = variant.get("recommended_tensor_parallel")
            size = as_positive_float(variant.get("size_gib"))
            if not _valid_tensor_parallel(tp) or size is None:
                continue
            share = size / float(tp)
            if share + reserve > per_device:
                quant = str(variant.get("quant", ""))
                excess.append(f"{entry_id}/{quant}: {share:.1f} + {reserve:.0f} > {per_device:.0f} GiB/device")
    return excess
