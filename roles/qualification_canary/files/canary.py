#!/usr/bin/python3
"""One bounded, non-retrying completion for each explicitly qualified production route."""
import http.client
import json
import math
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

STATE = Path("/var/lib/aihost-attestations")


def _unique_fields(pairs: list[tuple[str, object]]) -> dict:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate completion field")
    return fields


def _reject_constant(value: str) -> None:
    raise ValueError("invalid JSON constant")


def _finite_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("nonfinite JSON number")
    return number


def probe(route: dict) -> tuple[int, str | None]:
    target = urlsplit(route["endpoint"])
    if target.scheme == "https":
        connection = http.client.HTTPSConnection(target.hostname, target.port, timeout=30)
    elif target.scheme == "http" and target.hostname == "127.0.0.1":
        connection = http.client.HTTPConnection(target.hostname, target.port, timeout=30)
    else:
        raise ValueError("insecure worker address")
    headers = {"Content-Type": "application/json", "Cache-Control": "no-cache"}
    if route.get("token_file"):
        token = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / route["token_file"]).read_text().strip()
        headers["Authorization"] = "Bearer " + token
    body = {"model": route["model_id"], "messages": [{"role": "user", "content": "Reply only OK."}],
            "stream": False, "max_tokens": 64, "temperature": 0}
    if route.get("remote_gateway_worker_id"):
        body["reasoning_effort"] = "none"
    elif route["engine"] in ("llama.cpp", "strata"):
        body["chat_template_kwargs"] = {"enable_thinking": False}
    try:
        connection.request("POST", "/v1/chat/completions", json.dumps(body), headers)
        response = connection.getresponse()
        if response.status != 200:
            return response.status, None
        raw = response.read(65537)
        if len(raw) > 65536:
            return response.status, None
        length = response.getheader("Content-Length")
        if length is not None and (not length.isdecimal() or int(length) != len(raw)):
            return response.status, None
        doc = json.loads(raw, object_pairs_hook=_unique_fields, parse_constant=_reject_constant,
                         parse_float=_finite_float)
        if not isinstance(doc, dict) or doc.get("error") is not None or doc.get("model") != route["model_id"]:
            return response.status, None
        if route.get("remote_gateway_worker_id") and (
                not route.get("remote_model_id") or response.getheader("X-AIHost-Served-Model") != route["remote_model_id"]):
            return response.status, None
        choices = doc.get("choices")
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            return response.status, None
        message = choices[0].get("message")
        if (choices[0].get("error") is not None or not isinstance(message, dict)
                or message.get("error") is not None or message.get("role") != "assistant"
                or message.get("tool_calls") not in (None, [])
                or message.get("refusal") is not None or message.get("function_call") is not None
                or not isinstance(message.get("content"), str) or message["content"].strip() != "OK"):
            return response.status, None
        return response.status, choices[0].get("finish_reason")
    finally:
        connection.close()


def renew(route: dict, directory: Path, now: datetime, request=probe) -> bool:
    if (route.get("status") != "qualified" or route.get("state", "running") != "running"
            or route.get("role", "production") != "production"):
        return False
    entry = {key: route.get(key) for key in ("worker_id", "model_id", "revision", "artifact_digest",
                                             "runtime_image_digest", "endpoint")}
    if not all(isinstance(value, str) and value.strip() for value in entry.values()):
        return False
    worker_id = entry["worker_id"]
    if worker_id in (".", "..") or Path(worker_id).name != worker_id or not worker_id.isprintable():
        return False
    peer_ids = (route.get("remote_gateway_worker_id"), route.get("remote_model_id"))
    topology = route.get("topology")
    peer = isinstance(topology, str) and (topology == "gateway-peer" or topology.endswith("-gateway-peer"))
    if (peer or peer_ids != (None, None)) and not all(isinstance(value, str) and value.strip() for value in peer_ids):
        return False
    try:
        if request(route) != (200, "stop"):
            return False
    except (OSError, http.client.HTTPException, KeyError, IndexError, TypeError, ValueError, RecursionError):
        return False
    for key in ("remote_gateway_worker_id", "remote_model_id"):
        entry[key] = route.get(key)
    entry.update(checked_at=now.isoformat(), valid_until=(now + timedelta(days=14)).isoformat())
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as tmp:
        json.dump(entry, tmp)
        os.fchmod(tmp.fileno(), 0o644)
    os.replace(tmp.name, directory / (route["worker_id"] + ".json"))
    return True


if __name__ == "__main__":
    failed = False
    routes = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "routes.json"
    workers = json.loads(routes.read_text())
    if not isinstance(workers, list) or not workers:
        raise SystemExit(1)
    for worker in workers:
        passed = renew(worker, STATE, datetime.now(timezone.utc))
        failed |= not passed
        print(worker["worker_id"], "passed" if passed else "failed")
    raise SystemExit(int(failed))
