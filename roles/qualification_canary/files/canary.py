#!/usr/bin/python3
"""One bounded, non-retrying completion for each explicitly qualified production route."""
import http.client
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

STATE = Path("/var/lib/aihost-attestations")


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
        return response.status, json.loads(response.read(65536))["choices"][0]["finish_reason"]
    finally:
        connection.close()


def renew(route: dict, directory: Path, now: datetime, request=probe) -> bool:
    if (route.get("status") != "qualified" or route.get("state", "running") != "running"
            or route.get("role", "production") != "production"):
        return False
    try:
        if request(route) != (200, "stop"):
            return False
    except (OSError, http.client.HTTPException, KeyError, IndexError, TypeError, ValueError):
        return False
    entry = {key: route[key] for key in ("worker_id", "model_id", "revision", "artifact_digest",
                                         "runtime_image_digest", "endpoint")}
    entry.update(checked_at=now.isoformat(), valid_until=(now + timedelta(days=14)).isoformat())
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as tmp:
        json.dump(entry, tmp)
        os.fchmod(tmp.fileno(), 0o644)
    os.replace(tmp.name, directory / (route["worker_id"] + ".json"))
    return True


if __name__ == "__main__":
    failed = False
    routes = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "routes.json"
    for worker in json.loads(routes.read_text()):
        passed = renew(worker, STATE, datetime.now(timezone.utc))
        failed |= not passed
        print(worker["worker_id"], "passed" if passed else "failed")
    raise SystemExit(int(failed))
