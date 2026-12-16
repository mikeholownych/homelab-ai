#!/usr/bin/env python3
"""Independent validator for llama.cpp SYCL fallback service."""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import urllib.error
import urllib.request
from http.client import HTTPException
from pathlib import Path
from typing import Any, Dict, NoReturn


def _reject_constant(_value: str) -> NoReturn:
    raise ValueError("nonstandard JSON constant")


def _finite_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("nonfinite JSON number")
    return number


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON member")
    return obj


def validate_llama(
    host: str = "127.0.0.1",
    port: int = 8080,
    git_commit: str = "unknown",
    dual_gpu: bool = False,
    api_key: str | None = None,
    simulated: bool = False,
    model: str = "fallback.gguf",
) -> Dict[str, Any]:
    endpoint = f"http://{host}:{port}"
    result: Dict[str, Any] = {
        "schema_version": "1.0.0",
        "service": "llama_cpp_sycl",
        "git_commit": "unknown",
        "requested_commit": git_commit,
        "status": "NOT_TESTED",
        "physical_acceptance": False,
        "simulated": simulated,
        "dual_gpu_requested": dual_gpu,
        "dual_gpu_tested": False,
        "dual_gpu_supported": False,
        "endpoint": endpoint,
        "expected_model": model,
        "scope": "service_readiness",
    }
    if simulated:
        return {**result, "status": "PASS", "reason": "simulated validation run"}

    headers = {"User-Agent": "aihost-llama-validator", "Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    def fetch(path: str, payload: dict | None = None) -> dict:
        data = json.dumps(payload).encode() if payload else None
        request = urllib.request.Request(endpoint + path, data=data, headers=headers)
        with urllib.request.urlopen(request, timeout=15 if data else 5) as response:
            if response.getcode() != 200:
                raise ValueError
            limit = 1 << 20
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise ValueError
            length = response.headers.get("Content-Length")
            if length is not None and (not length.isdecimal() or int(length) != len(raw)):
                raise ValueError
            body = json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant,
                              parse_float=_finite_float)
            if not isinstance(body, dict) or "error" in body:
                raise ValueError
            return body

    stage = "health"
    try:
        if fetch("/health").get("status") != "ok":
            raise ValueError
        stage = "model discovery"
        models = fetch("/v1/models").get("data")
        if not model or not isinstance(models, list) or not any(
            isinstance(entry, dict) and entry.get("id") == model for entry in models
        ):
            raise ValueError
        stage = "inference"
        reply = fetch("/v1/completions", {"model": model, "prompt": "Say hello", "max_tokens": 8})
        choices = reply.get("choices")
        if reply.get("model") != model or not isinstance(choices, list) or len(choices) != 1:
            raise ValueError
        choice = choices[0]
        if not isinstance(choice, dict) or "error" in choice:
            raise ValueError
        text = choice.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError
    except (ValueError, HTTPException, urllib.error.HTTPError, RecursionError):
        return {**result, "status": "FAIL", "reason": f"invalid {stage} response"}
    except OSError:
        return {**result, "reason": f"server unreachable during {stage}"}
    return {**result, "status": "PASS", "reason": "model inference ready, hardware and build unverified"}


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate llama.cpp SYCL service")
    parser.add_argument("--host", default="127.0.0.1", help="Server host")
    parser.add_argument("--port", type=int, default=8080, help="Server port")
    parser.add_argument("--model", default="fallback.gguf")
    parser.add_argument("--commit", default="unknown", help="Git commit SHA")
    parser.add_argument("--dual-gpu", action="store_true", help="Record requested dual GPU mode")
    parser.add_argument("--api-key", default=None, help="API key for authenticated endpoints")
    parser.add_argument("--simulated", action="store_true", help="Simulated run")
    parser.add_argument("--output", default=None, help="Output JSON path")
    args = parser.parse_args()

    result = validate_llama(
        host=args.host,
        model=args.model,
        port=args.port,
        git_commit=args.commit,
        dual_gpu=args.dual_gpu,
        api_key=args.api_key or os.environ.get("LLAMA_API_KEY"),
        simulated=args.simulated,
    )

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")

    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
