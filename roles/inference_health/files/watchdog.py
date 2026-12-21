"""Single controller tick. Credentials arrive on stdin, never in argv or state."""
from __future__ import annotations

import http.client
import json
import re
import ssl
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

# Only local workers may be restarted. Never act on a gateway peer.
HOSTS = {
    "ai-5820-01": ("10.0.8.5", {
        "b0-live-ornith15-gpu0": ("aihost-llama-gpu0.service", 0, "engineering/ornith15"),
        "b0-live-strata-deep-worker": ("aihost-strata-worker.service", 1, "engineering/deep"),
    }),
    "ai-ms-s1-max-01": ("10.0.8.6", {
        "ms-s1-hrx-loom-qwen4": ("aihost-hrx-loom.service", 0, "engineering/qwen4-loom"),
    }),
}


def generated(body: dict[str, Any]) -> bool:
    try:
        tokens = body["usage"]["completion_tokens"]
        if type(tokens) is not int or tokens <= 0:
            return False
        choice, = body["choices"]
        message = choice["message"]
        if choice["finish_reason"] == "stop":
            return isinstance(message["content"], str) and bool(message["content"].strip())
        calls = message["tool_calls"]
        return choice["finish_reason"] == "tool_calls" and bool(calls) and all(
            call["type"] == "function" and call["id"] and call["function"]["name"]
            and isinstance(json.loads(call["function"]["arguments"]), dict)
            for call in calls
        )
    except (KeyError, TypeError, ValueError):
        return False


