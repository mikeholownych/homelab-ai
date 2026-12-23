"""Unit tests for the deterministic secret scrubber."""

from __future__ import annotations

from agentic_itsm.security.scrubber import scrub_dict, scrub_text


def test_scrub_text_redacts_bearer_tokens() -> None:
    assert scrub_text("Authorization: Bearer abcd1234") == "Authorization: [REDACTED]"


def test_scrub_text_redacts_postgres_dsn_password() -> None:
    dsn = "postgres://itsm_app:s3cr3t@10.0.8.60:5432/itsm?sslmode=require"
    assert "s3cr3t" not in scrub_text(dsn)
    assert "[REDACTED]" in scrub_text(dsn)
    assert "postgres://itsm_app:[REDACTED]@10.0.8.60:5432/itsm" in scrub_text(dsn)


def test_scrub_text_redacts_vault_tokens() -> None:
    assert "hvs.ABcdef1234567890ABCDEF" not in scrub_text("token hvs.ABcdef1234567890ABCDEF")


def test_scrub_text_redacts_github_tokens() -> None:
    for token in ("ghp_abcdefghijklmnopqrstuvwxyz0123456789AB", "github_pat_" + "a" * 40):
        assert token not in scrub_text(token)


def test_scrub_text_redacts_aws_keys() -> None:
    assert "AKIAIOSFODNN7EXAMPLE" not in scrub_text("key AKIAIOSFODNN7EXAMPLE")


def test_scrub_text_redacts_private_key_blocks() -> None:
    pem = "-----BEGIN PRIVATE KEY-----\nMIIEvg==\n-----END PRIVATE KEY-----"
    assert "MIIEvg==" not in scrub_text(pem)
    assert "-----BEGIN PRIVATE KEY-----" not in scrub_text(pem)


def test_scrub_text_redacts_generic_secret_assignments() -> None:
    assert "password=letmein" not in scrub_text("password=letmein")
    assert "api_key=sk-live-xyz" not in scrub_text("api_key=sk-live-xyz")


def test_scrub_text_passes_through_plain_text() -> None:
    assert scrub_text("just a normal summary") == "just a normal summary"
    assert scrub_text("") == ""


def test_scrub_dict_redacts_nested_values() -> None:
    data = {
        "labels": {"alertname": "HighCpu"},
        "annotations": {"summary": "token Bearer abcd1234 here"},
        "nested": {"dsn": "postgres://u:p@h/db"},
    }
    scrubbed = scrub_dict(data)
    assert scrubbed["labels"]["alertname"] == "HighCpu"
    assert "abcd1234" not in scrubbed["annotations"]["summary"]
    assert "p@h" not in scrubbed["nested"]["dsn"]
    assert not isinstance(scrubbed, str)
