"""Human operator console routes (``/console``).

Server-rendered dark-mode UI powered by Jinja2 templates plus vanilla
JavaScript (``fetch`` + ``EventSource``) -- zero external CDNs.

All state transitions (approve / deny) are:

* atomic (single DB transaction),
* guarded (require a specific current incident status),
* idempotent (deterministic ``idempotency_key`` per incident + action),
* CSRF-protected (mandatory ``X-CSRF-Token`` on every ``POST``).

The FastAPI app here is mounted by :mod:`agentic_itsm.main` at ``/console``.
"""

from __future__ import annotations

import asyncio
import hmac
import json
from pathlib import Path
from typing import Any, cast
from uuid import UUID

from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Request,
    status,
)
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates

from agentic_itsm.config import Settings
from agentic_itsm.console.security import (
    CSRF_FORM_FIELD,
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    SESSION_MAX_AGE,
    decode_session,
    encode_session,
    new_csrf_token,
    verify_password,
)
from agentic_itsm.db.repository import ITSMRepository
from agentic_itsm.domain.errors import ITSMProblemDetailError
from agentic_itsm.domain.models import IncidentStatus
from agentic_itsm.observability.metrics import record_console_approval

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

console_app = FastAPI(title="agentic-itsm operator console")

# ------------------------------------------------------------------ wiring

_settings: Settings | None = None
_repository: ITSMRepository | None = None


def bind(settings: Settings, repository: ITSMRepository) -> None:
    """Bind the live settings/repository (called from :mod:`agentic_itsm.main`)."""
    global _settings, _repository
    _settings = settings
    _repository = repository


def get_settings() -> Settings:
    if _settings is None:
        raise RuntimeError("console not bound to settings")
    return _settings


def get_repository() -> ITSMRepository:
    if _repository is None:
        raise RuntimeError("console not bound to repository")
    return _repository


# --------------------------------------------------------------- auth / csrf

def _session_secret(settings: Settings) -> str:
    if settings.console_session_secret is None:
        raise HTTPException(status_code=500, detail="console session secret not configured")
    return settings.console_session_secret.get_secret_value()


def _password_hash(settings: Settings) -> str:
    if settings.console_password_hash is None:
        raise HTTPException(status_code=500, detail="console password hash not configured")
    return settings.console_password_hash.get_secret_value()


async def optional_user(
    request: Request, settings: Settings = Depends(get_settings)
) -> dict[str, Any] | None:
    """Return the decoded session dict, or ``None`` when not authenticated."""
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        return None
    return decode_session(_session_secret(settings), token)


def _expected_csrf(request: Request, session: dict[str, Any] | None) -> str | None:
    if session is not None:
        return str(session.get("csrf_token", ""))
    return request.cookies.get("itsm_csrf")


async def enforce_csrf(
    request: Request,
    session: dict[str, Any] | None = Depends(optional_user),
) -> None:
    """Reject state-changing POSTs without a valid CSRF token (403)."""
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return
    expected = _expected_csrf(request, session)
    if not expected:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="csrf token missing")
    submitted = request.headers.get(CSRF_HEADER_NAME)
    if submitted is None:
        form = await request.form()
        submitted = cast(str | None, form.get(CSRF_FORM_FIELD))
    if not submitted or not hmac.compare_digest(str(submitted), expected):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="invalid csrf token")


def require_user(
    session: dict[str, Any] | None = Depends(optional_user),
) -> dict[str, Any]:
    if session is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required")
    return session


# --------------------------------------------------------------- login

@console_app.get(
    "/login", response_class=HTMLResponse, response_model=None
)
async def login_get(
    request: Request, settings: Settings = Depends(get_settings)
) -> HTMLResponse | RedirectResponse:
    session = await optional_user(request, settings)
    if session is not None:
        return RedirectResponse("/console", status_code=status.HTTP_302_FOUND)
    csrf_token = new_csrf_token()
    response = TEMPLATES.TemplateResponse(
        request, "login.html", {"csrf_token": csrf_token}
    )
    response.set_cookie(
        "itsm_csrf",
        csrf_token,
        httponly=False,
        samesite="strict",
        path="/",
        max_age=SESSION_MAX_AGE,
    )
    return response


