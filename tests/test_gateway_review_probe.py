from __future__ import annotations

import sys
import io
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "evaluations/engx"))

import gateway_review_probe as probe  # noqa: E402


def test_live_review_probe_sends_explicit_single_choice(monkeypatch) -> None:
    class Response(io.BytesIO):
        status = 200
        headers = {"X-Request-ID": "response-1", "X-AIHost-Route": "worker=w1;fallback=false",
                   "Content-Type": "application/json"}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self.close()

    monkeypatch.setattr(probe.ssl, "create_default_context", lambda **_kwargs: object())

    def open_and_check(request, **_kwargs):
        assert json.loads(request.data)["n"] == 1
        return Response(b'{"choices":[{"index":0,"message":{"content":"READY"},"finish_reason":"stop"}]}')

    monkeypatch.setattr(probe.urllib.request, "urlopen", open_and_check)
    result = probe.request("https://gateway.example:8443", "unused-ca", "unused-token",
                           "engineering/test", "SingleChoice1", False)
    assert result["passed"] is True


def test_ready_semantic_check_accepts_plain_provider_punctuation() -> None:
    assert probe.is_ready_response("READY")
    assert probe.is_ready_response("READY.")
    assert probe.is_ready_response("READY!")
    assert probe.is_ready_response(" ready.\n")
    assert not probe.is_ready_response("NOT READY")
    assert not probe.is_ready_response("READY AND MORE")
