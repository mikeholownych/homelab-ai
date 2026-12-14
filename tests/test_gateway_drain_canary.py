import json
from pathlib import Path
import subprocess

import jinja2
import pytest
import yaml


def test_gateway_drain(monkeypatch):
    from orchestrator_gateway.asgi import AsgiServerWrapper
    root = Path("roles/orchestrator_gateway")
    defaults = yaml.safe_load((root / "defaults/main.yml").read_text())
    env = jinja2.Environment()
    env.filters["bool"] = bool
    defaults["orchestrator_gateway_workers"] = []
    unit = env.from_string((root / "templates/orchestrator-gateway.service.j2").read_text()).render(defaults)
    assert "ExecReload=/bin/kill -HUP $MAINPID" in unit
    assert "TimeoutStopSec=40" in unit
    assert defaults["orchestrator_gateway_shutdown_grace_seconds"] == 30
    monkeypatch.delenv("ORCHESTRATOR_SHUTDOWN_GRACE_SECONDS", raising=False)
    server = AsgiServerWrapper(None, "127.0.0.1", 0)
    assert server.config.timeout_graceful_shutdown == 30
    server.shutdown()
    assert server.server.should_exit and not server.server.force_exit


@pytest.mark.parametrize("kind,binary", [("sycl", "llama-server"), ("strata", "strata")])
def test_offline_image_canary(kind, binary):
    command = ["scripts/canary-worker-image", "--dry-run", "--kind", kind]
    argv = json.loads(subprocess.check_output(command + ["local/test:v1"]))
    assert argv[:2] == ["podman", "run"]
    assert {"--rm", "--pull=never", "--network=none", "--read-only", "--cap-drop=all"} <= set(argv)
    assert argv[-1] == "--version" and argv[argv.index("--entrypoint") + 1].endswith(binary)
    assert not any(x.startswith(("--device", "--publish", "--volume", "--privileged", "-p")) for x in argv)
    assert subprocess.run(command + ["--privileged"]).returncode != 0


def test_runtime_reexports():
    from orchestrator_runtime import runtime, token_budget, session_affinity, stream_adapter, failover
    for module, names in [
        (token_budget, "_token_counts _cached_prompt_tokens _conservative_prompt_estimate _auto_prompt_estimate"),
        (session_affinity, "_SessionTiers _session_key _affinity_key"),
        (stream_adapter, "StreamCancellation RequestCancelled OpenAIProviderAdapter reasoning_of normalize_reasoning_delta"),
        (failover, "ProviderError"),
    ]:
        for name in names.split():
            assert getattr(runtime, name) is getattr(module, name)


def test_function_output_summary_preserves_recent_items():
    from orchestrator_runtime.tool_compression import compact_history
    history = [{"type": "function_call_output", "call_id": str(i), "output": "old" * 500} for i in range(3)]
    def dispatch(helper):
        return {"status": "ok", "response": {"choices": [
            {"finish_reason": "stop", "message": {"content": '{"0":"summary"}'}}]}}
    result = compact_history(history, explicit=True, automatic=False, dispatch=dispatch)
    assert result[0]["output"].endswith("summary") and result[0]["call_id"] == "0"
    assert result[1:] == history[1:]


def test_uvicorn_finishes_active_sse_on_shutdown():
    import asyncio
    import socket
    from orchestrator_gateway.asgi import AsgiServerWrapper

    async def exercise():
        started = asyncio.Event()
        finish = asyncio.Event()

        async def app(scope, receive, send):
            if scope["type"] == "lifespan":
                await receive()
                await send({"type": "lifespan.startup.complete"})
                await receive()
                await send({"type": "lifespan.shutdown.complete"})
                return
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", b"text/event-stream")]})
            await send({"type": "http.response.body", "body": b"data: first\n\n", "more_body": True})
            started.set()
            await finish.wait()
            await send({"type": "http.response.body", "body": b"data: [DONE]\n\n"})

        wrapper = AsgiServerWrapper(app, "127.0.0.1", 0)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            task = asyncio.create_task(wrapper.server.serve(sockets=[sock]))
            reader, writer = await asyncio.open_connection(*sock.getsockname())
            writer.write(b"GET / HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
            await writer.drain()
            await started.wait()
            wrapper.shutdown()
            await asyncio.sleep(0.25)
            finish.set()
            body = await reader.read()
            writer.close()
            await writer.wait_closed()
            await task
            assert b"data: first" in body and b"data: [DONE]" in body

    asyncio.run(asyncio.wait_for(exercise(), 5))
