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
    vault.call.return_value = 200, {"data": {"data": old.copy(), "metadata": {"version": 7}}}
    monkeypatch.setattr(module, "Vault", Mock(return_value=vault))
    monkeypatch.setattr(module.sys, "argv", ["setup", "--rotate-renderer", "--token-file", "file", "--ca-cert", "ca"])
    assert module.main() == 0
    token = vault.call.call_args.args[2]["data"]["renderer_token"]
    assert len(token) == 40 and token not in old.values()
    assert vault.call.call_args_list == [
        call("GET", module.KV_PATH),
        call("POST", module.KV_PATH, {"options": {"cas": 7}, "data": dict(old, renderer_token=token)}),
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
