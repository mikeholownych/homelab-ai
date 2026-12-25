#!/usr/bin/env python3
"""Loom 2D capacity-surface qualification runner (IOQ foundation).

  qualify_loom_surface.py run --base URL --token-file F|- --model ALIAS --profile PROFILE.json \
                              --out SURFACE.json [--grid-json GRID] [--metrics-url URL] [--dry-run]
  qualify_loom_surface.py rescore SURFACE.json [--out SURFACE.json]

The runner is read-only with respect to production hosts: it talks only to the authenticated gateway
(never a worker port directly), verifies the target alias identity against the execution profile before
and during the sweep, and emits a deterministic capacity-surface artifact. It never writes the CAIS
ledger/capabilities or grants qualifications.

Host DRM GTT metrics (``mem_info_gtt_used``) are exposed on ``node_exporter`` (:9100/metrics), scraped or
tunneled from the controller, rather than on the gateway :8443/metrics endpoint; pass that URL with
``--metrics-url`` when GTT sampling is required.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import copy
import hashlib
import json
import math
import os
import re
import ssl
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import jsonschema
import yaml

REPO = Path(__file__).resolve().parents[2]
SPEC_PATH = REPO / "spec/aihost-system.spec.yml"

DEFAULT_BASE = "https://10.0.8.6:8443"
DEFAULT_MODEL = "engineering/qwen4-loom"
DEFAULT_MAX_TOKENS = 256
DEFAULT_TTFT_P95_MS = 60000.0
# MS-S1 sysfs mem_info_gtt_used includes the 55 GiB Loom envelope plus other GPU
# clients (~0.3 GiB baseline on the 61.34 GiB GTT pool); compare against total GTT.
DEFAULT_MAX_GTT_BYTES = 65868951552
DEFAULT_MAX_THERMAL_C = 95.0
DEFAULT_KV_BYTES_PER_TOKEN = 0
DEFAULT_REQUEST_TIMEOUT = 300.0
DEFAULT_COOLDOWN_MAX_C = 60.0
DEFAULT_COOLDOWN_TIMEOUT_SECONDS = 180.0
VALIDITY_DAYS = 60
SCHEMA_VERSION = "1.0.0"

DEFAULT_GRID: dict[int, list[int]] = {
    4096: [1, 2, 4, 8, 16, 32, 64],
    16384: [1, 2, 4, 8, 16, 32],
    32768: [1, 2, 4, 8, 16],
    65536: [1, 2, 4, 8],
    131072: [1, 2, 4],
}

CELL_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["status"],
    "properties": {
        "status": {"type": "string"},
        "summary": {"type": "string"},
        "files": {"type": "array", "items": {"type": "object"}},
    },
    "additionalProperties": True,
}
CELL_VALIDATOR = jsonschema.Draft202012Validator(CELL_RESPONSE_SCHEMA)

PROMETHEUS_SAMPLE = re.compile(
    r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{[^}]*\})?\s+"
    r"([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)"
)
HEX64 = re.compile(r"^(?:sha256:)?[0-9a-f]{64}$")


class QualificationError(SystemExit):
    """Fail-closed configuration or identity error."""


# ---------------------------------------------------------------------------- helpers
def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _format_iso(value: datetime) -> str:
    value = value.astimezone(timezone.utc).replace(microsecond=0)
    return value.isoformat().replace("+00:00", "Z")


def _parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _recommended_valid_until(measured_at: str) -> str:
    return _format_iso(_parse_iso(measured_at) + timedelta(days=VALIDITY_DAYS))


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _local_spec_identity() -> tuple[str, str | None]:
    """Return (normalized spec digest, release binding manifest digest)."""
    try:
        raw = SPEC_PATH.read_text(encoding="utf-8")
        spec = yaml.safe_load(raw)
        if not isinstance(spec, dict):
            raise ValueError("spec is not a mapping")
        binding = spec.get("release_binding")
        release_manifest_digest = (
            binding.get("release_manifest_digest") if isinstance(binding, dict) else None
        )
        normalized = copy.deepcopy(spec)
        if isinstance(normalized.get("release_binding"), dict):
            normalized["release_binding"]["release_manifest_digest"] = None
        digest = _sha256_bytes(
            yaml.safe_dump(normalized, sort_keys=True, allow_unicode=True, width=4096).encode("utf-8")
        )
        return digest, release_manifest_digest
    except Exception:  # noqa: BLE001 - defensive blind except is intentional
        try:
            raw = SPEC_PATH.read_bytes()
        except OSError:
            raw = b""
        return _sha256_bytes(raw), None


def load_profile(path: str | Path) -> dict[str, Any]:
    try:
        profile = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise QualificationError(f"cannot read profile {path}: {exc}") from exc
    if not isinstance(profile, dict):
        raise QualificationError("profile must be a JSON object")
    for field in ("model_id", "artifact_digest"):
        if not isinstance(profile.get(field), str) or not profile[field]:
            raise QualificationError(f"profile is missing required identity field {field!r}")
    identity = {key: value for key, value in sorted(profile.items()) if key != "reasoning"}
    return identity


def load_grid(raw: str | None) -> dict[int, list[int]]:
    if raw is None:
        return {int(context): list(concurrencies) for context, concurrencies in DEFAULT_GRID.items()}
    text = raw
    candidate = Path(raw)
    if not raw.lstrip().startswith(("{", "[")) and candidate.is_file():
        text = candidate.read_text(encoding="utf-8")
    try:
        parsed = json.loads(text)
    except (OSError, json.JSONDecodeError) as exc:
        raise QualificationError(f"invalid --grid-json: {exc}") from exc
    grouped: dict[int, set[int]] = {}
    if isinstance(parsed, dict):
        for context, values in parsed.items():
            try:
                context_tokens = int(context)
            except (TypeError, ValueError) as exc:
                raise QualificationError(f"invalid context tier {context!r}") from exc
            if not isinstance(values, list) or not values:
                raise QualificationError(f"grid tier {context} must be a non-empty list of concurrencies")
            for value in values:
                concurrency = int(value)
                if concurrency < 1:
                    raise QualificationError(f"invalid concurrency {value!r} in grid tier {context}")
                grouped.setdefault(context_tokens, set()).add(concurrency)
    elif isinstance(parsed, list):
        for item in parsed:
            if isinstance(item, dict):
                context_tokens = int(item.get("context_tokens"))
                concurrency = int(item.get("concurrency"))
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                context_tokens, concurrency = int(item[0]), int(item[1])
            else:
                raise QualificationError(f"invalid grid cell {item!r}")
            if context_tokens < 1 or concurrency < 1:
                raise QualificationError(f"invalid grid cell {item!r}")
            grouped.setdefault(context_tokens, set()).add(concurrency)
    else:
        raise QualificationError("--grid-json must be a mapping of context->concurrencies or a cell list")
    if not grouped:
        raise QualificationError("grid must contain at least one cell")
    return {
        context: sorted(concurrencies)
        for context, concurrencies in sorted(grouped.items(), key=lambda item: item[0])
    }


def read_token(token_file: str) -> str:
    if token_file == "-":
        token = sys.stdin.read().strip()
    else:
        try:
            token = Path(token_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise QualificationError(f"cannot read token file {token_file}: {exc}") from exc
    if not token:
        raise QualificationError("gateway bearer token is empty")
    return token


def _headers(token: str) -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
        "X-AIHost-Cache": "bypass",
        "Cache-Control": "no-store",
    }


def _ssl_context() -> ssl.SSLContext:
    cafile = os.environ.get("SSL_CERT_FILE")
    return ssl.create_default_context(cafile=cafile) if cafile else ssl.create_default_context()


def _build_client(base: str, timeout: float = DEFAULT_REQUEST_TIMEOUT) -> httpx.Client:
    return httpx.Client(
        base_url=base.rstrip("/"),
        verify=_ssl_context(),
        timeout=httpx.Timeout(timeout, connect=min(30.0, timeout)),
        follow_redirects=False,
    )


# ---------------------------------------------------------------------------- gateway identity
def fetch_models(client: httpx.Client, headers: dict[str, str]) -> dict[str, Any]:
    response = client.get("/v1/models", headers=headers)
    if response.status_code != 200:
        raise QualificationError(f"/v1/models returned HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError as exc:
        raise QualificationError(f"/v1/models returned invalid JSON: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise QualificationError("/v1/models response is missing data[]")
    return payload


def fetch_health(client: httpx.Client, headers: dict[str, str]) -> dict[str, Any]:
    response = client.get("/health?strict=true", headers=headers)
    if response.status_code != 200:
        raise QualificationError(f"/health?strict=true returned HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError as exc:
        raise QualificationError(f"/health?strict=true returned invalid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise QualificationError("/health?strict=true response must be a JSON object")
    if "ready" in payload and payload.get("ready") is not True:
        raise QualificationError("gateway strict health is not ready")
    if str(payload.get("status", "")).lower() in {"unavailable", "draining"}:
        raise QualificationError(f"gateway strict health status is {payload.get('status')!r}")
    return payload


def target_serving_entry(models_payload: dict[str, Any], model: str) -> dict[str, Any]:
    entry = next((item for item in models_payload.get("data", []) if item.get("id") == model), None)
    if not isinstance(entry, dict):
        raise QualificationError(f"alias {model!r} is not served by the gateway")
    serving = entry.get("serving")
    if not isinstance(serving, list) or len(serving) != 1:
        count = len(serving) if isinstance(serving, list) else 0
        raise QualificationError(
            f"alias {model!r} reaches {count} workers; capacity qualification needs exactly one serving profile"
        )
    return entry


def check_identity(entry: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    serving = entry["serving"][0]
    mismatches = []
    for field in ("model_id", "artifact_digest"):
        if serving.get(field) != profile.get(field):
            mismatches.append((field, serving.get(field), profile.get(field)))
    if mismatches:
        detail = ", ".join(f"{field}: observed={observed!r} expected={expected!r}"
                           for field, observed, expected in mismatches)
        raise QualificationError(f"serving identity mismatch: {detail}")
    return serving


def _health_release_info(health: dict[str, Any]) -> tuple[str | None, str | None]:
    release_manifest_digest = None
    for key in ("release_manifest_digest", "manifest_digest", "signed_payload_sha256"):
        value = health.get(key)
        if isinstance(value, str) and value:
            release_manifest_digest = value.removeprefix("sha256:")
            break
    if release_manifest_digest is None:
        for section in ("release", "system_spec", "release_binding"):
            block = health.get(section)
            if not isinstance(block, dict):
                continue
            for key in ("release_manifest_digest", "manifest_digest", "signed_payload_sha256", "sha256"):
                value = block.get(key)
                if isinstance(value, str) and value:
                    release_manifest_digest = value.removeprefix("sha256:")
                    break
            if release_manifest_digest:
                break
    release_id = health.get("release_id")
    return release_manifest_digest, str(release_id) if release_id is not None else None


def check_health_identity(health: dict[str, Any], profile: dict[str, Any]) -> None:
    workers = health.get("workers")
    if not isinstance(workers, dict):
        return
    worker_id = profile.get("worker_id")
    if not worker_id or worker_id not in workers:
        return
    worker = workers.get(worker_id)
    if not isinstance(worker, dict):
        return
    if worker.get("healthy") is False:
        raise QualificationError(f"worker {worker_id} is not healthy in strict health response")
    if worker.get("model_id") not in (None, profile.get("model_id")):
        raise QualificationError(
            f"health model_id for {worker_id} is {worker.get('model_id')!r}, expected {profile.get('model_id')!r}"
        )
    if worker.get("artifact_digest") not in (None, profile.get("artifact_digest")):
        raise QualificationError(
            f"health artifact_digest for {worker_id} is {worker.get('artifact_digest')!r}, "
            f"expected {profile.get('artifact_digest')!r}"
        )


def observe_identity(
    client: httpx.Client,
    headers: dict[str, str],
    model: str,
    profile: dict[str, Any],
    *,
    include_health: bool = True,
) -> dict[str, Any]:
    models_payload = fetch_models(client, headers)
    entry = target_serving_entry(models_payload, model)
    health = fetch_health(client, headers) if include_health else None
    serving = check_identity(entry, profile)
    if health is not None:
        check_health_identity(health, profile)
    health_digest, gateway_release_id = _health_release_info(health or {})
    local_spec_digest, local_release_digest = _local_spec_identity()
    return {
        "alias": model,
        "entry": entry,
        "serving": serving,
        "health": health,
        "spec_digest": local_spec_digest,
        "release_manifest_digest": health_digest or local_release_digest,
        "gateway_release_id": gateway_release_id,
    }


def assert_identity_stable(before: dict[str, Any], after: dict[str, Any]) -> None:
    if after["serving"] != before["serving"]:
        raise QualificationError("serving identity changed during the capacity sweep; artifact discarded")
    if before.get("health") is None or after.get("health") is None:
        return
    if (
        before.get("release_manifest_digest") is not None
        and after.get("release_manifest_digest") is not None
        and after["release_manifest_digest"] != before["release_manifest_digest"]
    ):
        raise QualificationError("active release manifest digest changed during the sweep; artifact discarded")
    if (
        before.get("gateway_release_id") is not None
        and after.get("gateway_release_id") is not None
        and after["gateway_release_id"] != before["gateway_release_id"]
    ):
        raise QualificationError("gateway release id changed during the sweep; artifact discarded")


# ---------------------------------------------------------------------------- metrics
PROMETHEUS_GTT_TOKENS = (
    "gpu_memory_used_bytes",
    "mem_info_gtt_used",
    "gtt_used_bytes",
    "vram_used_bytes",
)
PROMETHEUS_TEMP_TOKENS = (
    "node_hwmon_temp_celsius",
    "gpu_temperature",
    "temperature_c",
    "temp_celsius",
    "thermal_sensor",
)
SYSFS_SAMPLE_SCRIPT = """
set -eu
for f in /sys/class/drm/card*/device/mem_info_gtt_used; do
  [ -r "$f" ] || continue
  v=$(cat "$f" 2>/dev/null || true)
  [ -n "$v" ] && printf 'gtt %s\\n' "$v"
