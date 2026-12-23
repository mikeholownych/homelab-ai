-- 001_initial_schema.sql
--
-- Agentic ITSM control plane state engine schema for PostgreSQL 17 + pgvector.
-- Applied by roles/itsm_postgres as the `itsm_migrator` table owner, then least-privilege
-- DML is granted to `itsm_app` (subject to FORCE ROW LEVEL SECURITY).
--
-- Zero secrets appear in this file; role passwords are injected at runtime via the
-- repo Vault/tmpfs mechanism and never committed.

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS vector;

-- Incidents ---------------------------------------------------------------

CREATE TABLE incidents (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id text NOT NULL,
    fingerprint text NOT NULL,
    status text NOT NULL DEFAULT 'OPEN',
    summary text NOT NULL,
    summary_bounded text NOT NULL,
    recent_actions integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT incidents_status_check
        CHECK (status IN ('OPEN', 'VERIFYING', 'RESOLVED', 'CLOSED')),
    CONSTRAINT incidents_summary_bounded_len
        CHECK (char_length(summary_bounded) <= 2400),
    CONSTRAINT incidents_recent_actions_range
        CHECK (recent_actions >= 0 AND recent_actions <= 5),
    CONSTRAINT incidents_tenant_fingerprint_uniq
        UNIQUE (tenant_id, fingerprint)
);

-- Resource leases ---------------------------------------------------------

CREATE TABLE resource_leases (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id text NOT NULL,
    resource_id text NOT NULL,
    holder text NOT NULL,
    fencing_token bigint NOT NULL,
    lease_fencing_seq bigint NOT NULL,
    acquired_at timestamptz NOT NULL DEFAULT now(),
    released_at timestamptz,
    expires_at timestamptz NOT NULL,
    CONSTRAINT resource_leases_fencing_token_pos
        CHECK (fencing_token > 0),
    CONSTRAINT resource_leases_lease_fencing_seq_pos
        CHECK (lease_fencing_seq > 0)
);

-- Monotonic fencing sequence driving `lease_fencing_seq`.
CREATE SEQUENCE resource_leases_lease_fencing_seq
    START WITH 1
    INCREMENT BY 1
    NO CYCLE;

-- Unique partial index: at most one active (unreleased) lease per
-- (tenant_id, resource_id), enforcing fencing mutual exclusion at the storage layer.
CREATE UNIQUE INDEX idx_active_resource_lease
    ON resource_leases (tenant_id, resource_id)
    WHERE released_at IS NULL;

-- Audit events ------------------------------------------------------------

CREATE TABLE audit_events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id text NOT NULL,
    idempotency_key text NOT NULL,
    actor text NOT NULL,
    action text NOT NULL,
    payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT audit_events_tenant_idempotency
        UNIQUE (tenant_id, idempotency_key)
);

-- Transactional outbox ----------------------------------------------------

CREATE TABLE outbox_events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id text NOT NULL,
    aggregate text NOT NULL,
    aggregate_id uuid NOT NULL,
    type text NOT NULL,
    payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    status text NOT NULL DEFAULT 'PENDING',
    created_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz,
    CONSTRAINT outbox_events_status_check
        CHECK (status IN ('PENDING', 'PUBLISHED', 'FAILED'))
);

-- Partial index: only pending outbox events are polled, keeping the
-- FOR UPDATE SKIP LOCKED claim path small and stable.
CREATE INDEX idx_outbox_events_pending
    ON outbox_events (created_at)
    WHERE status = 'PENDING';

-- Row-Level Security ------------------------------------------------------

-- All four tables enforce tenant-scoped visibility. FORCE ROW LEVEL SECURITY
-- applies even to the table owner (`itsm_migrator`) unless it is a superuser,
-- so runtime role `itsm_app` can never escape its tenant slice.
ALTER TABLE incidents ENABLE ROW LEVEL SECURITY;
ALTER TABLE incidents FORCE ROW LEVEL SECURITY;

ALTER TABLE resource_leases ENABLE ROW LEVEL SECURITY;
ALTER TABLE resource_leases FORCE ROW LEVEL SECURITY;

ALTER TABLE audit_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_events FORCE ROW LEVEL SECURITY;

ALTER TABLE outbox_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE outbox_events FORCE ROW LEVEL SECURITY;

CREATE POLICY incidents_tenant_isolation ON incidents
    USING (tenant_id = current_setting('app.current_tenant', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant', true));

CREATE POLICY resource_leases_tenant_isolation ON resource_leases
    USING (tenant_id = current_setting('app.current_tenant', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant', true));

CREATE POLICY audit_events_tenant_isolation ON audit_events
    USING (tenant_id = current_setting('app.current_tenant', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant', true));

CREATE POLICY outbox_events_tenant_isolation ON outbox_events
    USING (tenant_id = current_setting('app.current_tenant', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant', true));

-- Least-privilege grants (applied by roles/itsm_postgres).
-- `itsm_migrator` owns the tables; `itsm_app` receives only the DML it needs.
-- GRANT ALL PRIVILEGES ON TABLE incidents, resource_leases, audit_events, outbox_events TO itsm_migrator;
-- GRANT SELECT, INSERT, UPDATE ON TABLE incidents, resource_leases, audit_events, outbox_events TO itsm_app;
-- GRANT USAGE, SELECT ON SEQUENCE resource_leases_lease_fencing_seq TO itsm_app;
