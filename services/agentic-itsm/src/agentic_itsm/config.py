"""Runtime configuration for the agentic-itsm control plane.

All values are loaded from environment variables (sourced at runtime from
``/run/`` tmpfs secret files by the systemd unit) or from sensible defaults.
Nothing is ever hardcoded here.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote, urlsplit

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from agentic_itsm.db.pool import TenantScopedPool


def build_pool(settings: Settings) -> TenantScopedPool:
    """Build a TLS-enforced :class:`TenantScopedPool` from settings.

    pg_hba.conf enforces hostssl, so TLS is always on. Certificate verification
    is mandatory: a CA bundle must be provided via ``itsm_pg_ca_cert``. The pool
    fails closed at startup when verification is enabled without a valid CA bundle
    path, so the control plane never opens an unverified TLS channel to the state
    engine.
    """
    parts = urlsplit(settings.itsm_pg_dsn.get_secret_value())
    database = parts.path.lstrip("/") if parts.path else "itsm"
    if settings.itsm_pg_ssl_verify and not settings.itsm_pg_ca_cert:
        raise ValueError(
            "ITSM_PG_CA_CERT is required when PostgreSQL TLS verification is enabled; "
            "refusing to start without a trust anchor"
        )
    ca_path = Path(settings.itsm_pg_ca_cert) if settings.itsm_pg_ca_cert else None
    if ca_path is not None and not ca_path.exists():
        raise ValueError(f"PostgreSQL CA bundle not found: {settings.itsm_pg_ca_cert}")
    return TenantScopedPool(
        host=parts.hostname or "127.0.0.1",
        port=parts.port or 5432,
        user=unquote(parts.username or "itsm_app"),
        password=unquote(parts.password or ""),
        database=database,
        ssl_verify=settings.itsm_pg_ssl_verify,
        ca_file=ca_path,
    )


class Settings(BaseSettings):
    """Control-plane configuration.

    ``ITSM_*`` environment variables override the defaults below. In production
    they are injected by the systemd unit's ``EnvironmentFile``, whose contents
    are rendered from Vault/tmpfs and never written to disk.
    """

    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    # PostgreSQL 17 + pgvector data source name (TLS, scram-sha-256).
    itsm_pg_dsn: SecretStr

    # Require certificate verification for the PostgreSQL TLS channel. Fail closed
    # at startup when enabled without a valid CA bundle (itsm_pg_ca_cert).
    itsm_pg_ssl_verify: bool = True

    # Path to the CA bundle used to verify the PostgreSQL server certificate.
    # Provisioned by the itsm_controlplane role into tmpfs and injected via the
    # systemd EnvironmentFile; mandatory for production deployments.
    itsm_pg_ca_cert: str | None = None

    # JWT signing/verification secret (HS256) or asymmetric public key material.
    itsm_jwt_secret: SecretStr
    itsm_jwt_algorithm: str = "HS256"

    # Bearer token required on the Alertmanager webhook ingress.
    itsm_webhook_bearer_token: SecretStr

    # Prometheus-compatible query API used by deterministic probes.
    prometheus_url: str = Field(
        default="http://127.0.0.1:8428/api/v1/query",
        description="Prometheus/VictoriaMetrics query API used by verification probes.",
    )

    # Bind address / port for the control-plane HTTP service.
    # Defaults to loopback-only; production deployments override via the systemd
    # EnvironmentFile provisioned by the itsm_controlplane role (never committed).
    bind_host: str = "127.0.0.1"
    bind_port: int = 8420

    # Outbox polling defaults.
    outbox_batch_size: int = 50
    outbox_poll_interval_seconds: float = 2.0
    max_verification_attempts: int = 5

    # Local LLM (llama.cpp via the orchestrator gateway) used for triage diagnosis.
    # The gateway listens on 127.0.0.1:8010 (local HTTP) on the AI host and on
    # 10.0.8.5:8443 (remote HTTPS) reachable from VLAN 2 peers such as itsm-pg-01.
    # Remote access requires TLS (gateway-ca.crt) and a bearer token.
    llm_base_url: str = Field(
        default="http://127.0.0.1:8010/v1",
        description="Base URL of the OpenAI-compatible chat completions endpoint (no trailing slash).",
    )
    llm_ca_cert: str | None = Field(
        default=None,
        description="Path to the gateway CA cert for TLS verification of remote LLM endpoint.",
    )
    llm_bearer_token: SecretStr | None = Field(
        default=None,
        description="Bearer token for authenticating to the remote LLM endpoint.",
    )
    llm_model: str = Field(
        default="engineering/ornith15",
        description="Model name used for triage diagnosis.",
    )
    llm_timeout_seconds: float = Field(
        default=45.0,
        description="Timeout in seconds for LLM chat completions requests.",
    )
    llm_verify_ssl: bool = Field(
        default=True,
        description="Whether to verify TLS certificates for the LLM endpoint. "
        "Set to false when connecting through an SSH tunnel to 127.0.0.1.",
    )

    # Triage limits.
    triage_max_context_chars: int = Field(
        default=4000,
        description="Hard character cap on diagnostic context sent to the LLM.",
    )
    triage_dry_run: bool = Field(
        default=False,
        description="When true, log remediation actions without mutating state. "
        "Set to true on hosts that do not run the allowlisted systemd units locally.",
    )

    # Remote execution target for allowlisted remediations on ai-5820-01.
    # When set, the executor runs allowlisted systemctl actions over SSH as the
    # locked-down itsm-exec user instead of invoking systemctl locally.
    ai_host_ssh_target: str | None = Field(
        default=None,
        description="SSH target for remote remediation (e.g. itsm-exec@10.0.8.5). "
        "When set, executor runs allowlisted systemctl actions over SSH instead of locally.",
    )
    ai_host_ssh_key_path: str = Field(
        default="/etc/agentic-itsm/itsm-exec_id_ed25519",
        description="Path to the Ed25519 SSH private key used for remote execution "
        "(mode 0600, owned by the service user).",
    )
    ai_host_ssh_known_hosts: str | None = Field(
        default=None,
        description="Optional path to a pinned known_hosts file for the AI host. "
        "When set, StrictHostKeyChecking=yes is used with this file; otherwise "
        "StrictHostKeyChecking=accept-new is used.",
    )

    # Tenant the triager polls for agent.triage.requested outbox events.
    itsm_triage_tenant_id: str = Field(
        default="default",
        description="Tenant ID the triager worker polls for pending triage requests.",
    )

    # Tenant the verifier polls for controlplane.verification.requested events.
    # When set, the verifier uses tenant-scoped polling (tenant_tx) instead of
    # cross-tenant polling (system_outbox_tx), which is required when the verifier
    # role does not have BYPASSRLS.
    itsm_controlplane_verifier_tenant_id: str = Field(
        default="default",
        description="Tenant ID the verifier polls for pending verification requests.",
    )

    # ------------------------------------------------------------------ console
    # Human operator console (``/console``) security settings. All secrets are
    # injected at runtime from Vault/tmpfs via the systemd EnvironmentFile and
    # are never defaulted or committed.

    console_admin_username: str = Field(
        default="admin",
        description="Username for the human operator console login.",
    )
    console_password_hash: SecretStr | None = Field(
        default=None,
        description="PBKDF2 password hash for the console admin (Vault/tmpfs only).",
    )
    console_session_secret: SecretStr | None = Field(
        default=None,
        description="Signing secret for console session cookies (Vault/tmpfs only).",
    )
    console_default_tenant: str = Field(
        default="homelab-prod",
        description="Default tenant scoped to the operator console /metrics.",
    )


def load_settings() -> Settings:
    """Load settings from the environment (no defaults for secrets)."""
    return Settings()  # type: ignore[call-arg]
