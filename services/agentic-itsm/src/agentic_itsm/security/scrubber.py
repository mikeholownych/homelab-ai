"""Deterministic secret scrubbing for external payloads.

Any data that originates outside the trust boundary (Alertmanager webhooks,
MCP tool arguments, probe output) must be scrubbed of credentials before it is
written to PostgreSQL audit/outbox tables or returned to a caller.

The redactors are deterministic: the same input always yields the same output,
so they are safe to apply inside idempotent transactional handlers.
"""

from __future__ import annotations

import re
from typing import Any

# Bearer / API tokens appearing in Authorization headers or raw text.
BEARER_TOKEN_RE = re.compile(r"Bearer\s+[A-Za-z0-9._\-+/=]{8,}", re.IGNORECASE)
GENERIC_TOKEN_RE = re.compile(
    r"(?:api[_-]?key|token|secret|password|passwd|pwd)\s*[:=]\s*[^\s,;}]+",
    re.IGNORECASE,
)

# PostgreSQL DSN passwords: postgres://user:pass@host/db
POSTGRES_DSN_RE = re.compile(r"(postgres(?:ql)?://[^:/?#]+:)[^/@?#]+(@[^/?#]+)")

# HashiCorp Vault tokens.
VAULT_TOKEN_RE = re.compile(r"hvs\.[A-Za-z0-9]{20,}")

# GitHub tokens (personal access tokens, App tokens, fine-grained PATs).
GITHUB_TOKEN_RE = re.compile(
    r"(?:ghp_[A-Za-z0-9]{36,}|ghs_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,}|"
    r"gho_[A-Za-z0-9]{36,}|ghu_[A-Za-z0-9]{36,})"
)

# AWS access key IDs.
AWS_ACCESS_KEY_RE = re.compile(r"AKIA[0-9A-Z]{16}")

# PEM private key blocks (any algorithm).
PRIVATE_KEY_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
    re.DOTALL,
)

REDACTED = "[REDACTED]"


def _redact(match: re.Match[str]) -> str:
    return REDACTED


def scrub_text(text: str) -> str:
    """Return ``text`` with all known secret patterns replaced by ``[REDACTED]``.

    Patterns redacted:
      * ``Bearer <token>`` authorization values
      * ``postgres://user:password@...`` DSN passwords
      * Vault tokens (``hvs.``)
      * GitHub tokens (``ghp_``, ``ghs_``, ``github_pat_``, ``gho_``, ``ghu_``)
      * AWS access key IDs (``AKIA...``)
      * PEM private key blocks
      * Generic ``key=value`` / ``key: value`` secret-looking assignments
    """
    if not text:
        return text
    redacted = PRIVATE_KEY_BLOCK_RE.sub(_redact, text)
    redacted = BEARER_TOKEN_RE.sub(_redact, redacted)
    redacted = POSTGRES_DSN_RE.sub(r"\1" + REDACTED + r"\2", redacted)
    redacted = VAULT_TOKEN_RE.sub(_redact, redacted)
    redacted = GITHUB_TOKEN_RE.sub(_redact, redacted)
    redacted = AWS_ACCESS_KEY_RE.sub(_redact, redacted)
    redacted = GENERIC_TOKEN_RE.sub(_redact, redacted)
    return redacted


def scrub_dict(data: dict[str, Any]) -> dict[str, Any]:
    """Recursively scrub every string value in a (possibly nested) dict."""
    if not isinstance(data, dict):
        return data  # pragma: no cover - defensive
    scrubbed: dict[str, Any] = {}
    for key, value in data.items():
        if isinstance(value, str):
            scrubbed[key] = scrub_text(value)
        elif isinstance(value, dict):
            scrubbed[key] = scrub_dict(value)
        elif isinstance(value, list):
            scrubbed[key] = [scrub_text(item) if isinstance(item, str) else item for item in value]
        else:
            scrubbed[key] = value
    return scrubbed