@console_app.post("/login", response_class=RedirectResponse)
async def login_post(
    request: Request,
    settings: Settings = Depends(get_settings),
    _csrf: None = Depends(enforce_csrf),
) -> RedirectResponse:
    session = await optional_user(request, settings)
    if session is not None:
        return RedirectResponse("/console", status_code=status.HTTP_302_FOUND)
    form = await request.form()
    username = str(form.get("username", ""))
    password = str(form.get("password", ""))
    if (
        username != settings.console_admin_username
        or not verify_password(password, _password_hash(settings))
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid credentials")
    new_session: dict[str, Any] = {
        "username": username,
        "tenant_id": settings.console_default_tenant,
        "csrf_token": new_csrf_token(),
    }
    response = RedirectResponse("/console", status_code=status.HTTP_302_FOUND)
    response.set_cookie(
        SESSION_COOKIE_NAME,
        encode_session(_session_secret(settings), new_session),
        httponly=True,
        samesite="strict",
        path="/",
        max_age=SESSION_MAX_AGE,
    )
    response.delete_cookie("itsm_csrf", path="/")
    return response


@console_app.post("/logout", response_class=RedirectResponse)
async def logout(
    session: dict[str, Any] = Depends(require_user),
    _csrf: None = Depends(enforce_csrf),
) -> RedirectResponse:
    response = RedirectResponse("/console/login", status_code=status.HTTP_302_FOUND)
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    response.delete_cookie("itsm_csrf", path="/")
    return response


# --------------------------------------------------------------- console root

@console_app.get(
    "", response_class=HTMLResponse, response_model=None
)
@console_app.get("/", response_class=HTMLResponse, response_model=None)
async def console_root(
    request: Request,
    session: dict[str, Any] | None = Depends(optional_user),
    repo: ITSMRepository = Depends(get_repository),
    settings: Settings = Depends(get_settings),
) -> HTMLResponse | RedirectResponse:
    if session is None:
        return RedirectResponse("/console/login", status_code=status.HTTP_302_FOUND)
    tenant_id = str(session.get("tenant_id") or settings.console_default_tenant)
    escalated = await repo.list_incidents_by_statuses(
        tenant_id=tenant_id, statuses=[IncidentStatus.ESCALATED]
    )
    active = await repo.list_incidents_by_statuses(
        tenant_id=tenant_id,
        statuses=[
            IncidentStatus.DETECTED,
            IncidentStatus.INVESTIGATING,
            IncidentStatus.LEASE_ACQUIRED,
            IncidentStatus.REMEDIATING,
            IncidentStatus.VERIFYING,
        ],
    )
    closed = await repo.list_incidents_by_statuses(
        tenant_id=tenant_id, statuses=[IncidentStatus.CLOSED]
    )
    return TEMPLATES.TemplateResponse(
        request,
        "console.html",
        {
            "username": session.get("username"),
            "tenant_id": tenant_id,
            "escalated": escalated,
            "active": active,
            "closed": closed,
            "csrf_token": session.get("csrf_token") or new_csrf_token(),
        },
    )


# --------------------------------------------------------------- incident detail

async def _incident_dashboard(
    repo: ITSMRepository, tenant_id: str, incident_id: UUID
) -> dict[str, Any]:
    """Projection plus live fencing token and recent audit trail for one incident."""
    projection = await repo.get_bounded_incident_projection(
        tenant_id=tenant_id, incident_id=incident_id
    )
    if projection is None:
        return {"status": "unknown", "summary_bounded": "", "recent_actions": 0,
                "fencing_token": None, "recent_audits": []}
    data: dict[str, Any] = {
        "status": projection.status.value,
        "summary_bounded": projection.summary_bounded,
        "recent_actions": projection.recent_actions,
        "fencing_token": None,
        "recent_audits": [],
    }
    pool = getattr(repo, "_pool", None)
    if pool is None:
        return data
    async with pool.tenant_tx(tenant_id) as conn:
        token = await conn.fetchval(
            """
            SELECT fencing_token FROM resource_leases
            WHERE tenant_id = $1 AND released_at IS NULL AND expires_at > now()
            ORDER BY acquired_at DESC LIMIT 1
            """,
            tenant_id,
        )
        data["fencing_token"] = int(token) if token is not None else None
        audits = await conn.fetch(
            """
            SELECT created_at, actor, action, payload
            FROM audit_events
            WHERE tenant_id = $1 AND payload ? 'incident_id'
              AND (payload->>'incident_id')::uuid = $2
            ORDER BY created_at DESC
            LIMIT 5
            """,
            tenant_id,
            incident_id,
        )
        data["recent_audits"] = [
            {
                "created_at": str(a["created_at"]),
                "actor": a["actor"],
                "action": a["action"],
                "payload": a["payload"],
            }
            for a in audits
        ]
    return data


@console_app.get("/incidents/{incident_id}", response_class=HTMLResponse)
async def incident_detail(
    incident_id: str,
    request: Request,
    session: dict[str, Any] = Depends(require_user),
    repo: ITSMRepository = Depends(get_repository),
) -> HTMLResponse:
    try:
        parsed = UUID(incident_id)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="incident not found"
        ) from None
    dashboard = await _incident_dashboard(repo, cast(str, session.get("tenant_id")), parsed)
    if dashboard is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="incident not found")
    return TEMPLATES.TemplateResponse(
        request,
        "incident.html",
        {
            "incident_id": str(parsed),
            "dashboard": dashboard,
            "csrf_token": session.get("csrf_token") or new_csrf_token(),
            "stream_url": f"/console/incidents/{parsed}/stream",
        },
    )


