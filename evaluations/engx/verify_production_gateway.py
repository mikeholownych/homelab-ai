"""Controller-only authenticated TLS production verification; secrets on stdin."""
import json
import hashlib
import ssl
import sys
import urllib.request


def unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate gateway response field")
    return fields


def main():
    inputs = json.load(sys.stdin)
    appliance = inputs.get("appliance")
    if not isinstance(appliance, dict) or appliance.get("appliance_verified") is not True:
        raise AssertionError("missing successful appliance verification")
    context = ssl.create_default_context(cafile=inputs["ca"])

    def request(path, key, body=None):
        req = urllib.request.Request(inputs["base"] + path,
            json.dumps(body).encode() if body is not None else None,
            {"Authorization": "Bearer " + key, "Content-Type": "application/json",
             "Cache-Control": "no-store", "X-AIHost-Cache": "bypass", "X-AIHost-Reasoning": "off"})
        with urllib.request.urlopen(req, context=context, timeout=120) as response:
            return json.load(response, object_pairs_hook=unique_fields)
    models = request("/v1/models", inputs["operator"])["data"]
    ids = [model["id"] for model in models]
    if any(model.startswith("candidate/") for model in ids):
        raise AssertionError("candidate model still advertised")
    workers = request("/admin/workers", inputs["admin"])["workers"]
    inventory = inputs["workers"]
    if set(workers) != set(inventory):
        raise AssertionError("gateway worker set mismatch")
    active = {}
    for worker_id, detail in workers.items():
        drain = detail.get("drain") if isinstance(detail, dict) else None
        if (not isinstance(drain, dict) or detail.get("registered") is not True
                or drain.get("state") != "active" or drain.get("since", False) is not None
                or type(drain.get("inflight")) is not int or drain["inflight"] < 0):
            raise AssertionError(f"invalid registration or drain status for {worker_id}")
        worker = inventory[worker_id]
        expected_state = "stopped" if worker["stopped"] else None
        if detail.get("expected_state") != expected_state:
            raise AssertionError(f"unexpected worker state for {worker_id}")
        expected_reason = "operator_stopped" if worker["stopped"] else None
        if "blocked_reason" not in detail or detail["blocked_reason"] != expected_reason:
            raise AssertionError(f"unexpected admission status for {worker_id}")
        if not worker["stopped"]:
            active[worker_id] = worker

    replaced = active[inputs["replaced"]]
    if not {"engineering/lead", "engineering/deep"}.issubset(inputs["probe_pools"]):
        raise AssertionError("missing production alias")
    probes = {}
    for alias, pool in inputs["probe_pools"].items():
        models_in_pool = {w["model"] for w in active.values() if w["pool"] == pool}
        if len(models_in_pool) != 1:
            raise AssertionError(f"ambiguous or missing production model for {alias}")
        probes[alias] = models_in_pool.pop()
    probes[replaced["model"]] = replaced["model"]
    completions = []
    probe_id = inputs["probe_id"]
    for model, expected in probes.items():
        if model not in ids:
            raise AssertionError(f"missing production model {model}")
        payload = {
            "model": model, "cache": False, "messages": [
                {"role": "system", "content": "This is an automated service health check. Respond with only the single word READY."},
                {"role": "user", "content": "Health check request " + probe_id + ". Respond with only READY."}],
            "temperature": 0, "max_tokens": 128, "reasoning_effort": "none"}
        response = request("/v1/chat/completions", inputs["qualification"], payload)
        choices = response.get("choices")
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise RuntimeError("expected a single choice from the production gateway")
        choice = choices[0]
        content = choice["message"].get("content") or ""
        evidence = {"model": model, "observed_model": response.get("model"),
            "finish_reason": choice.get("finish_reason"),
            "content_chars": len(content), "content_sha256": hashlib.sha256(content.encode()).hexdigest(),
            "reasoning_chars": len(choice["message"].get("reasoning_content") or ""),
            "request_sha256": hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest(),
            "passed": response.get("model") == expected and content.strip() == "READY" and choice.get("finish_reason") == "stop"}
        if not evidence["passed"]:
            raise RuntimeError(json.dumps(evidence, sort_keys=True))
        completions.append(evidence)
    print(json.dumps({**appliance, "gateway_workers": workers, "replaced_model": replaced["model"],
                      "probe_id": probe_id, "completions": completions,
                      "tls_verified": True, "production_verified": True}))


if __name__ == "__main__":
    main()
