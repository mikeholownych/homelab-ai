"""Allowlisted remediation executor for the triage worker.

Every action maps to a typed :class:`RemediationAction` enum and an allowlisted
target. Raw shell execution is never used: systemd units are started with an
explicit argument list (no ``shell=True``). All mutating actions require an
active, unexpired fencing token validated through the repository.
"""

from __future__ import annotations

import logging
import re
import subprocess
from enum import StrEnum

from agentic_itsm.config import Settings
from agentic_itsm.db.repository import (
    FencingTokenInvalidError,
    ITSMRepository,
)

logger = logging.getLogger("agentic_itsm.executor")

# SSH options applied to every remote remediation call. BatchMode=yes prevents
# interactive password prompts, ConnectTimeout=10 bounds the call, and the
# host key is either pinned via known_hosts or accepted on first use.
SSH_OPTIONS: list[str] = [
    "-o",
    "BatchMode=yes",
    "-o",
    "ConnectTimeout=10",
]

# Systemd units the executor is allowed to restart or reload. These are the same
# operational units the verifier probes, so restarting them is a safe, audited
# operational action rather than an arbitrary shell command.
WORKER_UNIT_ALLOWLIST: frozenset[str] = frozenset(
    {
        "aihost-llama-gpu0.service",
        "aihost-strata-worker.service",
        "aihost-orchestrator-gateway.service",
    }
)

# Strict unit-name regex: rejects shell metacharacters, absolute paths, and
# anything that is not a simple systemd unit name.
UNIT_NAME_RE = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?\.(service|timer|socket)$")


class RemediationAction(StrEnum):
    """Strict allowlist of remediation actions the executor may perform."""

    NOOP_OBSERVE = "noop_observe"
    """Record the hypothesis and run a verification probe without mutating state."""
    RESTART_WORKER_UNIT = "restart_worker_unit"
    """Restart an allowlisted worker container/systemd unit."""
    DRAIN_AND_SAFE_SWAP = "drain_and_safe_swap"
    """Invoke the repo's existing safe drain/reload hook (systemctl reload)."""
    ESCALATE_HUMAN = "escalate_human"
    """Immediately escalate; root cause requires config/code or human intervention."""


