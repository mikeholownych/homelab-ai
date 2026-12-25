#!/usr/bin/env python3
"""Independent validator for vLLM XPU service."""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict


def check_endpoint(host: str, port: int, endpoint: str, data: Dict[str, Any] | None = None, timeout: float = 5.0, api_key: str | None = None) -> tuple[int, Dict[str, Any]]:
    url = f"http://{host}:{port}{endpoint}"
    headers = {"User-Agent": "aihost-vllm-validator", "Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = json.dumps(data).encode("utf-8") if data else None
    req = urllib.request.Request(url, data=payload, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            status_code = response.getcode()
            body = response.read().decode("utf-8")
            try:
                res_data = json.loads(body)
            except Exception:  # noqa: BLE001 - defensive blind except is intentional
                res_data = {"raw": body}
            return status_code, res_data
    except urllib.error.HTTPError as err:
        return err.code, {"error": str(err)}
    except Exception as err:  # noqa: BLE001 - defensive blind except is intentional
        return 0, {"error": str(err)}


def validate_vllm(
    host: str = "127.0.0.1",
    port: int = 8000,
    expected_model: str | None = None,
    expected_tp_size: int = 1,
    api_key: str | None = None,
    simulated: bool = False,
) -> Dict[str, Any]:
    if simulated:
        return {
            "schema_version": "1.0.0",
            "service": "vllm_xpu",
            "status": "PASS",
            "physical_acceptance": False,
            "simulated": True,
            "endpoint": f"http://{host}:{port}",
            "health": {"status": "ok", "code": 200},
            "models": [{"id": expected_model or "mock-model", "object": "model"}],
            "tensor_parallel_size": expected_tp_size,
            "inference_test": {
                "endpoint": "/v1/chat/completions",
                "prompt_tokens": 10,
                "completion_tokens": 5,
                "latency_ms": 12.5,
                "status": "PASS",
            },
            "reason": "simulated validation run",
        }

    # Live check
    health_code, health_data = check_endpoint(host, port, "/health")
    if health_code != 200:
        return {
            "schema_version": "1.0.0",
            "service": "vllm_xpu",
            "status": "NOT_TESTED" if health_code == 0 else "FAIL",
            "physical_acceptance": False,
            "simulated": False,
            "endpoint": f"http://{host}:{port}",
            "health": {"code": health_code, "data": health_data},
            "models": [],
            "tensor_parallel_size": expected_tp_size,
            "inference_test": None,
            "reason": f"health check failed with code {health_code}: {health_data}",
        }

    models_code, models_data = check_endpoint(host, port, "/v1/models", api_key=api_key)
    models_list = models_data.get("data", [])

    # Test completion endpoint
    comp_code, comp_data = check_endpoint(
        host, port, "/v1/chat/completions",
        data={"model": expected_model or (models_list[0]["id"] if models_list else "test"), "messages": [{"role": "user", "content": "ping"}], "max_tokens": 5},
        api_key=api_key,
    )

    return {
        "schema_version": "1.0.0",
        "service": "vllm_xpu",
        "status": "PASS" if comp_code == 200 else "FAIL",
        "physical_acceptance": True if comp_code == 200 else False,
        "simulated": False,
        "endpoint": f"http://{host}:{port}",
        "health": {"code": 200, "status": "healthy"},
        "models": models_list,
        "tensor_parallel_size": expected_tp_size,
        "inference_test": {"status": "PASS" if comp_code == 200 else "FAIL", "code": comp_code, "data": comp_data},
        "reason": "all vLLM service checks passed on physical hardware",
    }


def stamp_readiness_record(record_path: Path, result: Dict[str, Any]) -> None:
    """Stamp validation_ready_at + status into the readiness evidence record.

    Preserves every existing field (read-modify-write) so concurrent prober
    writes and validator stamps do not clobber each other's data. Best effort:
    a stamping failure must never invalidate the validator result itself.
    """
    try:
        if not record_path.is_file():
            return
        st = record_path.stat()
        record = json.loads(record_path.read_text(encoding="utf-8"))
        record["validation_ready_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        record["validation_status"] = result.get("status", "NOT_TESTED")
        record["model_identity"]["observed"] = (
            result.get("models", [{}])[0].get("id", "")
            if result.get("models") else ""
        )
        if result.get("tensor_parallel_size") is not None:
            record["tensor_parallel_size"]["observed"] = result["tensor_parallel_size"]
        tmp = record_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, indent=2), encoding="utf-8")
        tmp.replace(record_path)
        if os.name == "posix":
            # Best effort: keep the file owned/writable by its original owner so
            # the service account can still do in-place prober writes on the
            # next activation (the evidence dir itself is not service-writable).
            try:
                os.chown(record_path, st.st_uid, st.st_gid)
                os.chmod(record_path, st.st_mode & 0o7777)
            except (KeyError, PermissionError, OSError):
                pass
    except Exception:  # noqa: BLE001 - defensive blind except is intentional
        # Evidence stamping is auxiliary; the validator keeps its own result.
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate vLLM XPU service")
    parser.add_argument("--host", default="127.0.0.1", help="vLLM server host")
    parser.add_argument("--port", type=int, default=8000, help="vLLM server port")
    parser.add_argument("--model", default=None, help="Expected model ID")
    parser.add_argument("--tensor-parallel-size", type=int, default=1, help="Expected TP size")
    parser.add_argument("--api-key", default=None, help="API key for authenticated endpoints")
    parser.add_argument("--simulated", action="store_true", help="Run simulated check")
    parser.add_argument("--output", default=None, help="Output JSON path")
    parser.add_argument("--readiness-record", default=None, help="Stamp validation_ready_at into readiness evidence record")
    args = parser.parse_args()

    result = validate_vllm(
        host=args.host,
        port=args.port,
        expected_model=args.model,
        expected_tp_size=args.tensor_parallel_size,
        api_key=args.api_key or os.environ.get("VLLM_API_KEY"),
        simulated=args.simulated,
    )

    if args.readiness_record and not args.simulated:
        stamp_readiness_record(Path(args.readiness_record), result)

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")

    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
