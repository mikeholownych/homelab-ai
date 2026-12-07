# MS-S1 repeated invalid API-key log follow-up

**Evidence cut:** 2026-12-07 20:22 UTC  
**Repository:** `/home/mike/Projects/aihost`, `main`, source HEAD `b5ca6a8180d541e45b4be1a26ad7f344ae741be8` before this report  
**Scope:** Homelab-AI only. No Nexus Code or client repository was inspected.

## Finding

The repeated MS-S1 `llama-vulkan-qwen36-mtp` “Invalid API Key” entries supplied for 05:13 UTC are **likely caused by the gateway's engine-stat polling path**, which is observability work. This is an attribution by timing and configured call path, not a proven historical caller. The exact source remains unconfirmed because the backend messages do not include request path or caller identity, and the retained gateway journal query for that interval returned no matching service records.

The gateway's `HealthManager` defaults its independent engine-stat refresh loop to one second (`orchestrator_runtime/health.py:90, 587-595`). For each active worker it sends an authenticated GET to the configured metrics path, then optionally `/slots`; the MS-S1 Vulkan worker uses the default `/metrics` path (`orchestrator_runtime/health.py:438-465`). A failed `/metrics` request returns before `/slots`, which is consistent with one unauthorized message per polling interval. The supplied log has roughly one-second spacing. The regular external Alloy scrapes in `roles/observability/templates/config.alloy.j2` are 15 or 30 seconds and target node/host telemetry, not the Vulkan worker's port 8112. The vllm-top configuration points at the gateway listener and names worker IDs; it does not configure direct worker URLs (`roles/vllm_top_console/templates/vllm-top-config.toml.j2`).

## Credential and live endpoint checks

Read-only Ansible checks ran from the Homelab-AI checkout on mike-dev against `ai-ms-s1-max-01`:

- The host worker key file and the running gateway's systemd credential `worker-moe-token` both had SHA-256 `b9f1392a5770e6ff1294876d39a61be0f445885b81874ee6c2bb58dd1265abe5`.
- The key mounted inside the running rootless Vulkan container at `/cfg/api-key` had the same SHA-256.
- A direct read-only GET to `http://127.0.0.1:8112/metrics`, using each of the host key file and gateway systemd credential in turn, returned HTTP 200. No key or metrics body was printed or retained.
- At inspection time the gateway unit was active and had started at 17:00:36 UTC; the worker unit had started on Dec 5, and the host key file mtime was Dec 5 18:10:24 UTC. These current values do not prove what an earlier gateway process loaded at 05:13 UTC.

Thus there is no current configured-key mismatch, and the invalid-key burst did not reproduce with either current credential. This does not identify which process made the historical requests or explain why they were rejected then. No credential was changed and no worker or gateway was restarted.

## Scope and follow-up

This evidence supports “gateway engine-stat observability is the leading caller hypothesis.” It does not support “the external metrics scraper caused the errors,” nor a definitive root-cause claim. To close the attribution, collect a future occurrence with backend access logging that safely records method, path, and caller process/source, or correlate an occurrence with gateway stats-poll logs/metrics. Do not retain authorization headers, prompts, generated content, or raw request bodies. If the message recurs while gateway and worker credentials still return 200, capture synchronized timestamps and process-level connection attribution before changing credentials or polling behavior.

An Ansible become-user inspection briefly created its configured remote temporary directory; that empty directory was removed immediately. No persistent host configuration changed. Repository source and host variables were unchanged by this investigation.