done
for f in /sys/class/hwmon/hwmon*/temp*_input; do
  [ -r "$f" ] || continue
  v=$(cat "$f" 2>/dev/null || true)
  [ -n "$v" ] && printf 'temp %s\\n' "$v"
done
"""


def parse_prometheus_metrics(text: str) -> dict[str, Any]:
    gtt_values: list[float] = []
    thermal_values: list[float] = []
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        match = PROMETHEUS_SAMPLE.match(line)
        if not match:
            continue
        name = match.group(1).lower()
        try:
            value = float(match.group(2))
        except ValueError:
            continue
        if not math.isfinite(value):
            continue
        if any(token in name for token in PROMETHEUS_GTT_TOKENS):
            gtt_values.append(value)
        if (
            any(token in name for token in PROMETHEUS_TEMP_TOKENS)
            and "severity" not in name
            and "throttle" not in name
            and "limit" not in name
            and "available" not in name
        ):
            thermal_values.append(value)
    return {
        "gtt_bytes": int(max(gtt_values)) if gtt_values else None,
        "thermal_c": max(thermal_values) if thermal_values else None,
    }


def parse_sysfs_sampler_output(text: str) -> dict[str, Any]:
    gtt_values: list[int] = []
    thermal_values: list[float] = []
    for line in text.splitlines():
        kind, _, raw_value = line.strip().partition(" ")
        try:
            value = float(raw_value)
        except ValueError:
            continue
        if not math.isfinite(value):
            continue
        if kind == "gtt" and value >= 0:
            gtt_values.append(int(value))
        elif kind == "temp":
            # hwmon temp*_input is millidegrees Celsius.
            thermal_values.append(value / 1000.0)
    return {
        "gtt_bytes": max(gtt_values) if gtt_values else None,
        "thermal_c": max(thermal_values) if thermal_values else None,
    }


def sample_sysfs_snapshot(ssh_target: str, timeout: float = 15.0) -> dict[str, Any]:
    try:
        result = subprocess.run(
            [
                "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", ssh_target,
                "/bin/sh -s",
            ],
            input=SYSFS_SAMPLE_SCRIPT,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return {"gtt_bytes": None, "thermal_c": None}
    if result.returncode != 0:
        return {"gtt_bytes": None, "thermal_c": None}
    return parse_sysfs_sampler_output(result.stdout)


def make_sysfs_sampler(ssh_target: str | None, base: str):
    if ssh_target == "off":
        return None
    target = ssh_target
    if not target:
        hostname = urlsplit(base).hostname or ""
        if not hostname or hostname.endswith(".invalid") or hostname in {"localhost", "127.0.0.1"}:
            return None
        target = f"{os.environ.get('USER') or 'mike'}@{hostname}"

    def sample() -> dict[str, Any]:
        return sample_sysfs_snapshot(target)

    return sample


def wait_for_thermal_headroom(
    client: httpx.Client,
    headers: dict[str, str],
    metrics_url: str | None,
    sysfs_sampler=None,
    *,
    max_c: float | None,
    timeout_seconds: float,
) -> dict[str, Any]:
    """Wait until the sampled GPU temperature is below max_c before starting a cell."""
    if max_c is None or max_c <= 0:
        return {"gtt_bytes": None, "thermal_c": None}
    deadline = time.monotonic() + max(0.0, timeout_seconds)
    while True:
        snapshot = fetch_metrics_snapshot(client, headers, metrics_url, sysfs_sampler)
        temperature = snapshot.get("thermal_c")
        if temperature is None or float(temperature) <= max_c or time.monotonic() >= deadline:
            return snapshot
        time.sleep(min(5.0, max(0.1, deadline - time.monotonic())))


def fetch_metrics_snapshot(
    client: httpx.Client,
    headers: dict[str, str],
    metrics_url: str | None,
    sysfs_sampler=None,
) -> dict[str, Any]:
    result: dict[str, Any] = {"gtt_bytes": None, "thermal_c": None}
    if metrics_url:
        try:
            if metrics_url.startswith(("http://", "https://")):
                with httpx.Client(verify=_ssl_context(), timeout=10.0, follow_redirects=False) as mclient:
                    response = mclient.get(metrics_url, headers={"Authorization": headers["Authorization"]})
            else:
                response = client.get(metrics_url, headers=headers)
            if response.status_code == 200:
                parsed = parse_prometheus_metrics(response.text)
                result.update({k: v for k, v in parsed.items() if v is not None})
        except Exception:  # noqa: BLE001 - defensive blind except is intentional
            pass
    if sysfs_sampler is not None and (result["gtt_bytes"] is None or result["thermal_c"] is None):
        try:
            sampled = sysfs_sampler()
            if isinstance(sampled, dict):
                for key in ("gtt_bytes", "thermal_c"):
                    if result.get(key) is None and sampled.get(key) is not None:
                        result[key] = sampled[key]
        except Exception:  # noqa: BLE001 - defensive blind except is intentional
            pass
    return result


# ---------------------------------------------------------------------------- streaming inference
def build_prompt(context_tokens: int, concurrency: int, variant: int = 0) -> str:
    unit = "Synthetic coding context padding for capacity qualification. "
    # Gateway non-auto prompt estimate is conservative (canonical JSON / 3).
    # Reserve ~2 KiB for message/schema framing so the 131072-token cell fits.
    target_chars = max(256, int(round(context_tokens * 3)) - 2048)
    tail = (
        f"\nCapacity surface cell context_tokens={context_tokens} concurrency={concurrency} "
        f"request={variant}. Summarize the preceding text in one short sentence. "
        'Reply only with a JSON object matching {"status":"ok","summary":"<sentence>"} '
        "and no prose or code fences."
    )
    body_chars = max(64, target_chars - len(tail))
    repeats = (body_chars // len(unit)) + 1
    return (unit * repeats)[:body_chars] + tail


def _parse_json_object(text: str) -> Any:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 2 and lines[-1].strip() == "```":
            stripped = "\n".join(lines[1:-1]).strip()
    return json.loads(stripped)


def _schema_valid(payload: Any) -> bool:
    return CELL_VALIDATOR.is_valid(payload)


def _extract_tool_call_payload(tool_calls: list[dict[str, Any]]) -> Any:
    for call in tool_calls:
        raw = call.get("arguments")
        if not isinstance(raw, str) or not raw.strip():
            continue
        try:
            return _parse_json_object(raw)
        except (ValueError, TypeError):
            continue
    return None


def stream_completion(
    client: httpx.Client,
    headers: dict[str, str],
    model: str,
    prompt: str,
    max_tokens: int,
) -> dict[str, Any]:
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
        "max_tokens": max_tokens,
        # The synthetic structured-output probe measures JSON/grammar integrity,
        # not thinking-token consumption against the 256-token cap.
        "reasoning_effort": "none",
        "stream": True,
        "stream_options": {"include_usage": True},
        "cache": False,
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "loom_capacity_cell",
                "strict": True,
                "schema": CELL_RESPONSE_SCHEMA,
            },
        },
    }
    start = time.monotonic()
    status: int | None = None
    ttft_seconds: float | None = None
    content_parts: list[str] = []
    tool_calls: dict[int, dict[str, str]] = {}
    usage: dict[str, Any] = {}
    timings: dict[str, Any] = {}
    finish_reason: str | None = None
    error: str | None = None
    raw_lines: list[str] = []
    saw_sse_data = False
    request_headers = {**headers, "Accept": "text/event-stream"}
    try:
        with client.stream(
            "POST", "/v1/chat/completions", headers=request_headers, json=body
        ) as response:
            status = response.status_code
            if status != 200:
                try:
                    response.read()
                except Exception:  # noqa: BLE001 - defensive blind except is intentional
                    pass
            else:
                for line in response.iter_lines():
                    line = line.strip()
                    if not line:
                        continue
                    if line.startswith("event:"):
                        if line[6:].strip() == "error":
                            error = "stream_error"
                        continue
                    if not line.startswith("data:"):
                        raw_lines.append(line)
                        continue
                    saw_sse_data = True
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except ValueError:
                        error = "malformed_sse"
                        continue
                    if not isinstance(chunk, dict):
                        error = "malformed_sse"
                        continue
                    if "error" in chunk:
                        error = "stream_error"
                        continue
                    if isinstance(chunk.get("usage"), dict):
                        usage = chunk["usage"]
                    if isinstance(chunk.get("timings"), dict):
                        timings = chunk["timings"]
                    for choice in chunk.get("choices") or []:
                        if not isinstance(choice, dict):
                            continue
                        if "error" in choice:
                            error = "stream_error"
                        if choice.get("finish_reason"):
                            finish_reason = str(choice["finish_reason"])
                        delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
                        content = delta.get("content")
                        if isinstance(content, str) and content:
                            if ttft_seconds is None:
                                ttft_seconds = time.monotonic() - start
                            content_parts.append(content)
                        calls = delta.get("tool_calls")
                        if isinstance(calls, list):
                            for position, call in enumerate(calls):
                                if not isinstance(call, dict):
                                    continue
                                if ttft_seconds is None:
                                    ttft_seconds = time.monotonic() - start
                                index = call.get("index", position)
                                if not isinstance(index, int):
                                    index = position
                                slot = tool_calls.setdefault(index, {"name": "", "arguments": ""})
                                function = call.get("function") if isinstance(call.get("function"), dict) else {}
                                if isinstance(function.get("name"), str):
                                    slot["name"] += function["name"]
                                if isinstance(function.get("arguments"), str):
                                    slot["arguments"] += function["arguments"]
                if not saw_sse_data and raw_lines:
                    # Some test/engine paths may ignore stream=true and return one JSON body.
                    try:
                        chunk = json.loads("\n".join(raw_lines))
                        if isinstance(chunk, dict):
                            if "error" in chunk:
                                error = "stream_error"
                            if isinstance(chunk.get("usage"), dict):
                                usage = chunk["usage"]
                            if isinstance(chunk.get("timings"), dict):
                                timings = chunk["timings"]
                            for choice in chunk.get("choices") or []:
                                if not isinstance(choice, dict):
                                    continue
                                if choice.get("finish_reason"):
                                    finish_reason = str(choice["finish_reason"])
                                message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
                                if isinstance(message.get("content"), str) and message["content"]:
                                    if ttft_seconds is None:
                                        ttft_seconds = time.monotonic() - start
                                    content_parts.append(message["content"])
                                for position, call in enumerate(message.get("tool_calls") or []):
                                    if not isinstance(call, dict):
                                        continue
                                    function = call.get("function") if isinstance(call.get("function"), dict) else {}
                                    index = call.get("index", position)
                                    if not isinstance(index, int):
                                        index = position
                                    slot = tool_calls.setdefault(index, {"name": "", "arguments": ""})
                                    if isinstance(function.get("name"), str):
                                        slot["name"] += function["name"]
                                    if isinstance(function.get("arguments"), str):
                                        slot["arguments"] += function["arguments"]
                    except ValueError:
                        error = error or "malformed_body"
    except Exception as exc:  # transport failures count as failed cell requests  # noqa: BLE001 - defensive blind except is intentional
        error = type(exc).__name__
    elapsed = max(0.0, time.monotonic() - start)
    content_text = "".join(content_parts)
    tool_call_list = [tool_calls[index] for index in sorted(tool_calls)]
    completion_tokens = usage.get("completion_tokens")
    if not isinstance(completion_tokens, int) or completion_tokens < 0:
        predicted = timings.get("predicted_n")
        if isinstance(predicted, int) and predicted >= 0:
            completion_tokens = predicted
        else:
            estimate_source = content_text or " ".join(call["arguments"] for call in tool_call_list)
            completion_tokens = max(1, len(estimate_source) // 4) if estimate_source else 0
    prompt_tokens = usage.get("prompt_tokens") if isinstance(usage.get("prompt_tokens"), int) else None
    schema_valid = False
    if status == 200 and error is None:
        payload = None
        if content_text.strip():
            try:
                payload = _parse_json_object(content_text)
            except (ValueError, TypeError):
                payload = None
        if payload is None and tool_call_list:
            payload = _extract_tool_call_payload(tool_call_list)
        if payload is not None and _schema_valid(payload):
            schema_valid = True
    decode_seconds = elapsed - (ttft_seconds or 0.0)
    decode_tok_s = (
        completion_tokens / decode_seconds
        if completion_tokens > 0 and decode_seconds > 0
        else (completion_tokens / elapsed if completion_tokens > 0 and elapsed > 0 else 0.0)
    )
    return {
        "status": status,
        "ttft_ms": (ttft_seconds * 1000.0) if ttft_seconds is not None else None,
        "total_ms": elapsed * 1000.0,
        "completion_tokens": int(completion_tokens),
        "prompt_tokens": prompt_tokens,
        "decode_tok_s": decode_tok_s,
        "schema_valid": schema_valid,
        "finish_reason": finish_reason,
        "error": error,
    }


def _percentile(values: list[float], quantile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(math.ceil(quantile * len(ordered))) - 1))
    return ordered[index]


def _default_cell(context_tokens: int, concurrency: int) -> dict[str, Any]:
    return {
        "context_tokens": context_tokens,
        "concurrency": concurrency,
        "status": "NOT_RUN",
        "ttft_p50_ms": None,
        "ttft_p95_ms": None,
        "decode_tok_s": None,
        "aggregate_tok_s": None,
        "peak_gtt_bytes": 0,
        "peak_thermal_c": None,
        "http_statuses": {},
        "schema_validity": 0.0,
        "requests": 0,
        "stream_errors": 0,
        "failure_reason": None,
        "pruned_by": None,
        "skipped": False,
    }


def _evaluate_cell_measurements(cell: dict[str, Any], thresholds: dict[str, Any]) -> tuple[bool, str | None]:
    requests = int(cell.get("requests") or 0)
    statuses = cell.get("http_statuses") if isinstance(cell.get("http_statuses"), dict) else {}
    if requests <= 0:
        return False, "no_requests_completed"
    if int(cell.get("stream_errors") or 0) > 0:
        return False, "stream_error"
    if set(statuses) != {"200"} or int(statuses.get("200", 0)) != requests:
        return False, "http_non_200"
    if float(cell.get("schema_validity") or 0.0) < 1.0:
        return False, "schema_validity_below_1.0"
    ttft_p95 = cell.get("ttft_p95_ms")
    if ttft_p95 is None or float(ttft_p95) > float(thresholds["ttft_p95_ms"]):
        return False, "ttft_p95_threshold_exceeded"
    max_gtt = thresholds.get("max_gtt_bytes")
    if max_gtt is not None and int(cell.get("peak_gtt_bytes") or 0) > int(max_gtt):
        return False, "memory_ceiling_exceeded"
    max_thermal = thresholds.get("max_thermal_c")
    peak_thermal = cell.get("peak_thermal_c")
    if max_thermal is not None and peak_thermal is not None and float(peak_thermal) > float(max_thermal):
        return False, "thermal_ceiling_exceeded"
    return True, None


def _pruned_cell(
    context_tokens: int, concurrency: int, failed_concurrency: int | None, *, skipped: bool
) -> dict[str, Any]:
    cell = _default_cell(context_tokens, concurrency)
    cell["status"] = "UNSUPPORTED_PRUNED"
    cell["skipped"] = skipped
    if failed_concurrency is not None and skipped:
        cell["pruned_by"] = {
            "context_tokens": context_tokens,
            "concurrency": failed_concurrency,
        }
        cell["failure_reason"] = f"pruned_by_failed_cell:{context_tokens}x{failed_concurrency}"
    return cell


def run_cell(
    client: httpx.Client,
    headers: dict[str, str],
    *,
    base_metrics_url: str | None,
    sysfs_sampler=None,
    model: str,
    context_tokens: int,
    concurrency: int,
    max_tokens: int,
    thresholds: dict[str, Any],
) -> dict[str, Any]:
    barrier = threading.Barrier(concurrency, timeout=60.0)

    def one(variant: int) -> dict[str, Any]:
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            return {"status": None, "ttft_ms": None, "decode_tok_s": 0.0, "completion_tokens": 0,
                    "schema_valid": False, "error": "barrier_error"}
        prompt = build_prompt(context_tokens, concurrency, variant)
        return stream_completion(client, headers, model, prompt, max_tokens)

    metrics_before = fetch_metrics_snapshot(client, headers, base_metrics_url, sysfs_sampler)
    samples: list[dict[str, Any]] = [metrics_before]
    monitor_stop = threading.Event()

    def monitor() -> None:
        while not monitor_stop.wait(2.0):
            snapshot = fetch_metrics_snapshot(client, headers, base_metrics_url, sysfs_sampler)
            if snapshot.get("gtt_bytes") is not None or snapshot.get("thermal_c") is not None:
                samples.append(snapshot)

    monitor_thread = threading.Thread(target=monitor, daemon=True, name="metric-monitor")
    monitor_thread.start()
    started = time.monotonic()
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
            futures = [pool.submit(one, index) for index in range(concurrency)]
            results = [future.result() for future in futures]
        wall_seconds = max(0.0, time.monotonic() - started)
        metrics_after = fetch_metrics_snapshot(client, headers, base_metrics_url, sysfs_sampler)
        samples.append(metrics_after)
    finally:
        monitor_stop.set()
        monitor_thread.join(timeout=5.0)

    statuses = Counter(
        str(result.get("status")) if isinstance(result.get("status"), int) else "error"
        for result in results
    )
    ttfts = [float(r["ttft_ms"]) for r in results if r.get("ttft_ms") is not None]
    decode_samples = [
        float(r["decode_tok_s"]) for r in results
        if isinstance(r.get("decode_tok_s"), (int, float)) and r["decode_tok_s"] > 0
    ]
    completion_total = sum(int(r.get("completion_tokens") or 0) for r in results)
    schema_valid_count = sum(1 for r in results if r.get("schema_valid") is True)
    stream_errors = sum(1 for r in results if r.get("error"))

    gtt_samples = [
        int(sample["gtt_bytes"]) for sample in samples
        if sample.get("gtt_bytes") is not None
    ]
    thermal_samples = [
        float(sample["thermal_c"]) for sample in samples
        if sample.get("thermal_c") is not None
    ]
    cell = _default_cell(context_tokens, concurrency)
    cell.update({
        "ttft_p50_ms": round(_percentile(ttfts, 0.50), 3) if ttfts else None,
        "ttft_p95_ms": round(_percentile(ttfts, 0.95), 3) if ttfts else None,
        "decode_tok_s": round(statistics.median(decode_samples), 3) if decode_samples else None,
        "aggregate_tok_s": round(completion_total / wall_seconds, 3) if wall_seconds > 0 else 0.0,
        "peak_gtt_bytes": max(gtt_samples) if gtt_samples else 0,
        "peak_thermal_c": round(max(thermal_samples), 3) if thermal_samples else None,
        "http_statuses": dict(sorted(statuses.items())),
        "schema_validity": round(schema_valid_count / len(results), 6) if results else 0.0,
        "requests": len(results),
        "stream_errors": stream_errors,
    })
    passed, failure_reason = _evaluate_cell_measurements(cell, thresholds)
    if passed:
        cell["status"] = "SUPPORTED"
        cell["failure_reason"] = None
    else:
        cell["status"] = "UNSUPPORTED_PRUNED"
        cell["failure_reason"] = failure_reason
    return cell


# ---------------------------------------------------------------------------- envelope / artifacts
def derive_qualified_envelope(
    grid: dict[int, list[int]],
    cells: list[dict[str, Any]],
    *,
    kv_bytes_per_token_fallback: int = DEFAULT_KV_BYTES_PER_TOKEN,
) -> dict[str, dict[str, int]]:
    by_context: dict[int, list[dict[str, Any]]] = {}
    for cell in cells:
        by_context.setdefault(int(cell["context_tokens"]), []).append(cell)
    contexts = sorted(set(grid.keys()) | set(by_context.keys()))
    envelope: dict[str, dict[str, int]] = {}
    for context_tokens in contexts:
        tier = sorted(by_context.get(context_tokens, []), key=lambda item: int(item["concurrency"]))
        supported = [cell for cell in tier if cell.get("status") == "SUPPORTED"]
        max_concurrency = max((int(cell["concurrency"]) for cell in supported), default=0)
        peak_values = [int(cell.get("peak_gtt_bytes") or 0) for cell in supported]
        peak_gtt = max(peak_values, default=0)
        if max_concurrency > 0 and peak_gtt > 0:
            kv_bytes_per_token = max(
                1, int(round(peak_gtt / (context_tokens * max_concurrency)))
            )
        else:
            kv_bytes_per_token = int(kv_bytes_per_token_fallback or 0)
        envelope[str(context_tokens)] = {
            "max_qualified_concurrency": max_concurrency,
            "kv_bytes_per_token": kv_bytes_per_token,
        }
    return envelope


def _metrics_peak_gtt_for_fallback(cells: list[dict[str, Any]]) -> int | None:
    values = [int(cell.get("peak_gtt_bytes") or 0) for cell in cells if int(cell.get("peak_gtt_bytes") or 0) > 0]
    return max(values) if values else None


def _write_output(path: str | None, artifact: dict[str, Any]) -> Path | None:
    rendered = json.dumps(artifact, indent=2, sort_keys=True) + "\n"
    if path is None:
        sys.stdout.write(rendered)
        return None
    target = Path(path)
    if target.exists() and target.is_dir():
        target = target / "loom-capacity-surface.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(rendered, encoding="utf-8")
    return target


def _thresholds_from_args(args: argparse.Namespace, *, base: dict[str, Any] | None = None) -> dict[str, Any]:
    base = base or {}

    def pick(name: str, default: Any) -> Any:
        value = getattr(args, name, None)
        if value is not None:
            return value
        return base.get(name, default)

    thresholds: dict[str, Any] = {
        "max_tokens": int(pick("max_tokens", DEFAULT_MAX_TOKENS)),
        "ttft_p95_ms": float(
            pick("ttft_p95_threshold_ms", base.get("ttft_p95_ms", DEFAULT_TTFT_P95_MS))
        ),
        "max_gtt_bytes": pick("max_gtt_bytes", base.get("max_gtt_bytes", DEFAULT_MAX_GTT_BYTES)),
        "max_thermal_c": pick("max_thermal_c", base.get("max_thermal_c", DEFAULT_MAX_THERMAL_C)),
        "schema_validity_required": 1.0,
    }
    if thresholds["max_gtt_bytes"] is not None:
        thresholds["max_gtt_bytes"] = int(thresholds["max_gtt_bytes"])
    if thresholds["max_thermal_c"] is not None:
        thresholds["max_thermal_c"] = float(thresholds["max_thermal_c"])
    return thresholds


# ---------------------------------------------------------------------------- commands
def run(args: argparse.Namespace) -> int:
    profile = load_profile(args.profile)
    grid = load_grid(args.grid_json)
    token = read_token(args.token_file)
    headers = _headers(token)
    thresholds = _thresholds_from_args(args)
    kv_fallback = int(args.kv_bytes_per_token)
    measured_at = _format_iso(_utcnow())
    sysfs_sampler = make_sysfs_sampler(getattr(args, "sysfs_ssh", None), args.base)

    client = _build_client(args.base, args.request_timeout)
    try:
        before = observe_identity(client, headers, args.model, profile, include_health=True)
        artifact: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "profile_identity": profile,
            "spec_digest": before["spec_digest"],
            "release_manifest_digest": (
                before["release_manifest_digest"]
                if before["release_manifest_digest"] is None
                or HEX64.fullmatch(str(before["release_manifest_digest"]))
                else None
            ),
            "gateway_release_id": before["gateway_release_id"],
            "alias": args.model,
            "measured_at": measured_at,
            "recommended_valid_until": _recommended_valid_until(measured_at),
            "validity_days": VALIDITY_DAYS,
            "dry_run": bool(args.dry_run),
            "metrics_enabled": bool(args.metrics_url or sysfs_sampler is not None),
            "thresholds": thresholds,
            "grid": {str(context): list(concurrencies) for context, concurrencies in grid.items()},
            "cells": [],
            "qualified_envelope": {},
        }
        cells: list[dict[str, Any]] = []
        if args.dry_run:
            for context_tokens in sorted(grid):
                for concurrency in sorted(grid[context_tokens]):
                    cell = _default_cell(context_tokens, concurrency)
                    cell["status"] = "NOT_RUN"
                    cells.append(cell)
            artifact["cells"] = cells
            artifact["qualified_envelope"] = derive_qualified_envelope(
                grid, cells, kv_bytes_per_token_fallback=kv_fallback
            )
        else:
            for context_tokens in sorted(grid):
                failed_concurrency: int | None = None
                for concurrency in sorted(grid[context_tokens]):
                    if failed_concurrency is not None:
                        cells.append(
                            _pruned_cell(context_tokens, concurrency, failed_concurrency, skipped=True)
                        )
                        continue
                    wait_for_thermal_headroom(
                        client,
                        headers,
                        args.metrics_url,
                        sysfs_sampler,
                        max_c=getattr(args, "cooldown_max_c", DEFAULT_COOLDOWN_MAX_C),
                        timeout_seconds=getattr(args, "cooldown_timeout_seconds", DEFAULT_COOLDOWN_TIMEOUT_SECONDS),
                    )
                    cell = run_cell(
                        client,
                        headers,
                        base_metrics_url=args.metrics_url,
                        sysfs_sampler=sysfs_sampler,
                        model=args.model,
                        context_tokens=context_tokens,
                        concurrency=concurrency,
                        max_tokens=int(args.max_tokens),
                        thresholds=thresholds,
                    )
                    cells.append(cell)
                    if cell["status"] != "SUPPORTED":
                        failed_concurrency = concurrency
                        continue
                    # Mid-run identity drift guard: /v1/models must still resolve to the same profile.
                    drift = observe_identity(
                        client, headers, args.model, profile, include_health=False
                    )
                    assert_identity_stable(before, drift)
            after = observe_identity(client, headers, args.model, profile, include_health=True)
            assert_identity_stable(before, after)
            artifact["cells"] = cells
            artifact["qualified_envelope"] = derive_qualified_envelope(
                grid, cells, kv_bytes_per_token_fallback=kv_fallback
            )
    finally:
        client.close()

    output_path = _write_output(args.out, artifact)
    if output_path is not None:
        print(f"CAPACITY_SURFACE {output_path}")
    return 0


def rescore(args: argparse.Namespace) -> int:
    try:
        raw = json.loads(Path(args.artifact).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise QualificationError(f"cannot read raw capacity artifact {args.artifact}: {exc}") from exc
    if not isinstance(raw, dict):
        raise QualificationError("raw capacity artifact must be a JSON object")
    raw_cells = raw.get("cells")
    if not isinstance(raw_cells, list) or not raw_cells:
        raise QualificationError("raw capacity artifact has no cells[]")
    try:
        measured_at = str(raw["measured_at"])
        measured_dt = _parse_iso(measured_at)
    except (KeyError, ValueError) as exc:
        raise QualificationError("raw capacity artifact has no valid measured_at") from exc
    raw_thresholds = raw.get("thresholds") if isinstance(raw.get("thresholds"), dict) else {}
    thresholds = _thresholds_from_args(args, base=raw_thresholds)
    raw_grid = raw.get("grid")
    if isinstance(raw_grid, dict) and raw_grid:
        grid = {
            int(str(context)): sorted(int(value) for value in values)
            for context, values in raw_grid.items()
            if isinstance(values, list)
        }
    else:
        grid = {}
        for cell in raw_cells:
            grid.setdefault(int(cell["context_tokens"]), set()).add(int(cell["concurrency"]))
        grid = {context: sorted(values) for context, values in sorted(grid.items())}
    kv_fallback = int(
        args.kv_bytes_per_token
        if getattr(args, "kv_bytes_per_token", None) is not None
        else DEFAULT_KV_BYTES_PER_TOKEN
    )

    grouped: dict[int, list[dict[str, Any]]] = {}
    for raw_cell in raw_cells:
        if not isinstance(raw_cell, dict):
            raise QualificationError("each cell must be a JSON object")
        normalized = _default_cell(int(raw_cell.get("context_tokens", 0)), int(raw_cell.get("concurrency", 0)))
        for key in normalized:
            if key in raw_cell:
                normalized[key] = raw_cell[key]
        normalized["context_tokens"] = int(normalized["context_tokens"])
        normalized["concurrency"] = int(normalized["concurrency"])
        normalized["peak_gtt_bytes"] = int(normalized.get("peak_gtt_bytes") or 0)
        if "requests" in raw_cell:
            normalized["requests"] = int(raw_cell.get("requests") or 0)
        else:
            normalized["requests"] = int(normalized["concurrency"])
        if "http_statuses" not in raw_cell or not isinstance(raw_cell.get("http_statuses"), dict):
            normalized["http_statuses"] = {"200": normalized["requests"]} if normalized["requests"] else {}
        if "schema_validity" in raw_cell:
            normalized["schema_validity"] = float(raw_cell.get("schema_validity") or 0.0)
        else:
            normalized["schema_validity"] = 1.0
        normalized["stream_errors"] = int(normalized.get("stream_errors") or 0)
        grouped.setdefault(normalized["context_tokens"], []).append(normalized)

    rescored_cells: list[dict[str, Any]] = []
    for context_tokens in sorted(set(grid.keys()) | set(grouped.keys())):
        tier = sorted(grouped.get(context_tokens, []), key=lambda item: item["concurrency"])
        failed_concurrency: int | None = None
        for cell in tier:
            if failed_concurrency is not None:
                pruned = _pruned_cell(
                    context_tokens, int(cell["concurrency"]), failed_concurrency, skipped=True
                )
                rescored_cells.append(pruned)
                continue
            passed, reason = _evaluate_cell_measurements(cell, thresholds)
            cell["status"] = "SUPPORTED" if passed else "UNSUPPORTED_PRUNED"
            cell["failure_reason"] = None if passed else reason
            cell["pruned_by"] = None
            cell["skipped"] = False
            rescored_cells.append(cell)
            if not passed:
                failed_concurrency = int(cell["concurrency"])

    artifact = {
        "schema_version": str(raw.get("schema_version") or SCHEMA_VERSION),
        "profile_identity": raw.get("profile_identity") if isinstance(raw.get("profile_identity"), dict) else {},
        "spec_digest": raw.get("spec_digest") or ("0" * 64),
        "release_manifest_digest": raw.get("release_manifest_digest"),
        "gateway_release_id": raw.get("gateway_release_id"),
        "alias": raw.get("alias"),
        "measured_at": measured_at,
        "recommended_valid_until": _format_iso(measured_dt + timedelta(days=VALIDITY_DAYS)),
        "validity_days": VALIDITY_DAYS,
        "dry_run": bool(raw.get("dry_run", False)),
        "metrics_enabled": bool(raw.get("metrics_enabled", False)),
        "thresholds": thresholds,
        "grid": {str(context): list(concurrencies) for context, concurrencies in sorted(grid.items())},
        "cells": rescored_cells,
        "qualified_envelope": derive_qualified_envelope(
            grid, rescored_cells, kv_bytes_per_token_fallback=kv_fallback
        ),
    }
    try:
        jsonschema.Draft202012Validator(
            json.loads(
                (REPO / "schemas/loom-capacity-surface.schema.json").read_text(encoding="utf-8")
            )
        ).validate(artifact)
    except Exception as exc:
        raise QualificationError(f"rescored artifact does not conform to loom-capacity-surface schema: {exc}") from exc
    output_path = _write_output(args.out, artifact)
    if output_path is not None:
        print(f"CAPACITY_SURFACE {output_path}")
    return 0


def _add_run_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--token-file", required=True)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--out", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--grid-json", default=None)
    parser.add_argument(
        "--metrics-url",
        default=None,
        help=(
            "Optional Prometheus text endpoint for host DRM GTT (mem_info_gtt_used) and thermal samples. "
            "These are exposed on node_exporter (:9100/metrics), scraped or tunneled from the controller "
            "(for example ssh -L 9106:127.0.0.1:9100 ... then --metrics-url http://127.0.0.1:9106/metrics), "
            "not on the gateway :8443/metrics endpoint."
        ),
    )
    parser.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS)
    parser.add_argument(
        "--ttft-p95-threshold-ms", "--ttft-p95-ms",
        dest="ttft_p95_threshold_ms", type=float, default=None,
    )
    parser.add_argument("--max-gtt-bytes", type=int, default=None)
    parser.add_argument("--max-thermal-c", type=float, default=None)
    parser.add_argument(
        "--sysfs-ssh",
        default=None,
        help=(
            "Optional SSH target (user@host) for lightweight sysfs GTT/thermal sampling "
            "from /sys/class/drm/card*/device/mem_info_gtt_used and hwmon temp*_input. "
            "Defaults to USER@<gateway host> for real gateway bases; pass 'off' to disable."
        ),
    )
    parser.add_argument("--kv-bytes-per-token", type=int, default=DEFAULT_KV_BYTES_PER_TOKEN)
    parser.add_argument(
        "--cooldown-max-c", type=float, default=DEFAULT_COOLDOWN_MAX_C,
        help="Wait for sampled GPU temperature to fall to this ceiling before each cell (0 disables).",
    )
    parser.add_argument(
        "--cooldown-timeout-seconds", type=float, default=DEFAULT_COOLDOWN_TIMEOUT_SECONDS,
    )
    parser.add_argument("--request-timeout", type=float, default=DEFAULT_REQUEST_TIMEOUT)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command")
    run_parser = sub.add_parser("run", help="run the 2D capacity-surface sweep")
    _add_run_args(run_parser)
    run_parser.set_defaults(func=run)
    rescore_parser = sub.add_parser("rescore", help="offline deterministic re-evaluation of a raw run artifact")
    rescore_parser.add_argument("artifact")
    rescore_parser.add_argument("--out", default=None)
    rescore_parser.add_argument(
        "--ttft-p95-threshold-ms", "--ttft-p95-ms",
        dest="ttft_p95_threshold_ms", type=float, default=None,
    )
    rescore_parser.add_argument("--max-gtt-bytes", type=int, default=None)
    rescore_parser.add_argument("--max-thermal-c", type=float, default=None)
    rescore_parser.add_argument("--kv-bytes-per-token", type=int, default=None)
    rescore_parser.set_defaults(func=rescore)
    return parser


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] not in {"run", "rescore"}:
        raw_argv = ["run", *raw_argv]
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    if not getattr(args, "command", None):
        parser.error("a command is required")
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
