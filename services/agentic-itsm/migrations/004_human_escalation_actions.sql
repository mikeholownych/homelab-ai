-- 004_human_escalation_actions.sql
--
-- Forward-only schema extension for the human escalation & approval console.
--
-- Adds the DETECTED / LEASE_ACQUIRED / REMEDIATING incident states used by the
-- console's active-agent queues, human-operator audit metadata on audit_events,
-- an action_scope column on resource_leases so active leases can be grouped by
-- the action they protect, and the index backing the console's status-based
-- incident listing. Applied by roles/itsm_controlplane after 003.
--
-- All changes are additive or constraint-preserving: FORCE ROW LEVEL SECURITY
-- is untouched, no existing column is dropped or renamed, and no data is lost.

-- Extend the status check constraint with the human-console states while
-- preserving every state already in use (OPEN, VERIFYING, INVESTIGATING,
-- RESOLVED, CLOSED, ESCALATED).
ALTER TABLE incidents DROP CONSTRAINT IF EXISTS incidents_status_check;
ALTER TABLE incidents
    ADD CONSTRAINT incidents_status_check
    CHECK (status IN ('OPEN', 'VERIFYING', 'INVESTIGATING', 'RESOLVED', 'CLOSED',
                      'ESCALATED', 'DETECTED', 'LEASE_ACQUIRED', 'REMEDIATING'));

-- Human operator audit metadata on audit_events. The existing `actor` column is
-- preserved for backward compatibility; the two new columns carry the structured
-- human-operator identity (actor_agent_id = "human:<operator_id>", actor_role = "approver").
ALTER TABLE audit_events ADD COLUMN IF NOT EXISTS actor_agent_id TEXT;
ALTER TABLE audit_events ADD COLUMN IF NOT EXISTS actor_role TEXT;

-- Scope under which an active lease was granted (e.g. triage, remediation,
-- verification). Nullable so existing leases remain valid.
ALTER TABLE resource_leases ADD COLUMN IF NOT EXISTS action_scope TEXT;

-- Index backing list_incidents_by_statuses: status-scoped lookups within a
-- tenant, which the console uses to render its queues.
CREATE INDEX IF NOT EXISTS idx_incidents_tenant_status
    ON incidents (tenant_id, status);
