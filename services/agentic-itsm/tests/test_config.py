"""Unit tests for agentic-itsm configuration (TLS verification fail-closed, bind default)."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import SecretStr

from agentic_itsm.config import build_pool, Settings


def _settings(**overrides) -> Settings:
    base = dict(
        itsm_pg_dsn=SecretStr("postgresql://itsm_app:pw@127.0.0.1:5432/itsm"),
        itsm_jwt_secret=SecretStr("test-secret-do-not-use-in-production"),
        itsm_webhook_bearer_token=SecretStr("test-webhook-token-do-not-use-in-production"),
    )
    base.update(overrides)
    return Settings(**base)


def test_bind_host_defaults_to_loopback() -> None:
    """Local defaults must be loopback-only; production overrides via EnvironmentFile."""
    settings = _settings()
    assert settings.bind_host == "127.0.0.1"


def test_build_pool_fails_closed_without_ca_cert() -> None:
    """TLS verification is on by default and requires a CA bundle (fail closed)."""
    settings = _settings()  # itsm_pg_ssl_verify=True default, no ca_cert
    with pytest.raises(ValueError, match="ITSM_PG_CA_CERT is required"):
        build_pool(settings)


def test_build_pool_fails_closed_when_ca_cert_missing(tmp_path: Path) -> None:
    """A configured CA bundle that does not exist is a startup failure."""
    missing = tmp_path / "does-not-exist.crt"
    settings = _settings(itsm_pg_ca_cert=str(missing))
    with pytest.raises(ValueError, match="PostgreSQL CA bundle not found"):
        build_pool(settings)


def test_build_pool_succeeds_with_valid_ca_cert(tmp_path: Path) -> None:
    """A valid CA bundle path yields a verifying pool."""
    ca_file = tmp_path / "pg-ca.crt"
    ca_file.write_text("dummy-ca-bundle")
    settings = _settings(itsm_pg_ca_cert=str(ca_file))
    pool = build_pool(settings)
    assert pool._ssl_verify is True
    assert pool._ca_file == ca_file


def test_build_pool_disabled_verification_without_ca() -> None:
    """When verification is explicitly disabled, no CA bundle is required."""
    settings = _settings(itsm_pg_ssl_verify=False, itsm_pg_ca_cert=None)
    pool = build_pool(settings)
    assert pool._ssl_verify is False
    assert pool._ca_file is None
