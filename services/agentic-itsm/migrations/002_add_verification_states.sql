-- 002_add_verification_states.sql
--
-- Forward-only schema extension for the agentic-itsm control plane.
-- Adds attempt tracking and the INVESTIGATING / ESCALATED incident states used
-- by the verification worker. Applied by roles/itsm_postgres after 001.

-- Track how many verification attempts an incident has undergone.
ALTER TABLE incidents ADD COLUMN IF NOT EXISTS attempt_count integer NOT NULL DEFAULT 0;

-- Extend the status check constraint with the new verification states.
ALTER TABLE incidents DROP CONSTRAINT IF EXISTS incidents_status_check;
ALTER TABLE incidents
    ADD CONSTRAINT incidents_status_check
    CHECK (status IN ('OPEN', 'VERIFYING', 'INVESTIGATING', 'RESOLVED', 'CLOSED', 'ESCALATED'));
