"""The observability Vault setup script generates three distinct secrets and a least-privilege read-only policy."""
import importlib.util
from pathlib import Path
from unittest.mock import Mock, call

import pytest

SPEC = importlib.util.spec_from_file_location("vault_observability_setup",
                                              Path(__file__).resolve().parents[1] / "scripts/vault-observability-setup.py")
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


def test_secrets_are_distinct_non_empty_and_sized():
    values = module.new_secrets()
    assert set(values) == {"password", "secret_key", "renderer_token"}
    assert len(set(values.values())) == 3
    assert all(len(values[name]) == length for name, length in module.FIELDS.items())


def test_policy_is_read_only_on_the_observability_path():
    assert module.POLICY.count("path ") == 1
    assert 'capabilities = ["read"]' in module.POLICY and "secret/data/local-ai/observability/*" in module.POLICY
    assert module.ROLE["token_ttl"] <= 3600 and module.ROLE["bind_secret_id"] is True


def test_renderer_only_cli(monkeypatch, capsys):
    old = dict(module.new_secrets(), extra={"keep": True})
    vault = Mock()
    monkeypatch.setattr(module.secrets, "choice", lambda alphabet: "x")
    vault.call.side_effect = [
        (200, {"data": {"data": old.copy(), "metadata": {"version": 7}}}),
        (200, {"data": {"version": 8}}),
        (200, {"data": {"data": dict(old, renderer_token="x" * 40), "metadata": {"version": 8}}}),
    ]
    monkeypatch.setattr(module, "Vault", Mock(return_value=vault))
    monkeypatch.setattr(module.sys, "argv", ["setup", "--rotate-renderer", "--token-file", "file", "--ca-cert", "ca"])
    assert module.main() == 0
    token = vault.call.call_args_list[1].args[2]["data"]["renderer_token"]
    assert len(token) == 40 and token not in old.values()
    assert vault.call.call_args_list == [
        call("GET", module.KV_PATH),
        call("POST", module.KV_PATH, {"options": {"cas": 7}, "data": dict(old, renderer_token=token)}),
        call("GET", module.KV_PATH),
    ]
    assert module.json.loads(capsys.readouterr().out) == {"renderer_rotated": True}


@pytest.mark.parametrize("version", [0, True, None, "7", 7])
def test_invalid_rotation_never_writes(version):
    vault = Mock()
    values = module.new_secrets()
    if version == 7:
        values["password"] = values["secret_key"]
    vault.call.return_value = 200, {"data": {"data": values, "metadata": {"version": version}}}
    with pytest.raises(SystemExit):
        module.rotate_renderer(vault)
    vault.call.assert_called_once_with("GET", module.KV_PATH)


def test_conflict_never_retries():
    vault = Mock()
    vault.call.side_effect = [
        (200, {"data": {"data": module.new_secrets(), "metadata": {"version": 8}}}),
        SystemExit("conflict"),
    ]
    with pytest.raises(SystemExit, match="conflict"):
        module.rotate_renderer(vault)
    assert vault.call.call_count == 2


@pytest.mark.parametrize("fault", ["key", "token", "version", "missing", "unavailable"])
def test_unverified_rotation_stops_without_retry(monkeypatch, fault):
    old = module.new_secrets()
    monkeypatch.setattr(module.secrets, "choice", lambda alphabet: "x")
    observed = dict(old, renderer_token="x" * 40)
    if fault == "key":
        observed["secret_key"] = "changed"
    if fault == "token":
        observed = old
    record = {"data": observed, "metadata": {"version": 10 if fault == "version" else 9}}
    vault = Mock()
    vault.call.side_effect = [
        (200, {"data": {"data": old, "metadata": {"version": 8}}}),
        (200, {"data": {"version": 9}}),
        SystemExit("unavailable") if fault == "unavailable" else (200, {} if fault == "missing" else {"data": record}),
    ]
    with pytest.raises(SystemExit, match="may have succeeded"):
        module.rotate_renderer(vault)
    assert [c.args[0] for c in vault.call.call_args_list] == ["GET", "POST", "GET"]


