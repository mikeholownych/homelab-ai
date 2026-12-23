-- 003_idempotency_request_hash.sql
--
-- Forward-only schema extension for the agentic-itsm control plane.
-- Adds request_sha256 to audit_events for idempotency request-hash protection.
-- Applied by roles/itsm_controlplane after 002.

-- Track a canonical SHA-256 hash of the normalized request payload for each
-- idempotency key, enabling detection of payload mismatches on retried requests.
ALTER TABLE audit_events ADD COLUMN IF NOT EXISTS request_sha256 TEXT;