_LABEL = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="(?:[^"\\]|\\["\\n])*"')
_NUMBER = re.compile(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?')


def gauge(text: str, name: str, label: str) -> float:
    """Only a single unambiguous exporter sample may justify recovery."""
    result = None
    prefix = name + "{"
    for line in text.split("\n"):
        if not line.startswith(prefix):
            continue
        fields, separator, value = line[len(prefix):].rpartition("}")
        labels = {match[1]: match[0] for match in _LABEL.finditer(fields)}
        # Reconstruction also detects duplicate keys and malformed separators.
        if not separator or ",".join(labels.values()) != fields:
            return 0.0
        if label not in labels.values():
            continue
        if result is not None or not value.startswith((" ", "\t")):
            return 0.0
        value = value.strip(" \t\r")
        if not _NUMBER.fullmatch(value):
            return 0.0
        result = float(value)
        if not 0 <= result <= sys.float_info.max:
            return 0.0
    return result or 0.0


def pressure(text: str, gpu: int) -> bool:
    label = f'gpu="{gpu}"'
    total = gauge(text, "aihost_gpu_vram_total_bytes", label)
    used = gauge(text, "aihost_gpu_vram_used_bytes", label)
    return total > 0 and 0.98 * total <= used <= total


def idle(record: dict) -> bool:
    count = record.get("inflight")
    return type(count) is int and count == 0


def valid_stamp(value: object) -> bool:
    return type(value) in (int, float) and 0 < value <= sys.float_info.max


# A worker reload (SIGKILL recovery or planned restart) can be unhealthy for several minutes while the
# model loads. At the gateway's 10s probe cadence, 36 failures is six minutes: outlast a cold start
# before the controller watchdog treats the condition as a persistent fault.
UNHEALTHY_RECOVERY_FAILURES = 36


def fault(worker: dict, stalled: float, vram: bool, unavailable: bool) -> bool:
    drain = worker.get("drain", {})
    if drain.get("state") != "active" or not idle(drain):
        return False
    if worker.get("status") == "unhealthy":
        return worker.get("consecutive_failures", 0) >= UNHEALTHY_RECOVERY_FAILURES
    return worker.get("status") == "healthy" and (stalled >= 120 or (vram and unavailable))


def confirm(state: dict, failed: bool, now: float) -> bool:
    """Two recent observations, at most three interventions per hour."""
    age = now - state.get("sample", 0)
    state["sample"] = now if failed else 0
    if failed and 30 <= age <= 300 and now - state.get("restart", 0) >= 1200:
        state.update(sample=0, restart=now)
        return True
    return False


def require_idle(result: dict) -> None:
    if result.get("status") != "drained" or not idle(result):
        raise ValueError("drain did not prove idle")


def observation(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("missing health timestamp")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("health timestamp lacks timezone")
    return stamp


def save(path: Path, state: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(path)


class Gateway:
    def __init__(self, config: dict):
        self.host, self.workers = HOSTS[config["host"]]
        self.context = ssl.create_default_context(cafile=config["ca"])
        self.config = config

    def request(self, path: str, body: dict | None = None, *,
                expected_since: str | None = None) -> tuple[int, Any]:
        workload = path == "/v1/chat/completions"
        credential = self.config["workload" if workload else "admin"].strip()
        headers = {"Authorization": f"Bearer {credential}", "Content-Type": "application/json"}
        if expected_since is not None:
            headers["X-AIHost-Drain-Since"] = expected_since
        conn = http.client.HTTPSConnection(self.host, 8443, context=self.context, timeout=60 if workload else 8)
        try:
            conn.request("POST" if body is not None else "GET", path,
                         None if body is None else json.dumps(body), headers)
            result = conn.getresponse()
            data = result.read(4_194_304).decode()
            if result.status != 200 and not (result.status == 503 and (workload or path == "/health")):
                raise ValueError("gateway request failed")
            return result.status, data if path == "/metrics" else json.loads(data)
        finally:
            conn.close()

    def probe(self, worker: str) -> tuple[int, dict]:
        body = {
            "model": self.workers[worker][2], "cache": False, "max_tokens": 256,
            "messages": [{"role": "user", "content": "Return just the word READY."}],
        }
        # Loom defaults to reasoning, which can exhaust the entire health probe budget.
        if body["model"] == "engineering/qwen4-loom":
            body.update(reasoning_effort="none", temperature=0)
        return self.request("/v1/chat/completions", body)

    def validate(self) -> None:
        for worker in self.workers:
            status, result = self.probe(worker)
            if status != 200 or result.get("model") != self.workers[worker][2] or not generated(result):
                raise ValueError("missing generation")

    def inspect(self, state_path: Path) -> dict:
        health = self.request("/health")[1]["workers"]
        metrics = self.request("/metrics")[1]
        state = json.loads(state_path.read_text()) if state_path.exists() else {}
        for worker, (unit, gpu, _) in self.workers.items():
            view = health.get(worker, {})
            pending = state.get(worker, {}).get("pending")
            if pending:
                drain = view.get("drain") or {}
                if drain.get("state") == "active":
                    del state[worker]["pending"]
                    continue
                if drain.get("state") != "drained" or not valid_stamp(drain.get("since")):
                    continue
                if drain["since"] != pending["since"]:
                    del state[worker]["pending"]
                    continue
                if not idle(drain) or view.get("status") not in ("healthy", "unhealthy"):
                    continue
                if pending.get("waiting_for_idle"):
                    observation(view.get("last_check_timestamp"))
                    selected = {"worker": worker, "unit": unit, "since": pending["since"],
                                "before": view["last_check_timestamp"]}
                    del state[worker]["pending"]
                    save(state_path, state)
                    return selected
                # A slow cold start may outlast the readiness retries. Only resume
                # a drain recorded after systemd confirmed a successful restart.
                if view["status"] == "healthy":
                    self.readmit(pending)
                    del state[worker]["pending"]
                continue
            if view.get("status") not in ("healthy", "unhealthy") or view.get("drain", {}).get("state") != "active":
                continue
            stalled = gauge(metrics, "aihost_engine_stalled_seconds", f'worker_id="{worker}"')
            vram = pressure(self.config["gpu"], gpu)
            unavailable = False
            if vram and idle(view["drain"]) and view["status"] == "healthy":
                status, body = self.probe(worker)
                unavailable = status == 503 and body.get("error", {}).get("code") == "pool_unavailable"
            if confirm(state.setdefault(worker, {}), fault(view, stalled, vram, unavailable), time.time()):
                selected = {"worker": worker, "unit": unit, "before": view["last_check_timestamp"]}
                break
        else:
            selected = {}
        save(state_path, state)
        if selected:
            result = self.request(f"/admin/workers/{worker}/drain", {})[1]
            if result.get("status") != "drained" or result.get("created", True) is not True:
                return {}
            since = result.get("since")
            if "since" in result and not valid_stamp(since):
                return {}
            if since is not None:
                state[worker]["pending"] = dict(selected, since=since, waiting_for_idle=True)
                save(state_path, state)
            proof = self.request("/health")[1]["workers"].get(worker, {})
            drain = proof.get("drain") or {}
            if drain.get("state") != "drained" or not valid_stamp(drain.get("since")):
                return {}
            if since is not None and since != drain["since"]:
                raise ValueError("drain ownership changed")
            # Older gateways expose the ownership stamp only through health.
            if since is None:
                state[worker]["pending"] = dict(selected, since=drain["since"], waiting_for_idle=True)
                save(state_path, state)
            if not idle(result) or not idle(drain):
                return {}
            observation(proof.get("last_check_timestamp"))
            selected.update(since=drain["since"], before=proof["last_check_timestamp"])
            del state[worker]["pending"]
            save(state_path, state)
        return selected

    def readmit(self, selected: dict) -> None:
        worker = selected["worker"]
        view = self.request("/health")[1]["workers"][worker]
        drain = view["drain"]
        if not valid_stamp(drain.get("since")) or drain["since"] != selected["since"]:
            raise ValueError("drain ownership changed")
        if view["status"] != "healthy" or observation(view.get("last_check_timestamp")) <= observation(selected["before"]):
            raise ValueError("await fresh health")
        require_idle({"status": drain["state"], "inflight": drain["inflight"]})
        # Ownership can change between the health read and the gateway write.
        _, result = self.request(f"/admin/workers/{worker}/undrain", {}, expected_since=str(drain["since"]))
        if result["status"] != "active":
            raise ValueError("readmission failed")


def main() -> None:
    config = json.load(sys.stdin)
    gateway = Gateway(config)
    if sys.argv[1] == "validate":
        gateway.validate()
        return
    directory = Path.home() / ".local/state/aihost-watchdog"
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    path = directory / (config["host"] + ".json")
    if sys.argv[1] == "inspect":
        print(json.dumps(gateway.inspect(path)))
    elif sys.argv[1] == "readmit":
        selected = config["selected"]
        state = json.loads(path.read_text())
        record = state[selected["worker"]]
        record["pending"] = selected
        save(path, state)
        gateway.readmit(selected)
        del record["pending"]
        save(path, state)
    else:
        raise ValueError("unknown action")


if __name__ == "__main__":
    main()