@pytest.mark.parametrize("fault", ["write", "readback", "server"])
def test_renderer_interrupted_http_requires_verification(monkeypatch, tmp_path, fault):
    import http.client
    import io
    import json
    import urllib.error

    token = tmp_path / "token"
    token.write_text("fixture")
    token.chmod(0o400)
    monkeypatch.setattr(module.ssl, "create_default_context", Mock())
    vault = module.Vault("https://vault.invalid", tmp_path / "ca", token)
    methods = []

    def respond(request, **kwargs):
        methods.append(request.get_method())
        if len(methods) == 1:
            data = {"data": {"data": module.new_secrets(), "metadata": {"version": 8}}}
        elif fault == "server":
            raise urllib.error.HTTPError(request.full_url, 503, "fixture", {}, None)
        elif fault == "write" or len(methods) == 3:
            raise http.client.IncompleteRead(b"private-fragment")
        else:
            data = {"data": {"version": 9}}
        response = io.BytesIO(json.dumps(data).encode())
        response.status = 200
        return response

    monkeypatch.setattr(module.urllib.request, "urlopen", respond)
    with pytest.raises(SystemExit, match="may have succeeded") as error:
        module.rotate_renderer(vault)
    assert "private-fragment" not in str(error.value)
    assert methods == ["GET", "POST"] + (["GET"] if fault == "readback" else [])


@pytest.mark.parametrize("status,version", [(404, 0), (200, 7), (200, True), (200, None), (200, 0)])
def test_setup_preserves_concurrent_credentials(monkeypatch, tmp_path, status, version):
    vault = Mock()
    methods = []

    def respond(method, path, payload=None, **kwargs):
        if path != module.KV_PATH:
            return 204, {}
        methods.append(method)
        if method == "GET":
            return status, {"data": {"metadata": {"version": version}}}
        assert payload["options"] == {"cas": version}
        raise SystemExit("version conflict")

    vault.call.side_effect = respond
    monkeypatch.setattr(module, "Vault", Mock(return_value=vault))
    argv = ["setup", "--root-token-file", "fixture", "--handoff-dir", str(tmp_path), "--ca-cert", "ca"]
    monkeypatch.setattr(module.sys, "argv", argv + (["--rotate"] if status == 200 else []))
    valid = status == 404 or version == 7
    with pytest.raises(SystemExit, match="version conflict" if valid else "Invalid Grafana version"):
        module.main()
    assert methods == (["GET", "POST"] if valid else ["GET"])
    assert not (tmp_path / "observability-approle").exists()


@pytest.mark.parametrize("fault", ["duplicate_before", "duplicate_after", "nested_type", "reordered"])
def test_renderer_verifies_unambiguous_json(monkeypatch, tmp_path, fault):
    import io

    token = tmp_path / "token"
    token.write_text("fixture")
    token.chmod(0o400)
    monkeypatch.setattr(module.ssl, "create_default_context", Mock())
    vault = module.Vault("https://vault.invalid", tmp_path / "ca", token)
    values = dict(module.new_secrets(), extra=[{"enabled": True}])
    methods = []

    def respond(request, **kwargs):
        methods.append(request.get_method())
        if request.data:
            values.update(module.json.loads(request.data)["data"])
        if len(methods) == 3 and fault == "nested_type":
            values["extra"][0]["enabled"] = 1
        body = module.json.dumps({"data": {"metadata": {"version": 1 if len(methods) == 1 else 2},
                                           "data": values}}, sort_keys=len(methods) == 3)
        if (fault, len(methods)) in {("duplicate_before", 1), ("duplicate_after", 3)}:
            body = body.replace('"enabled":', '"enabled": "private-fragment", "enabled":')
        response = io.BytesIO(body.encode())
        response.status = 200
        return response

    monkeypatch.setattr(module.urllib.request, "urlopen", respond)
    if fault == "reordered":
        module.rotate_renderer(vault)
    else:
        message = "Invalid Vault response" if fault == "duplicate_before" else "may have succeeded"
        with pytest.raises(SystemExit, match=message) as error:
            module.rotate_renderer(vault)
        assert "private-fragment" not in str(error.value)
    assert methods == (["GET"] if fault == "duplicate_before" else ["GET", "POST", "GET"])
