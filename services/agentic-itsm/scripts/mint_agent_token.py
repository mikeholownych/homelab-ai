#!/usr/bin/env python3
"""Mint a short-lived, role-scoped JWT for an agentic-itsm agent harness.

Reads ``ITSM_JWT_SECRET`` from the environment or the control-plane runtime
env file (``/run/aihost-controlplane/agentic-itsm.env``). Prints only the
signed JWT to stdout so automation wrappers can inject it dynamically:

    Authorization: Bearer <TOKEN>

Claims match ``agentic_itsm.security.auth`` exactly: ``sub`` (agent_id),
``tenant_id``, ``role``, and ``exp``. Valid roles: observer, remediator,
deployer, triage, verifier, migrator, app.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

import jwt

DEFAULT_ENV_FILE = Path("/run/aihost-controlplane/agentic-itsm.env")
VALID_ROLES = frozenset(
    {"observer", "remediator", "deployer", "triage", "verifier", "migrator", "app"}
)
DEFAULT_TENANT_ID = "homelab-prod"
DEFAULT_TTL_MINUTES = 60


def load_jwt_secret() -> str:
    """Resolve ITSM_JWT_SECRET from the environment or the tmpfs env file."""
    secret = os.environ.get("ITSM_JWT_SECRET")
    if secret:
        return secret

    env_file = Path(os.environ.get("ITSM_CONTROL_PLANE_ENV_FILE", DEFAULT_ENV_FILE))
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("ITSM_JWT_SECRET="):
                return line.split("=", 1)[1].strip()

    sys.stderr.write(
        "error: ITSM_JWT_SECRET not set and not found in "
        f"{env_file}\n"
    )
    raise SystemExit(2)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Mint a short-lived role-scoped agentic-itsm JWT."
    )
    parser.add_argument(
        "--tenant-id",
        default=DEFAULT_TENANT_ID,
        help=f"tenant claim (default: {DEFAULT_TENANT_ID})",
    )
    parser.add_argument(
        "--agent-id",
        required=True,
        help="agent/slug identifier (becomes the `sub` claim)",
    )
    parser.add_argument(
        "--role",
        required=True,
        choices=sorted(VALID_ROLES),
        help="agent role claim",
    )
    parser.add_argument(
        "--ttl-minutes",
        type=int,
        default=DEFAULT_TTL_MINUTES,
        help=f"token lifetime in minutes (default: {DEFAULT_TTL_MINUTES})",
    )
    args = parser.parse_args()

    if args.ttl_minutes <= 0:
        sys.stderr.write("error: --ttl-minutes must be positive\n")
        return 2

    secret = load_jwt_secret()
    now = int(time.time())
    payload = {
        "sub": args.agent_id,
        "tenant_id": args.tenant_id,
        "role": args.role,
        "iat": now,
        "exp": now + args.ttl_minutes * 60,
    }
    token = jwt.encode(payload, secret, algorithm="HS256")
    # jwt.encode returns str in PyJWT >= 2.0
    if isinstance(token, bytes):  # pragma: no cover - older PyJWT
        token = token.decode("utf-8")
    print(token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