class RemediationExecutor:
    """Executes allowlisted remediations behind a fencing token."""

    def __init__(self, settings: Settings, repository: ITSMRepository) -> None:
        self._settings = settings
        self._repository = repository
        self._ssh_target = settings.ai_host_ssh_target
        self._ssh_key_path = settings.ai_host_ssh_key_path
        self._ssh_known_hosts = settings.ai_host_ssh_known_hosts
        self._use_remote = bool(self._ssh_target)

    async def execute(
        self,
        *,
        tenant_id: str,
        resource_id: str,
        action: RemediationAction,
        target_unit: str,
        fencing_token: int,
    ) -> None:
        """Execute an allowlisted remediation action.

        Validates the fencing token and target before any mutation. Raises
        :class:`FencingTokenInvalidError` if the token is stale.
        """
        # 1. Fencing token must be active before any mutating action.
        if action in (
            RemediationAction.RESTART_WORKER_UNIT,
            RemediationAction.DRAIN_AND_SAFE_SWAP,
        ):
            valid = await self._repository.validate_fencing_token(
                tenant_id=tenant_id,
                resource_id=resource_id,
                fencing_token=fencing_token,
            )
            if not valid:
                raise FencingTokenInvalidError(
                    f"fencing token {fencing_token} is not active for resource {resource_id}"
                )

        # 2. NOOP_OBSERVE and ESCALATE_HUMAN do not mutate state through the
        #    executor; they are terminal observations handled by the triager.
        if action == RemediationAction.NOOP_OBSERVE:
            logger.info(
                "noop_observe resource=%s target=%s", resource_id, target_unit
            )
            return
        if action == RemediationAction.ESCALATE_HUMAN:
            logger.info(
                "escalate_human resource=%s target=%s", resource_id, target_unit
            )
            return

        # Validate target unit against a strict regex AND the allowlist.
        if not UNIT_NAME_RE.match(target_unit):
            raise ValueError(f"target unit rejected (invalid name): {target_unit!r}")
        if target_unit not in WORKER_UNIT_ALLOWLIST:
            raise ValueError(f"target unit rejected (not allowlisted): {target_unit!r}")

        if self._settings.triage_dry_run:
            logger.info(
                "dry_run would execute %s on %s (fencing_token=%s)",
                action.value,
                target_unit,
                fencing_token,
            )
            return

        if action == RemediationAction.RESTART_WORKER_UNIT:
            self._restart_unit(target_unit)
        elif action == RemediationAction.DRAIN_AND_SAFE_SWAP:
            self._drain_and_safe_swap(target_unit)
        else:  # pragma: no cover - unreachable due to StrEnum
            raise ValueError(f"unknown remediation action: {action!r}")

    # ------------------------------------------------------------------ actions

    def _ssh_command(self, action: str, unit: str) -> list[str]:
        """Build the SSH command used to run an allowlisted systemctl action.

        Connects as the locked-down ``itsm-exec`` user on ``AI_HOST_SSH_TARGET``
        and runs ``sudo systemctl <action> <unit>``. ``sudo`` is restricted by
        ``/etc/sudoers.d/itsm-exec`` on the AI host to the exact allowlisted
        units/actions, so the SSH key never holds broad root privileges.

        Never uses ``shell=True``: every argument is passed as a separate list
        element and the unit name has already been regex/allowlist validated.
        """
        ssh_args: list[str] = [
            "ssh",
        ]
        ssh_args.extend(SSH_OPTIONS)
        if self._ssh_known_hosts:
            ssh_args.extend(["-o", "UserKnownHostsFile=" + self._ssh_known_hosts])
            ssh_args.extend(["-o", "StrictHostKeyChecking=yes"])
        else:
            ssh_args.extend(["-o", "StrictHostKeyChecking=accept-new"])
        if self._ssh_key_path:
            ssh_args.extend(["-i", self._ssh_key_path])
        # The itsm-exec user is not root; sudo performs the allowlisted action.
        remote_cmd = ["sudo", "systemctl", action, unit]
        target = self._ssh_target
        if target is None:
            raise ValueError("AI_HOST_SSH_TARGET is not set; cannot run remote remediation")
        return ssh_args + [target] + remote_cmd

    def _run_systemctl(self, action: str, unit: str) -> subprocess.CompletedProcess[str]:
        """Run ``systemctl <action> <unit>`` locally or over SSH (no shell=True)."""
        if self._use_remote:
            cmd = self._ssh_command(action, unit)
            logger.info(
                "remote %s %s via ssh %s",
                action,
                unit,
                self._ssh_target,
            )
        else:
            cmd = ["systemctl", action, unit]
            logger.info("local %s %s", action, unit)
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def _restart_unit(self, unit: str) -> None:
        """Restart an allowlisted systemd unit (no shell=True)."""
        completed = self._run_systemctl("restart", unit)
        if completed.returncode != 0:
            logger.warning(
                "systemctl restart %s failed rc=%s stderr=%s",
                unit,
                completed.returncode,
                completed.stderr.strip(),
            )

    def _drain_and_safe_swap(self, unit: str) -> None:
        """Reload the gateway unit: the repo's existing safe drain/reload hook.

        ``systemctl reload`` is idempotent and safe; the gateway applies new
        state without dropping in-flight work. This reuses the repo's existing
        safe mechanism rather than inventing a raw shell command.
        """
        completed = self._run_systemctl("reload", unit)
        if completed.returncode != 0:
            logger.warning(
                "systemctl reload %s failed rc=%s stderr=%s",
                unit,
                completed.returncode,
                completed.stderr.strip(),
            )
