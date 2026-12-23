"""Tests for the human operator console (/console) and Prometheus /metrics.

Covers:

* console: unauthenticated redirect, valid login cookie issuance, invalid
  password 401, missing CSRF 403, ESCALATED -> DETECTED approval with outbox
  emission, ESCALATED -> CLOSED denial, incident detail + SSE stream.
* metrics: GET /metrics returns valid Prometheus exposition with the expected
  itsm_* series.

The repository is an in-memory double so no real PostgreSQL is required.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from agentic_itsm.config import Settings
from agentic_itsm.console.security import SESSION_COOKIE_NAME, encode_session, hash_password
from agentic_itsm.db.repository import BoundedIncidentProjection
from agentic_itsm.domain.errors import ITSMErrorCode, ITSMProblemDetailError
from agentic_itsm.domain.models import IncidentStatus
from agentic_itsm.main import build_app
from agentic_itsm.observability import metrics as metrics_module

USERNAME = "admin"
PASSWORD = "op-secret-123"
TENANT_ID = "homelab-prod"
SESSION_SECRET = "session-secret-test-do-not-commit"


class FakeRepository:
    """In-memory double implementing the console-facing repository methods."""

    def __init__(self, pool=None) -> None:
        self.incidents: dict[str, dict] = {}
        self.outbox: list[dict] = []
        self.audit: list[dict] = []

    # -- helpers -----------------------------------------------------------

    def _proj(self, inc: dict) -> BoundedIncidentProjection:
        return BoundedIncidentProjection(
            incident_id=UUID(inc["id"]),
            tenant_id=inc["tenant_id"],
            status=IncidentStatus(inc["status"]),
            fingerprint=inc["fingerprint"],
            summary_bounded=inc["summary_bounded"],
            recent_actions=int(inc.get("recent_actions", 0)),
        )

    def _put(self, inc: dict) -> None:
        self.incidents[str(inc["id"])] = inc

    # -- repository methods ------------------------------------------------

    async def list_incidents_by_statuses(
        self, *, tenant_id: str, statuses: list[IncidentStatus], limit: int = 25
    ) -> list[BoundedIncidentProjection]:
        wanted = {s.value for s in statuses}
        return [
            self._proj(inc)
            for inc in self.incidents.values()
            if inc["tenant_id"] == tenant_id and inc["status"] in wanted
        ][:limit]

    async def get_bounded_incident_projection(
        self, *, tenant_id: str, incident_id: UUID
    ) -> BoundedIncidentProjection | None:
        inc = self.incidents.get(str(incident_id))
        if inc is None or inc["tenant_id"] != tenant_id:
            return None
        return self._proj(inc)

    async def approve_escalated_incident(
        self,
        *,
        tenant_id: str,
        incident_id: UUID,
        operator_id: str,
        operator_note: str,
        extra_attempts: int,
        idempotency_key: str,
    ) -> None:
        inc = self.incidents.get(str(incident_id))
        if (
            inc is None
            or inc["tenant_id"] != tenant_id
            or inc["status"] != IncidentStatus.ESCALATED.value
        ):
            raise ITSMProblemDetailError(
                status_code=409,
                title="Invalid state transition",
                detail="incident is not ESCALATED",
                error_code=ITSMErrorCode.INVALID_STATE_TRANSITION,
            )
        inc["status"] = IncidentStatus.DETECTED.value
        inc["attempt_count"] = int(inc.get("attempt_count", 0)) + extra_attempts
        inc["summary_bounded"] = (inc["summary_bounded"] + " " + operator_note)[:2400]
        self.outbox.append(
            {
                "tenant_id": tenant_id,
                "aggregate": "incident",
                "aggregate_id": incident_id,
                "type": "agent.triage.requested",
                "payload": {"incident_id": str(incident_id), "status": "DETECTED"},
                "status": "PENDING",
            }
        )
        self.audit.append(
            {
                "tenant_id": tenant_id,
                "actor": f"human:{operator_id}",
                "actor_agent_id": f"human:{operator_id}",
                "actor_role": "approver",
                "action": "incident.human.approved",
                "payload": {"operator_note": operator_note},
            }
        )

    async def deny_and_close_incident(
        self,
        *,
        tenant_id: str,
        incident_id: UUID,
        operator_id: str,
        denial_reason: str,
        idempotency_key: str,
    ) -> None:
        inc = self.incidents.get(str(incident_id))
        if (
            inc is None
            or inc["tenant_id"] != tenant_id
            or inc["status"] not in {"ESCALATED", "DETECTED", "INVESTIGATING"}
        ):
            raise ITSMProblemDetailError(
                status_code=409,
                title="Invalid state transition",
                detail="incident is not in a deniable state",
                error_code=ITSMErrorCode.INVALID_STATE_TRANSITION,
            )
        inc["status"] = IncidentStatus.CLOSED.value
        self.audit.append(
            {
                "tenant_id": tenant_id,
                "actor": f"human:{operator_id}",
                "actor_agent_id": f"human:{operator_id}",
                "actor_role": "approver",
                "action": "incident.human.denied",
                "payload": {"denial_reason": denial_reason},
            }
        )

    async def get_controlplane_metrics_snapshot(self, *, tenant_id: str) -> dict:
        return {
            "incidents_by_status": {"ESCALATED": 1, "CLOSED": 2},
            "active_leases": {"unset": 1},
            "outbox_events": {
                "agent.triage.requested": {"PENDING": 1},
                "human.escalation": {"PENDING": 1},
            },
            "fencing_token_latest": 9,
            "verification_outcomes": {"passed": 2, "failed": 1, "escalated": 0},
        }


@pytest.fixture
def settings() -> Settings:
    return Settings(
        itsm_pg_dsn=SecretStr(
            "postgresql://itsm_app:pw@127.0.0.1:5432/itsm?sslmode=require"
        ),
        itsm_jwt_secret=SecretStr("jwt-secret"),
        itsm_webhook_bearer_token=SecretStr("webhook-token"),
        console_password_hash=SecretStr(hash_password(PASSWORD)),
        console_session_secret=SecretStr(SESSION_SECRET),
        console_default_tenant=TENANT_ID,
    )


@pytest.fixture
def repo() -> FakeRepository:
    r = FakeRepository()
    r._put(
        {
            "id": str(uuid4()),
            "tenant_id": TENANT_ID,
            "status": IncidentStatus.ESCALATED.value,
            "fingerprint": "alertmanager:HighCpu:ai-5820-01",
            "summary_bounded": "CPU high on ai-5820-01",
            "recent_actions": 4,
            "attempt_count": 4,
        }
    )
    r._put(
        {
            "id": str(uuid4()),
            "tenant_id": TENANT_ID,
            "status": IncidentStatus.DETECTED.value,
            "fingerprint": "alertmanager:MemPressure:ai-5820-01",
            "summary_bounded": "Memory pressure on ai-5820-01",
            "recent_actions": 1,
        }
    )
    r._put(
        {
            "id": str(uuid4()),
            "tenant_id": TENANT_ID,
            "status": IncidentStatus.CLOSED.value,
            "fingerprint": "alertmanager:DiskFull:ai-5820-01",
            "summary_bounded": "Disk full on ai-5820-01",
            "recent_actions": 0,
        }
    )
    return r


def _session_cookie(settings: Settings, csrf_token: str = "test-csrf") -> str:
    session = {"username": USERNAME, "tenant_id": TENANT_ID, "csrf_token": csrf_token}
    return encode_session(settings.console_session_secret.get_secret_value(), session)


@pytest.fixture
def client(settings: Settings, repo: FakeRepository) -> TestClient:
    """Build the control-plane app with a mocked pool and a shared fake repo.

    Both the /metrics route (closure repository) and the /console routes
    (bound via bind_console) delegate to ``repo``.
    """

    class DelegatingRepository:
        def __init__(self, pool) -> None:
            self._repo = repo

        async def get_controlplane_metrics_snapshot(self, *, tenant_id: str) -> dict:
            return await self._repo.get_controlplane_metrics_snapshot(tenant_id=tenant_id)

        async def list_incidents_by_statuses(self, **kwargs):
            return await self._repo.list_incidents_by_statuses(**kwargs)

        async def get_bounded_incident_projection(self, **kwargs):
            return await self._repo.get_bounded_incident_projection(**kwargs)

        async def approve_escalated_incident(self, **kwargs):
            return await self._repo.approve_escalated_incident(**kwargs)

        async def deny_and_close_incident(self, **kwargs):
            return await self._repo.deny_and_close_incident(**kwargs)

    mock_pool = MagicMock()
    mock_pool.open = AsyncMock()
    mock_pool.close = AsyncMock()
    mock_pool.fetchval = AsyncMock(return_value=1)
    mock_pool.pool = mock_pool
    with patch("agentic_itsm.config.build_pool", return_value=mock_pool), patch(
        "agentic_itsm.main.ITSMRepository", DelegatingRepository
    ):
        app = build_app(settings)
    return TestClient(app)


def _first_incident_id(html: str) -> str | None:
    import re

    m = re.search(r'id="card-([0-9a-f-]+)"', html)
    return m.group(1) if m else None


# --------------------------------------------------------------------------- #
# Console: auth
# --------------------------------------------------------------------------- #

def test_console_unauthenticated_redirects(client: TestClient) -> None:
    # TestClient follows redirects, so landing on the login page (200) proves
    # the /console -> /console/login redirect happened.
    resp = client.get("/console")
    assert resp.status_code == 200
    assert resp.url.path == "/console/login"
    assert "Sign in" in resp.text


def test_login_issues_session_cookie(client: TestClient) -> None:
    client.get("/console/login")
    csrf = client.cookies.get("itsm_csrf")
    assert csrf is not None

    resp = client.post(
        "/console/login",
        data={"username": USERNAME, "password": PASSWORD},
        headers={"X-CSRF-Token": csrf},
    )
    # Follows the /console redirect; session cookie must be set by the client.
    assert client.cookies.get(SESSION_COOKIE_NAME) is not None
    assert USERNAME in resp.text


def test_login_rejects_invalid_password(client: TestClient) -> None:
    client.get("/console/login")
    csrf = client.cookies.get("itsm_csrf")
    resp = client.post(
        "/console/login",
        data={"username": USERNAME, "password": "wrong"},
        headers={"X-CSRF-Token": csrf},
    )
    assert resp.status_code == 401


def test_login_rejects_wrong_user(client: TestClient) -> None:
    client.get("/console/login")
    csrf = client.cookies.get("itsm_csrf")
    resp = client.post(
        "/console/login",
        data={"username": "intruder", "password": PASSWORD},
        headers={"X-CSRF-Token": csrf},
    )
    assert resp.status_code == 401


def test_logout_clears_session(client: TestClient, settings: Settings) -> None:
    client.cookies[SESSION_COOKIE_NAME] = _session_cookie(settings)
    resp = client.post(
        "/console/logout",
        headers={"X-CSRF-Token": "test-csrf"},
        follow_redirects=False,
    )
    # Logout returns a 302 and clears the session cookie via Set-Cookie.
    assert resp.status_code == 302
    assert resp.headers["location"].endswith("/console/login")
    set_cookie = resp.headers.get("set-cookie") or ""
    assert "itsm_session" in set_cookie and "Max-Age=0" in set_cookie
    # A client without the session cookie lands on the login page.
    fresh = TestClient(client.app)
    resp = fresh.get("/console")
    assert resp.status_code == 200
    assert resp.url.path == "/console/login"
    assert "Sign in" in resp.text


def test_console_authenticated(client: TestClient, settings: Settings) -> None:
    client.cookies[SESSION_COOKIE_NAME] = _session_cookie(settings)
    resp = client.get("/console")
    assert resp.status_code == 200
    assert USERNAME in resp.text
    assert TENANT_ID in resp.text


def test_missing_csrf_is_403(client: TestClient, settings: Settings) -> None:
    client.cookies[SESSION_COOKIE_NAME] = _session_cookie(settings)
    resp = client.get("/console")
    incident_id = _first_incident_id(resp.text)
    assert incident_id is not None
    resp = client.post(
        f"/console/incidents/{incident_id}/approve",
        json={"operator_note": "no csrf", "idempotency_key": "x"},
    )
    assert resp.status_code == 403


# --------------------------------------------------------------------------- #
# Console: approve / deny
# --------------------------------------------------------------------------- #

def test_approve_escalated_to_detected_emits_outbox(
    client: TestClient, repo: FakeRepository, settings: Settings
) -> None:
    client.cookies[SESSION_COOKIE_NAME] = _session_cookie(settings, "csrf-approve-1")

    resp = client.get("/console")
    incident_id = _first_incident_id(resp.text)
    assert incident_id is not None

    before = [e for e in repo.outbox if e["type"] == "agent.triage.requested"]
    resp = client.post(
        f"/console/incidents/{incident_id}/approve",
        json={
            "operator_note": "Approved: rollback applied.",
            "extra_attempts": 2,
            "idempotency_key": "console:approve-" + incident_id,
        },
        headers={"X-CSRF-Token": "csrf-approve-1"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["decision"] == "approved"

    inc = repo.incidents[incident_id]
    assert inc["status"] == IncidentStatus.DETECTED.value
    assert inc["attempt_count"] == 6  # 4 + 2
    assert "Approved: rollback applied." in inc["summary_bounded"]
    triage = [e for e in repo.outbox if e["type"] == "agent.triage.requested"]
    assert len(triage) == len(before) + 1
    assert triage[-1]["payload"]["incident_id"] == incident_id
    audits = [a for a in repo.audit if a["action"] == "incident.human.approved"]
    assert len(audits) == 1
    assert audits[0]["actor_agent_id"] == f"human:{USERNAME}"
    assert audits[0]["actor_role"] == "approver"


def test_approve_wrong_status_is_409(
    client: TestClient, repo: FakeRepository, settings: Settings
) -> None:
    client.cookies[SESSION_COOKIE_NAME] = _session_cookie(settings, "csrf-x")
    detected = [i for i in repo.incidents.values() if i["status"] == "DETECTED"][0]
    resp = client.post(
        f"/console/incidents/{detected['id']}/approve",
        json={"operator_note": "n", "idempotency_key": "k"},
        headers={"X-CSRF-Token": "csrf-x"},
    )
    assert resp.status_code == 409


def test_deny_escalated_to_closed(
    client: TestClient, repo: FakeRepository, settings: Settings
) -> None:
    client.cookies[SESSION_COOKIE_NAME] = _session_cookie(settings, "csrf-deny-1")
    resp = client.get("/console")
    incident_id = _first_incident_id(resp.text)
    assert incident_id is not None

    resp = client.post(
        f"/console/incidents/{incident_id}/deny",
        json={
            "denial_reason": "Not an outage; expected load test.",
            "idempotency_key": "console:deny-" + incident_id,
        },
        headers={"X-CSRF-Token": "csrf-deny-1"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["decision"] == "denied"
    assert repo.incidents[incident_id]["status"] == IncidentStatus.CLOSED.value
    audits = [a for a in repo.audit if a["action"] == "incident.human.denied"]
    assert len(audits) == 1
    assert audits[0]["actor_role"] == "approver"


# --------------------------------------------------------------------------- #
# Console: incident detail page
# --------------------------------------------------------------------------- #

def test_incident_detail_page(client: TestClient, settings: Settings) -> None:
    client.cookies[SESSION_COOKIE_NAME] = _session_cookie(settings, "csrf-detail")
    resp = client.get("/console")
    incident_id = _first_incident_id(resp.text)
    assert incident_id is not None

    detail = client.get(f"/console/incidents/{incident_id}")
    assert detail.status_code == 200
    assert incident_id in detail.text


# --------------------------------------------------------------------------- #
# Console: incident detail + SSE stream
# --------------------------------------------------------------------------- #

def test_incident_stream_route_registered(client: TestClient) -> None:
    # The SSE stream route is mounted on the console sub-app at /console.
    console_app = None
    for route in client.app.routes:
        if getattr(route, "path", None) == "/console" and getattr(route, "app", None) is not None:
            console_app = route.app
            break
    assert console_app is not None
    paths = {getattr(route, "path", None) for route in console_app.routes}
    assert "/incidents/{incident_id}/stream" in paths


class _FakeRequest:
    """Minimal request stand-in for direct handler invocation."""

    async def is_disconnected(self) -> bool:
        return False


@pytest.mark.asyncio
async def test_incident_stream_emits_sse_data(
    client: TestClient, settings: Settings, repo: FakeRepository
) -> None:
    from starlette.responses import StreamingResponse

    from agentic_itsm.console.routes import incident_stream

    client.cookies[SESSION_COOKIE_NAME] = _session_cookie(settings, "csrf-detail")
    resp = client.get("/console")
    incident_id = _first_incident_id(resp.text)
    assert incident_id is not None

    response = await incident_stream(
        str(incident_id),
        _FakeRequest(),
        session={"username": USERNAME, "tenant_id": TENANT_ID, "csrf_token": "x"},
        repo=repo,
    )
    assert isinstance(response, StreamingResponse)
    assert response.media_type == "text/event-stream"

    # The generator is infinite; take the first data line with a deadline, then
    # close the generator without draining it.
    import asyncio

    async def _first_line() -> str:
        async for item in response.body_iterator:
            return str(item)

    first = await asyncio.wait_for(_first_line(), timeout=5)
    assert first.startswith("data: ")
    await response.body_iterator.aclose()


# --------------------------------------------------------------------------- #
# Metrics
# --------------------------------------------------------------------------- #

def test_metrics_exposition(client: TestClient) -> None:
    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith(
        "text/plain; version=0.0.4; charset=utf-8"
    )
    text = resp.text
    for series in (
        "itsm_webhook_ingested_total",
        "itsm_verification_outcomes_total",
        "itsm_console_approvals_total",
        "itsm_incidents_by_status",
        "itsm_active_leases",
        "itsm_outbox_events_by_status",
        "itsm_fencing_token_latest",
    ):
        assert series in text, f"missing series {series}"
    # Live gauges reflect the snapshot values.
    assert 'itsm_incidents_by_status{status="ESCALATED"} 1.0' in text
    assert 'itsm_incidents_by_status{status="CLOSED"} 2.0' in text
    assert 'itsm_active_leases{action_scope="unset"} 1.0' in text
    assert 'itsm_fencing_token_latest 9.0' in text
    # Verification outcomes are derived from the audit-backed snapshot
    # (multi-process / restart safe), not an in-process increment.
    assert 'itsm_verification_outcomes_total{outcome="passed"} 2.0' in text
    assert 'itsm_verification_outcomes_total{outcome="failed"} 1.0' in text
    assert 'itsm_verification_outcomes_total{outcome="escalated"} 0.0' in text


@pytest.mark.asyncio
async def test_verification_outcomes_derive_from_audit_snapshot_not_in_process(
    settings: Settings,
) -> None:
    """itsm_verification_outcomes_total is derived from the audit-backed
    snapshot, so it reflects outcomes recorded by any OS process without
    requiring an in-process record_verification_outcome() increment.

    Swapping the snapshot's verification_outcomes changes /metrics immediately,
    proving PostgreSQL (not process memory) is the source of truth.
    """
    from agentic_itsm.db.repository import BoundedIncidentProjection
    from agentic_itsm.domain.models import IncidentStatus

    class SnapshotRepo:
        def __init__(self, outcomes: dict[str, int]) -> None:
            self.outcomes = outcomes
            self.incident = BoundedIncidentProjection(
                incident_id=uuid4(),
                tenant_id=settings.console_default_tenant,
                status=IncidentStatus.CLOSED,
                fingerprint="fp",
                summary_bounded="s",
                recent_actions=0,
            )

        async def get_controlplane_metrics_snapshot(
            self, *, tenant_id: str
        ) -> dict[str, object]:
            return {
                "incidents_by_status": {"CLOSED": 1},
                "active_leases": {},
                "outbox_events": {},
                "fencing_token_latest": 0,
                "verification_outcomes": self.outcomes,
            }

        async def get_bounded_incident_projection(
            self, *, tenant_id: str, incident_id: UUID
        ) -> BoundedIncidentProjection | None:
            return self.incident

    repo = SnapshotRepo({"passed": 7, "failed": 3, "escalated": 1})

    snapshot = await repo.get_controlplane_metrics_snapshot(
        tenant_id=settings.console_default_tenant
    )
    metrics_module.refresh_db_gauges(snapshot)
    text = metrics_module.generate_metrics().decode()
    assert 'itsm_verification_outcomes_total{outcome="passed"} 7.0' in text
    assert 'itsm_verification_outcomes_total{outcome="failed"} 3.0' in text
    assert 'itsm_verification_outcomes_total{outcome="escalated"} 1.0' in text

    # Changing the snapshot (simulating another process writing audit_events)
    # is reflected on the next scrape without any in-process increment.
    repo.outcomes = {"passed": 9, "failed": 0, "escalated": 0}
    snapshot = await repo.get_controlplane_metrics_snapshot(
        tenant_id=settings.console_default_tenant
    )
    metrics_module.refresh_db_gauges(snapshot)
    text = metrics_module.generate_metrics().decode()
    assert 'itsm_verification_outcomes_total{outcome="passed"} 9.0' in text
    assert 'itsm_verification_outcomes_total{outcome="failed"} 0.0' in text
    assert 'itsm_verification_outcomes_total{outcome="escalated"} 0.0' in text
