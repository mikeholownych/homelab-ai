"""Exercise the public Responses route without a network or inference worker."""
import json
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from starlette.testclient import TestClient

from orchestrator_gateway.asgi import create_asgi_gateway
from orchestrator_runtime.clients import Client, ClientRegistry, token_digest

URL = "/v1/responses"
MODEL = "engineering/qwen4-loom"
AUTH = {"Authorization": "Bearer fixture"}
CALL = {"id": "call_1", "type": "function", "function": {"name": "lookup", "arguments": "{}"}}


@pytest.fixture
def gateway():
    clients = ClientRegistry([Client("test", token_digest("fixture"), frozenset({"workload"})),
                              Client("other", token_digest("second"), frozenset({"workload"})),
                              Client("ops", token_digest("monitor"), frozenset({"monitoring"}))])

    def complete(body, **kwargs):
        if body.get("stream"):
            kwargs["on_stream_start"]({"id": "chatcmpl-test", "model": MODEL, "worker_id": "peer"})
            for delta in [{"reasoning_content": "plan"}, {"content": "ok"},
                          {"tool_calls": [dict(CALL, index=0, function={"name": "lookup", "arguments": "{"})]},
                          {"tool_calls": [{"index": 0, "function": {"arguments": "}"}}]}]:
                kwargs["on_stream_chunk"]({"choices": [{"delta": delta}]})
        if body.get("model") == "engineering/fast" and body.get("max_tokens") == 512:
            return {"status": "ok", "response": {"choices": [
                {"message": {"content": "ok"}, "finish_reason": "stop"}]}}
        message = {"content": "ok", "reasoning_content": "plan", "tool_calls": [CALL]}
        return {"status": "ok", "response": {"model": MODEL, "choices": [{"message": message,
                "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 5, "completion_tokens": 3}}}

    runtime = SimpleNamespace(metrics=Mock(), complete=Mock(side_effect=complete))
    with TestClient(create_asgi_gateway(runtime, clients=clients)) as client:
        yield client, runtime.complete


def test_response_and_history(gateway):
    client, complete = gateway
    request = {"model": MODEL, "instructions": "help", "input": "start", "max_output_tokens": 32,
               "reasoning": {"effort": "medium"}, "tools": [{"type": "function", "name": "lookup",
               "parameters": {"type": "object"}}], "tool_choice": {"type": "function", "name": "lookup"}}
    r = client.post(URL, headers=AUTH, json=request)
    assert r.status_code == 200
    data = r.json()
    assert data["id"].startswith("resp_") and data["object"] == "response"
    assert data["status"] == "completed" and data["model"] == MODEL
    assert data["usage"] == {"input_tokens": 5, "output_tokens": 3, "total_tokens": 8}
    reasoning, message, call = data["output"]
    assert reasoning["summary"][0]["text"] == "plan"
    assert message["content"][0]["text"] == "ok"
    assert call["call_id"] == "call_1" and call["arguments"] == "{}"
    body = complete.call_args.args[0]
    assert body["messages"] == [{"role": "system", "content": "help"}, {"role": "user", "content": "start"}]
    assert body["max_tokens"] == 32 and body["reasoning_effort"] == "medium"
    assert body["tools"][0]["function"]["name"] == body["tool_choice"]["function"]["name"] == "lookup"
    request["input"] = [{"role": "user", "content": [{"type": "input_text", "text": "start"}]},
                        *data["output"], {"type": "function_call_output", "call_id": "call_1", "output": "42"}]
    assert client.post(URL, headers=AUTH, json=request).status_code == 200
    history = complete.call_args.args[0]["messages"]
    assert history[-2]["tool_calls"] == [CALL]
    assert history[-1] == {"role": "tool", "tool_call_id": "call_1", "content": "42"}


def test_stream(gateway):
    client, _ = gateway
    r = client.post(URL, headers=AUTH, json={"model": MODEL, "input": "go", "stream": True, "store": False})
    assert r.status_code == 200
    events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
    types = [e["type"] for e in events]
    assert types[0] == "response.created" and types[-1] == "response.completed"
    assert [e["sequence_number"] for e in events] == list(range(len(events)))
    assert types.count("response.output_item.added") == types.count("response.output_item.done") == 3
    assert "response.reasoning_summary_text.delta" in types and "response.output_text.delta" in types
    assert "".join(e["delta"] for e in events if e["type"] == "response.function_call_arguments.delta") == "{}"
    result = events[-1]["response"]
    assert result["id"] == events[0]["response"]["id"] and result["usage"]["total_tokens"] == 8
    assert result["output"] == [e["item"] for e in events if e["type"] == "response.output_item.done"]
    follow = {"model": MODEL, "previous_response_id": result["id"], "input": "continue"}
    assert client.post(URL, headers=AUTH, json=follow).status_code == 400


@pytest.mark.parametrize("headers,status", [({}, 401), ({"Authorization": "Bearer monitor"}, 403)])
def test_auth(gateway, headers, status):
    client, complete = gateway
    for path in (URL, "/v1/chat/completions"):
        assert client.post(path, headers=headers, json={}).status_code == status
    complete.assert_not_called()


@pytest.mark.parametrize("extra", [{"input": []}, {"input": [None]}, {"max_output_tokens": -1},
                                   {"previous_response_id": "resp_old"}, {"chat_template_kwargs": {}}])
def test_invalid_request_never_dispatched(gateway, extra):
    client, complete = gateway
    r = client.post(URL, headers=AUTH, json={"model": MODEL, "input": "start", **extra})
    assert r.status_code in (400, 422)
    complete.assert_not_called()


def test_nonstream_reasoning_uses_policy_filtered_deltas(gateway):
    client, complete = gateway

    def filtered(body, **kwargs):
        if body.get("stream"):
            kwargs["on_stream_start"]({"id": "chatcmpl-test"})
            kwargs["on_stream_chunk"]({"choices": [{"delta": {"reasoning_content": "visible"}}]})
        # The runtime final chat message intentionally omits reasoning_content.
        return {"status": "ok", "response": {"choices": [{"message": {"content": "answer"}}]}}

    complete.side_effect = filtered
    r = client.post(URL, headers=AUTH, json={"model": MODEL, "input": "go", "reasoning": {"effort": "low"}})
    assert r.json()["output"][0]["summary"][0]["text"] == "visible"


@pytest.mark.parametrize("status,terminal", [("error", "failed"), ("ok", "incomplete")])
def test_stream_not_completed_on_failure_or_length(gateway, status, terminal):
    client, complete = gateway

    def partial(body, **kwargs):
        kwargs["on_stream_start"]({"id": "chatcmpl-test"})
        kwargs["on_stream_chunk"]({"choices": [{"delta": {"content": "partial"}}]})
        return {"status": status, "response": {"choices": [{"finish_reason": "length"}]}}

    complete.side_effect = partial
    r = client.post(URL, headers=AUTH, json={"model": MODEL, "input": "go", "stream": True})
    assert f"event: response.{terminal}" in r.text
    assert "response.completed" not in r.text


@pytest.mark.parametrize("path", [URL, "/v1/chat/completions"])
@pytest.mark.parametrize("stream", [True, False])
def test_auto_route_headers(gateway, path, stream):
    client, complete = gateway
    def dispatch(body, **kwargs):
        assert kwargs["reasoning_profile"] == "max"
        headers = {"X-AIHost-Routed-Model": "engineering/deep", "X-AIHost-Route-Reason": "high_effort"}
        if body.get("stream"):
            kwargs["on_stream_start"]({"id": "chatcmpl-test", "model": "engineering/deep", "headers": headers})
            kwargs["on_stream_chunk"]({"choices": [{"index": 0, "delta": {"content": "ok"}}]})
        return {"status": "ok", "headers": headers, "response": {"model": "engineering/deep",
                "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]}}
    complete.side_effect = dispatch
    body = {"model": "engineering/auto", "stream": stream}
    if path == URL:
        body.update(input="plan", reasoning={"effort": "xhigh"})
    else:
        body.update(messages=[{"role": "user", "content": "plan"}], reasoning_effort="xhigh")
    response = client.post(path, headers=AUTH, json=body)
    assert response.status_code == 200
    assert response.headers["X-AIHost-Routed-Model"] == "engineering/deep"
    assert response.headers["X-AIHost-Route-Reason"] == "high_effort"


@pytest.mark.parametrize("path", [URL, "/v1/chat/completions"])
@pytest.mark.parametrize("stream", [False, True])
def test_auto_error_headers(gateway, path, stream):
    client, complete = gateway
    complete.side_effect = None
    complete.return_value = {"status": "rejected", "http_status": 400, "failure_class": "invalid_request",
                             "headers": {"X-AIHost-Routed-Model": MODEL, "X-AIHost-Route-Reason": "long_context"}}
    body = {"model": "engineering/auto", "stream": stream}
    body.update({"input": "go"} if path == URL else {"messages": [{"role": "user", "content": "go"}]})
    response = client.post(path, headers=AUTH, json=body)
    assert response.status_code == 400
    assert response.headers["X-AIHost-Routed-Model"] == MODEL
    assert response.headers["X-AIHost-Route-Reason"] == "long_context"
    response = client.post(path, headers=AUTH, json={**body, "stream": "invalid"})
    assert response.status_code == 400
    assert response.headers["X-AIHost-Routed-Model"] == "none"
    assert response.headers["X-AIHost-Route-Reason"] == "not_dispatched"


def test_gateway_reuse_window():
    from orchestrator_gateway.asgi import AsgiServerWrapper

    server = AsgiServerWrapper(Mock(), "127.0.0.1", 0)
    assert server.config.timeout_keep_alive == 75


@pytest.mark.parametrize("path", [URL, "/v1/chat/completions"])
def test_quiet_prefill_sends_comments_before_first_delta(gateway, monkeypatch, path):
    import threading
    from orchestrator_gateway import asgi

    client, complete = gateway
    monkeypatch.setattr(asgi, "SSE_HEARTBEAT_SECONDS", 0.05, raising=False)

    def delayed(body, **kwargs):
        kwargs["on_stream_start"]({"id": "chatcmpl-test", "model": MODEL, "worker_id": "peer"})
        threading.Event().wait(0.3)  # Bounded simulated prefill with no provider deltas.
        kwargs["on_stream_chunk"]({"choices": [{"delta": {"content": "ok"}}]})
        return {"status": "ok", "response": {"model": MODEL, "choices": [
            {"message": {"content": "ok"}, "finish_reason": "stop"}]}}

    complete.side_effect = delayed
    fields = {"input": "go"} if path == URL else {"messages": [{"role": "user", "content": "go"}]}
    response = client.post(path, headers=AUTH, json={"model": MODEL, "stream": True, **fields})
    assert response.status_code == 200
    before, heartbeat, after = response.text.partition(": keep-alive\n\n")
    assert heartbeat and '"ok"' not in before and '"ok"' in after
    assert "response.completed" in after if path == URL else after.endswith("data: [DONE]\n\n")


@pytest.mark.parametrize("effort", ["none", "minimal"])
def test_minicpm_dispatch_responses(gateway, effort):
    client, complete = gateway
    contract = {"name": "place", "schema": {"type": "object"}, "strict": True}
    result = client.post(URL, headers=AUTH, json={"model": "engineering/auto", "input": "Paris",
                         "reasoning": {"effort": effort}, "text": {"format": {"type": "json_schema", **contract}}})
    assert result.status_code == 200
    assert complete.call_args.kwargs["reasoning_profile"] == "off"
    assert complete.call_args.args[0]["response_format"]["json_schema"] == contract


@pytest.mark.parametrize("stream", [False, True])
def test_response_chain_is_client_scoped(gateway, stream):
    client, complete = gateway
    first = client.post(URL, headers=AUTH, json={"model": MODEL, "input": "remember", "store": True, "stream": stream})
    assert first.status_code == 200
    data = json.loads(first.text.strip().splitlines()[-1][6:])["response"] if stream else first.json()
    follow = {"model": MODEL, "previous_response_id": data["id"],
              "input": [{"type": "function_call_output", "call_id": "call_1", "output": "42"}]}
    denied = client.post(URL, headers={"Authorization": "Bearer second"}, json=follow)
    assert denied.status_code == 400 and "previous_response_id" in denied.json()["error"]["message"]
    assert complete.call_count == 1
    second = client.post(URL, headers=AUTH, json=follow).json()
    history = complete.call_args.args[0]["messages"]
    assert history[0]["content"] == "remember" and history[-2]["tool_calls"] == [CALL]
    assert history[-1]["content"] == "42"
    third = client.post(URL, headers=AUTH, json={"model": MODEL, "previous_response_id": second["id"],
                                                "input": "again", "store": True})
    assert third.status_code == 200
    assert complete.call_args.args[0]["messages"][:len(history)] == history


def test_response_store_expiry_and_eviction():
    from orchestrator_gateway.responses import ResponseStore

    now = 0
    store = ResponseStore(clock=lambda: now)
    for i in range(256):
        store.put("client", str(i), [])
    assert store.get("client", "0") == []
    store.put("client", "256", [])
    assert store.get("client", "1") is None
    assert store.get("client", "0") == []
    now = 1800
    assert store.get("client", "0") is None


def test_repair_preserves_valid_and_quoted_punctuation():
    from orchestrator_gateway.chat_contract import repair_tool_call_arguments, validate_chat_request

    valid = ' { "q": "x,}" } '
    assert repair_tool_call_arguments(valid) == valid
    raw = '```json\n{"q":"x,}\ny","items":[1, ],}\n```'
    expected = {"q": "x,}\ny", "items": [1]}
    assert json.loads(repair_tool_call_arguments(raw)) == expected
    assert repair_tool_call_arguments('{"broken":') == '{"broken":'
    call = dict(CALL, function={"name": "lookup", "arguments": raw})
    validate_chat_request({"model": MODEL, "messages": [{"role": "assistant", "tool_calls": [call]}]})
    assert json.loads(call["function"]["arguments"]) == expected


def test_sse_cancel_during_send_closes_iterator():
    import asyncio
    from orchestrator_gateway.asgi import GatewayStream

    async def run():
        closed = Mock()

        async def events():
            try:
                yield b"data: {}\n\n"
            finally:
                closed()

        cleanup = Mock()
        response = GatewayStream(events(), cleanup=cleanup)

        async def send(event):
            if event["type"] == "http.response.body":
                raise asyncio.CancelledError()

        with pytest.raises(asyncio.CancelledError):
            await response.stream_response(send)
        closed.assert_called_once_with()
        cleanup.assert_called_once()

    asyncio.run(run())


def test_persistent_gateway_state(tmp_path, monkeypatch):
    import sqlite3
    from orchestrator_gateway.responses import ResponseStore
    from orchestrator_runtime.session_affinity import _SessionTiers

    path = tmp_path / "state.db"
    monkeypatch.setenv("AIHOST_GATEWAY_STATE_DB", str(path))
    ResponseStore(clock=lambda: 1).put("a", "resp", [{"role": "user", "content": "hello"}])
    _SessionTiers().record("prefix", "deep", now=1)
    assert ResponseStore(clock=lambda: 1).get("a", "resp")[0]["content"] == "hello"
    assert ResponseStore(clock=lambda: 1).get("b", "resp") is None
    assert _SessionTiers().get("prefix", now=2) == "deep"
    assert _SessionTiers().get("prefix", now=1801) is None
    assert path.stat().st_mode & 0o777 == 0o600
    with closing(sqlite3.connect(path)) as db, db:
        assert db.execute("pragma journal_mode").fetchone() == ("wal",)
    monkeypatch.setenv("AIHOST_GATEWAY_STATE_DB", str(tmp_path))
    store = ResponseStore()
    store.put("a", "id", [])
    assert store.get("a", "id") == []


def test_compact(gateway):
    client, complete = gateway
    items = [{"role": role, "content": str(i)} for i, role in enumerate(["user", "assistant"] * 3)]
    body = {"model": MODEL, "input": items}
    assert client.post(URL + "/compact", json=body).status_code == 401
    result = client.post(URL + "/compact", headers=AUTH, json=body)
    assert result.status_code == 200
    assert complete.call_args.args[0]["model"] == "engineering/fast"
    data = result.json()
    assert data["object"] == "response.compaction"
    assert data["output"][1:] == items[-2:]
    assert data["output"][0]["content"][0]["text"] == "ok"
    assert client.post(URL, headers=AUTH, json={"model": MODEL, "input": data["output"]}).status_code == 200


def test_compact_retains_tool_turn(gateway):
    client, _ = gateway
    recent = [{"role": "user", "content": "lookup"},
              {"type": "function_call", "call_id": "c", "name": "lookup", "arguments": "{}"},
              {"type": "function_call_output", "call_id": "c", "output": "ok"}]
    result = client.post(URL + "/compact", headers=AUTH, json={"model": MODEL, "input": [
        {"role": "user", "content": "old"}, {"role": "assistant", "content": "done"}, *recent]})
    assert result.json()["output"][1:] == recent


@pytest.fixture
def persistent_gateway(tmp_path, monkeypatch, request):
    path = tmp_path / "state.db"
    monkeypatch.setenv("AIHOST_GATEWAY_STATE_DB", str(path))
    return path, request.getfixturevalue("gateway")


@pytest.mark.parametrize("stream", [False, True])
def test_locked_history_still_delivers_completion(persistent_gateway, stream):
    import sqlite3

    path, (client, complete) = persistent_gateway
    first = client.post(URL, headers=AUTH, json={"model": MODEL, "input": "remember"}).json()
    complete.reset_mock()
    with closing(sqlite3.connect(path)) as writer, writer:
        writer.execute("BEGIN IMMEDIATE")
        result = client.post(URL, headers=AUTH, json={
            "model": MODEL, "previous_response_id": first["id"], "stream": stream,
            "input": [{"type": "function_call_output", "call_id": "call_1", "output": "ok"}],
        })
    assert result.status_code == 200
    assert complete.call_args.args[0]["messages"][0]["content"] == "remember"
    if stream:
        terminal = json.loads(result.text.strip().splitlines()[-1][6:])
        assert terminal["type"] == "response.completed"
        data = terminal["response"]
    else:
        data = result.json()
    assert data["status"] == "completed" and data["store"] is False
    complete.assert_called_once()
    messages = [item for item in data["output"] if item["type"] == "message"]
    assert [part["text"] for item in messages for part in item["content"]] == ["ok"]
    calls = [item for item in data["output"] if item["type"] == "function_call"]
    assert [(call["call_id"], call["name"], call["arguments"]) for call in calls] == [
        ("call_1", "lookup", "{}")
    ]


@pytest.mark.parametrize("stream", [False, True])
def test_history_io_off_event_loop_and_save_error(gateway, monkeypatch, stream):
    import asyncio
    import sqlite3
    from orchestrator_gateway.responses import ResponseStore

    def off_loop():
        with pytest.raises(RuntimeError, match="no running event loop"):
            asyncio.get_running_loop()

    def get(*args):
        off_loop()
        return [{"role": "user", "content": "previous"}]

    def put(*args):
        off_loop()
        raise sqlite3.OperationalError("write failed")

    monkeypatch.setattr(ResponseStore, "get", get)
    monkeypatch.setattr(ResponseStore, "put", put)
    client, _ = gateway
    result = client.post(URL, headers=AUTH, json={
        "model": MODEL, "input": "continue", "previous_response_id": "resp_fixture", "stream": stream,
    })
    assert result.status_code == 200
    data = json.loads(result.text.strip().splitlines()[-1][6:])["response"] if stream else result.json()
    assert data["store"] is False and data["status"] == "completed"


def test_tier_activity_removes_expired_history_under_other_namespace(tmp_path, monkeypatch):
    from orchestrator_gateway.responses import ResponseStore
    from orchestrator_runtime.session_affinity import _SessionTiers

    monkeypatch.setenv("AIHOST_GATEWAY_STATE_DB", str(tmp_path / "cache.db"))
    store = ResponseStore(clock=lambda: 10)
    store.put("client", "id", [])
    store.cache.db.close()
    tiers = _SessionTiers()
    tiers.record("session", "deep", now=1810)
    assert tiers.cache.db.execute("SELECT namespace FROM cache").fetchall() == [("tiers",)]


def test_chained_instructions_do_not_split_call_and_output(gateway):
    client, complete = gateway
    first = client.post(URL, headers=AUTH, json={"model": MODEL, "input": "lookup"}).json()
    result = client.post(URL, headers=AUTH, json={
        "model": MODEL, "instructions": "be brief", "previous_response_id": first["id"],
        "input": [{"type": "function_call_output", "call_id": "call_1", "output": "42"}],
    })
    assert result.status_code == 200
    messages = complete.call_args.args[0]["messages"]
    assert messages[0] == {"role": "system", "content": "be brief"}
    assert messages[-2]["tool_calls"] == [CALL] and messages[-1]["tool_call_id"] == "call_1"


@pytest.mark.parametrize("orphan", [False, True])
def test_single_turn_cannot_be_summarized_away(gateway, orphan):
    client, complete = gateway
    items = [{"role": "user", "content": "lookup"}]
    if not orphan:
        items.append({"type": "function_call", "call_id": "c", "name": "lookup", "arguments": "{}"})
    items.append({"type": "function_call_output", "call_id": "c", "output": "42"})
    result = client.post(URL + "/compact", headers=AUTH, json={"model": MODEL, "input": items})
    assert result.status_code == 400
    complete.assert_not_called()


def test_session_tier_survives_writer_contention(tmp_path, monkeypatch):
    import sqlite3
    from orchestrator_runtime.session_affinity import _SessionTiers

    path = tmp_path / "cache.db"
    monkeypatch.setenv("AIHOST_GATEWAY_STATE_DB", str(path))
    tiers = _SessionTiers()
    tiers.record("session", "deep", now=10)
    with closing(sqlite3.connect(path)) as writer, writer:
        writer.execute("BEGIN IMMEDIATE")
        assert tiers.get("session", now=11) == "deep"
        tiers.record("session", "loom", now=12)
    assert tiers.get("session", now=13) == "deep"
    tiers.record("session", "loom", now=14)
    assert tiers.get("session", now=15) == "loom"


@pytest.mark.parametrize("case", ["shutdown", "reasoning", "mixed"])
def test_partial_generation_failure(gateway, case):
    client, complete = gateway

    def partial(body, **kwargs):
        kwargs["on_stream_start"]({"id": "chatcmpl-test"})
        deltas = [{"reasoning_content": "plan"}]
        if case == "mixed":
            deltas.extend([{"content": "partial"}, {"tool_calls": [dict(CALL, index=0)]}])
        for delta in deltas:
            kwargs["on_stream_chunk"]({"choices": [{"delta": delta}]})
        if case == "shutdown":
            kwargs["cancel"].set()
            return {"status": "unavailable", "failure_class": "gateway_restarting"}
        return {"status": "error", "failure_class": "provider_error"}

    complete.side_effect = partial
    result = client.post(URL, headers=AUTH, json={"model": MODEL, "input": "go", "stream": True})
    events = [json.loads(line[6:]) for line in result.text.splitlines() if line.startswith("data: ")]
    assert [e["type"] for e in events].count("response.failed") == 1
    assert events[-1]["type"] == "response.failed"
    response = events[-1]["response"]
    assert response["error"]["code"] == ("gateway_restarting" if case == "shutdown" else "provider_error")
    assert response["error"]["execution_status"] == "generation_started"
    assert len(response["output"]) == (3 if case == "mixed" else 1)
    assert {item["status"] for item in response["output"]} == {"incomplete"}


@pytest.mark.parametrize("reason,text", [
    ("content_filter", ""), ("content_filter", "partial"), ("length", "partial"),
    ("length", ""), ("tool_calls", "partial"), ("tool_calls", None), ("stop", "  "), ("stop", None),
])
def test_compaction_rejects_unusable_summary(gateway, reason, text):
    client, complete = gateway
    complete.side_effect = None
    message = {"content": text}
    if reason == "tool_calls":
        message["tool_calls"] = [{"id": "c", "type": "function",
                                  "function": {"name": "lookup", "arguments": "{}"}}]
    complete.return_value = {"status": "ok", "response": {"choices": [
        {"finish_reason": reason, "message": message}]}}
    items = [{"role": role, "content": str(i)} for i, role in enumerate(["user", "assistant"] * 3)]
    result = client.post(URL + "/compact", headers=AUTH, json={"model": MODEL, "input": items})
    assert result.status_code == 502
    assert result.json()["error"]["code"] == "invalid_compaction_summary"
    assert "output" not in result.json()


@pytest.mark.parametrize("text", [False, 0, [], "", None])
def test_non_object_text_rejected(gateway, text):
    client, complete = gateway
    result = client.post(URL, headers=AUTH, json={"model": MODEL, "input": "go", "text": text})
    assert result.status_code == 400
    complete.assert_not_called()


@pytest.mark.parametrize("stream", [True, False])
def test_chained_instructions_are_turn_local(gateway, stream):
    client, complete = gateway
    request = {"model": MODEL, "stream": stream, "input": [
        {"role": "system", "content": "persist"}, {"role": "user", "content": "go"}]}
    for instruction in ("old", "new", None):
        result = client.post(URL, headers=AUTH, json={**request, "instructions": instruction})
        assert result.status_code == 200
        data = json.loads(result.text.strip().splitlines()[-1][6:])["response"] if stream else result.json()
        messages = complete.call_args.args[0]["messages"]
        assert [m["content"] for m in messages if m["role"] == "system"] == (
            [instruction, "persist"] if instruction else ["persist"])
        request.update(previous_response_id=data["id"], input=[
            {"type": "function_call_output", "call_id": "call_1", "output": "ok"}])


@pytest.mark.parametrize("usage,counts", [
    ({"prompt_tokens": 8, "total_tokens": 12}, (8, 4)),
    ({"completion_tokens": 4, "total_tokens": 12}, (8, 4)),
    ({"prompt_tokens": 8, "completion_tokens": None}, None),
    ({"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 1}, (8, 4)),
    ({"prompt_tokens": True, "completion_tokens": -1, "total_tokens": 1}, None),
    ({"prompt_tokens": 8, "total_tokens": 2}, None),
])
@pytest.mark.parametrize("stream", [True, False])
def test_partial_usage(gateway, usage, counts, stream):
    client, complete = gateway
    original = complete.side_effect

    def partial(*args, **kwargs):
        result = original(*args, **kwargs)
        result["response"]["usage"] = usage
        return result

    complete.side_effect = partial
    result = client.post(URL, headers=AUTH, json={"model": MODEL, "input": "go", "stream": stream})
    assert result.status_code == 200
    data = json.loads(result.text.strip().splitlines()[-1][6:])["response"] if stream else result.json()
    assert data["usage"] == ({"input_tokens": counts[0], "output_tokens": counts[1],
                              "total_tokens": sum(counts)} if counts else None)


def test_compact_keeps_pending_call_from_prior_turn(gateway):
    client, complete = gateway
    pending = [{"role": "user", "content": "lookup"},
               {"type": "function_call", "call_id": "c", "name": "lookup", "arguments": "{}"},
               {"role": "user", "content": "still waiting"}]
    items = [{"role": "user", "content": "old"}, {"role": "assistant", "content": "done"}, *pending]
    result = client.post(URL + "/compact", headers=AUTH, json={"model": MODEL, "input": items})
    output = result.json()["output"]
    assert output[1:] == pending
    assert json.loads(complete.call_args.args[0]["messages"][-1]["content"]) == items[:2]
    output.append({"type": "function_call_output", "call_id": "c", "output": "ready"})
    assert client.post(URL, headers=AUTH, json={"model": MODEL, "input": output}).status_code == 200
    assert complete.call_args.args[0]["messages"][-1]["tool_call_id"] == "c"


def test_compaction_retains_transitively_linked_turns(gateway):
    client, complete = gateway
    linked = [
        {"role": "user", "content": "first"},
        {"type": "function_call", "call_id": "a", "name": "lookup", "arguments": "{}"},
        {"role": "user", "content": "second"},
        {"type": "function_call_output", "call_id": "a", "output": "result"},
        {"type": "function_call", "call_id": "b", "name": "lookup", "arguments": "{}"},
        {"role": "user", "content": "latest"},
        {"type": "function_call_output", "call_id": "b", "output": "result"},
    ]
    body = {"model": MODEL, "input": linked}
    assert client.post(URL + "/compact", headers=AUTH, json=body).status_code == 400
    complete.assert_not_called()
    body["input"] = [{"role": "user", "content": "old"}, {"role": "assistant", "content": "done"}, *linked]
    result = client.post(URL + "/compact", headers=AUTH, json=body)
    assert result.json()["output"][1:] == linked


@pytest.mark.parametrize("role", ["system", "developer", "user"])
def test_compaction_requires_older_turn_and_matching_result(gateway, role):
    client, complete = gateway
    items = [{"role": role, "content": "context"}, {"role": "user", "content": "lookup"}]
    if role == "user":
        items.append({"type": "function_call_output", "call_id": "missing", "output": "42"})
    result = client.post(URL + "/compact", headers=AUTH, json={"model": MODEL, "input": items})
    assert result.status_code == 400
    complete.assert_not_called()


def test_single_turn_with_pending_call_rejected_before_dispatch(gateway):
    client, complete = gateway
    items = [{"role": "user", "content": "lookup"},
             {"type": "function_call", "call_id": "c", "name": "lookup", "arguments": "{}"}]
    result = client.post(URL + "/compact", headers=AUTH, json={"model": MODEL, "input": items})
    assert result.status_code == 400
    complete.assert_not_called()


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("damage", ["read", "malformed", "object", "empty", "missing_role", "missing_content", "bad_call"])
def test_unavailable_history_never_dispatches(persistent_gateway, monkeypatch, stream, damage):
    import sqlite3
    from orchestrator_runtime.state import StateCache

    path, (client, complete) = persistent_gateway
    first = client.post(URL, headers=AUTH, json={"model": MODEL, "input": "remember"}).json()
    complete.reset_mock()
    if damage == "read":
        def unavailable(*args):
            raise sqlite3.OperationalError("private-detail")

        monkeypatch.setattr(StateCache, "access", unavailable)
    else:
        payload = {
            "malformed": "private-detail", "object": "{}", "empty": "[]",
            "missing_role": '[{"content":"private-detail"}]',
            "missing_content": '[{"role":"user"}]',
            "bad_call": '[{"role":"assistant","content":null,"tool_calls":[{}]}]',
        }[damage]
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE cache SET value=? WHERE namespace='responses'", (payload,))
    result = client.post(URL, headers=AUTH, json={
        "model": MODEL, "input": "continue", "previous_response_id": first["id"], "stream": stream,
    })
    complete.assert_not_called()
    assert result.status_code == 503 and "private-detail" not in result.text
    error = result.json()["error"]
    assert error["code"] == "response_history_unavailable"
    assert error["execution_status"] == "not_dispatched"


@pytest.mark.parametrize("bad", [
    {"content": ["bad"]},
    {"reasoning_content": {"text": "bad"}},
    {"tool_calls": [{"index": "content", "function": {"arguments": "bad"}}]},
    {"content": "discard", "tool_calls": [{"index": 0, "function": {"arguments": [1]}}]},
])
def test_invalid_delta_preserves_partial_output(gateway, bad):
    client, complete = gateway

    def partial(body, **kwargs):
        kwargs["on_stream_start"]({"id": "chatcmpl-test"})
        for delta in ({"content": "valid"}, bad):
            kwargs["on_stream_chunk"]({"choices": [{"delta": delta}]})
        return {"status": "error", "failure_class": "provider_error"}

    complete.side_effect = partial
    result = client.post(URL, headers=AUTH, json={"model": MODEL, "input": "go", "stream": True})
    events = [json.loads(line[6:]) for line in result.text.splitlines() if line.startswith("data: ")]
    assert [e["type"] for e in events].count("response.failed") == 1
    assert events[-1]["type"] == "response.failed"
    response = events[-1]["response"]
    assert response["error"]["code"] == "invalid_provider_response"
    assert response["error"]["execution_status"] == "generation_started"
    item, = response["output"]
    assert item["status"] == "incomplete"
    assert item["content"][0]["text"] == "valid"


@pytest.mark.parametrize("conflict", ["error", "choice_error", "message_error", "refusal",
                                      "tool_calls", "function_call", "role", "multiple"])
def test_compaction_rejects_contradictory_stopped_summary(gateway, conflict):
    client, complete = gateway
    message = {"content": "summary"}
    choice = {"finish_reason": "stop", "message": message}
    chat = {"choices": [choice]}
    if conflict == "error":
        chat["error"] = {"message": "provider failure"}
    elif conflict == "choice_error":
        choice["error"] = {"message": "provider failure"}
    elif conflict == "message_error":
        message["error"] = {"message": "provider failure"}
    elif conflict == "multiple":
        chat["choices"].append(choice)
    else:
        message[conflict] = {"refusal": "declined", "tool_calls": [CALL],
                             "function_call": CALL["function"], "role": "user"}[conflict]
    complete.side_effect = None
    complete.return_value = {"status": "ok", "response": chat}
    items = [{"role": "user", "content": text} for text in ("old", "recent")]
    result = client.post(URL + "/compact", headers=AUTH, json={"model": MODEL, "input": items})
    assert result.status_code == 502
    assert result.json()["error"]["code"] == "invalid_compaction_summary"
    assert "output" not in result.json()


def test_runtime_shutdown_after_reasoning_emits_one_terminal_failure(tmp_path) -> None:
    from orchestrator_runtime import CapabilityRegistry, EvidenceStore, OrchestratorRuntime
    from orchestrator_runtime.stream_adapter import RequestCancelled
    from tests.test_orchestrator_runtime import worker

    class ShutdownProvider:
        supports_streaming = True
        supports_cancel = True

        def complete(self, request, timeout, cancel, on_stream_start, on_stream_chunk, **kwargs):
            on_stream_start()
            on_stream_chunk({"choices": [{"index": 0, "delta": {"reasoning_content": "plan"}}]})
            runtime.begin_shutdown()
            assert not runtime.wait_idle(0)
            assert cancel.is_set()
            raise RequestCancelled()

    runtime = OrchestratorRuntime(CapabilityRegistry([worker("w")]), {"w": ShutdownProvider()},
                                  EvidenceStore(tmp_path / "events.jsonl"))
    with TestClient(create_asgi_gateway(runtime, "fixture")) as client:
        result = client.post(URL, headers=AUTH, json={
            "model": "engineering/w", "input": "go", "stream": True, "store": False})
    assert result.status_code == 200
    events = [json.loads(line[6:]) for line in result.text.splitlines() if line.startswith("data: ")]
    assert [event["type"] for event in events if event["type"] in
            {"response.failed", "response.completed", "response.incomplete"}] == ["response.failed"]
    assert events[-1]["type"] == "response.failed"
    response = events[-1]["response"]
    assert response["status"] == "failed"
    assert response["error"]["code"] == "gateway_restarting"
    assert response["error"]["execution_status"] == "generation_started"
    item, = response["output"]
    assert item["status"] == "incomplete"
    assert item["summary"][0]["text"] == "plan"
    assert runtime.inflight_count() == runtime.admission.inflight("w") == 0


@pytest.mark.parametrize("stream", [False, True])
def test_compacted_parallel_calls_survive_stored_continuation(persistent_gateway, stream):
    _, (client, complete) = persistent_gateway
    old = [{"role": "user", "content": "old"}, {"role": "assistant", "content": "done"}]
    recent = [
        {"role": "user", "content": "compare"},
        *[{"type": "function_call", "call_id": key, "name": "lookup", "arguments": json.dumps({"key": key})}
          for key in ("a", "b")],
        {"type": "function_call_output", "call_id": "b", "output": "second"},
        {"role": "user", "content": "continue"},
    ]
    compacted = client.post(URL + "/compact", headers=AUTH, json={"model": MODEL, "input": old + recent})
    assert compacted.status_code == 200
    assert json.loads(complete.call_args.args[0]["messages"][-1]["content"]) == old
    replay = compacted.json()["output"]
    assert replay[1:] == recent
    replay.append({"type": "function_call_output", "call_id": "a", "output": "first"})
    first = client.post(URL, headers=AUTH, json={
        "model": MODEL, "input": replay, "stream": stream, "instructions": "temporary",
    })
    assert first.status_code == 200
    data = json.loads(first.text.strip().splitlines()[-1][6:])["response"] if stream else first.json()
    follow = client.post(URL, headers=AUTH, json={
        "model": MODEL, "previous_response_id": data["id"], "instructions": "replacement",
        "input": [{"type": "function_call_output", "call_id": "call_1", "output": "next"}],
    })
    assert follow.status_code == 200
    messages = complete.call_args.args[0]["messages"]
    assert [m["content"] for m in messages if m["role"] == "system"] == ["replacement"]
    assert [call["id"] for m in messages for call in m.get("tool_calls", [])] == ["a", "b", "call_1"]
    assert [(m["tool_call_id"], m["content"]) for m in messages if m["role"] == "tool"] == [
        ("b", "second"), ("a", "first"), ("call_1", "next"),
    ]


@pytest.mark.parametrize("persistent", [False, True])
def test_discarded_state_cache_closes_connection(tmp_path, monkeypatch, persistent):
    import gc
    import sqlite3
    from orchestrator_runtime.state import StateCache

    monkeypatch.setenv("AIHOST_GATEWAY_STATE_DB", str(tmp_path / "cache.db") if persistent else "")
    cache = StateCache("responses", 2)
    db = cache.db
    assert db.execute("SELECT 1").fetchone() == (1,)
    del cache
    gc.collect()
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        db.execute("SELECT 1")


@pytest.mark.parametrize("stream", [False, True])
def test_busy_save_after_completion_without_history(persistent_gateway, monkeypatch, stream):
    import sqlite3
    from orchestrator_gateway.responses import ResponseStore

    path, (client, complete) = persistent_gateway
    original = ResponseStore.put
    failures = []

    def observe_save(self, *args, **kwargs):
        complete.assert_called_once()
        try:
            return original(self, *args, **kwargs)
        except sqlite3.OperationalError as exc:
            failures.append(exc.sqlite_errorcode)
            raise

    monkeypatch.setattr(ResponseStore, "put", observe_save)
    with closing(sqlite3.connect(path)) as writer, writer:
        writer.execute("BEGIN IMMEDIATE")
        result = client.post(URL, headers=AUTH, json={"model": MODEL, "input": "hello", "stream": stream})

    assert failures == [sqlite3.SQLITE_BUSY]
    complete.assert_called_once()
    assert result.status_code == 200
    if stream:
        events = [json.loads(line[6:]) for line in result.text.splitlines() if line.startswith("data: ")]
        assert [event["type"] for event in events].count("response.completed") == 1
        assert events[-1]["type"] == "response.completed"
        data = events[-1]["response"]
    else:
        data = result.json()
    assert data["status"] == "completed" and data["store"] is False
    assert [part["text"] for item in data["output"] if item["type"] == "message"
            for part in item["content"]] == ["ok"]


@pytest.mark.parametrize("level", ["envelope", "choice", "message", None])
def test_summary_provider_does_not_discard_errors(monkeypatch, level):
    from orchestrator_runtime.runtime import OpenAIProviderAdapter, ProviderError

    message = {"role": "assistant", "content": "summary"}
    choice = {"index": 0, "finish_reason": "stop", "message": message}
    envelope = {"choices": [choice]}
    if level:
        target = {"envelope": envelope, "choice": choice, "message": message}[level]
        target["error"] = {"message": "provider failure"}
    adapter = OpenAIProviderAdapter("http://127.0.0.1:9", "")
    monkeypatch.setattr(adapter, "_send", lambda *args: (200, json.dumps(envelope).encode()))
    request = {"messages": [{"role": "user", "content": "summarize"}]}
    if level:
        with pytest.raises(ProviderError):
            adapter.complete(request, timeout=1)
    else:
        assert adapter.complete(request, timeout=1)["content"] == "summary"