@console_app.get(
    "/incidents/{incident_id}/stream", response_class=StreamingResponse
)
async def incident_stream(
    incident_id: str,
    request: Request,
    session: dict[str, Any] = Depends(require_user),
    repo: ITSMRepository = Depends(get_repository),
) -> StreamingResponse:
    try:
        parsed = UUID(incident_id)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="incident not found"
        ) from None

    async def event_stream() -> Any:
        last_payload: str | None = None
        try:
            while True:
                if await request.is_disconnected():
                    break
                dashboard = await _incident_dashboard(
                    repo, cast(str, session.get("tenant_id")), parsed
                )
                if dashboard is None:
                    yield "event: error\ndata: {\"error\": \"not found\"}\n\n"
                    break
                payload = json.dumps(dashboard, default=str)
                if payload != last_payload:
                    yield f"data: {payload}\n\n"
                    last_payload = payload
                await asyncio.sleep(2)
        except asyncio.CancelledError:  # pragma: no cover - client disconnect
            pass

    return StreamingResponse(event_stream(), media_type="text/event-stream")


# --------------------------------------------------------------- approve / deny

async def _parse_body(request: Request) -> dict[str, str]:
    """Read JSON body, falling back to form fields (cached if already read)."""
    try:
        data = await request.json()
        return {k: str(v) for k, v in data.items()}
    except Exception:  # noqa: BLE001 - defensive blind except is intentional
        form = await request.form()
        return {k: str(v) for k, v in form.items()}


@console_app.post("/incidents/{incident_id}/approve", response_class=JSONResponse)
async def approve_incident(
    incident_id: str,
    request: Request,
    session: dict[str, Any] = Depends(require_user),
    repo: ITSMRepository = Depends(get_repository),
    settings: Settings = Depends(get_settings),
    _csrf: None = Depends(enforce_csrf),
) -> JSONResponse:
    try:
        parsed = UUID(incident_id)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="incident not found"
        ) from None
    body = await _parse_body(request)
    operator_note = str(body.get("operator_note", "") or "")
    extra_attempts = int(str(body.get("extra_attempts", "1") or "1"))
    idempotency_key = str(body.get("idempotency_key") or f"console:approve:{incident_id}")
    try:
        await repo.approve_escalated_incident(
            tenant_id=cast(str, session.get("tenant_id")),
            incident_id=parsed,
            operator_id=str(
                session.get("agent_id", session.get("username", "operator"))
            ),
            operator_note=operator_note,
            extra_attempts=extra_attempts,
            idempotency_key=idempotency_key,
        )
    except ITSMProblemDetailError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "detail": exc.detail,
                "error_code": exc.error_code.value if exc.error_code is not None else "unknown",
            },
        )
    record_console_approval("approved")
    return JSONResponse(
        {"status": "ok", "decision": "approved", "incident_id": str(parsed)}
    )


@console_app.post("/incidents/{incident_id}/deny", response_class=JSONResponse)
async def deny_incident(
    incident_id: str,
    request: Request,
    session: dict[str, Any] = Depends(require_user),
    repo: ITSMRepository = Depends(get_repository),
    _csrf: None = Depends(enforce_csrf),
) -> JSONResponse:
    try:
        parsed = UUID(incident_id)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="incident not found"
        ) from None
    body = await _parse_body(request)
    denial_reason = str(body.get("denial_reason", "") or "")
    idempotency_key = str(body.get("idempotency_key") or f"console:deny:{incident_id}")
    try:
        await repo.deny_and_close_incident(
            tenant_id=cast(str, session.get("tenant_id")),
            incident_id=parsed,
            operator_id=str(
                session.get("agent_id", session.get("username", "operator"))
            ),
            denial_reason=denial_reason,
            idempotency_key=idempotency_key,
        )
    except ITSMProblemDetailError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "detail": exc.detail,
                "error_code": exc.error_code.value if exc.error_code is not None else "unknown",
            },
        )
    record_console_approval("denied")
    return JSONResponse(
        {"status": "ok", "decision": "denied", "incident_id": str(parsed)}
    )
