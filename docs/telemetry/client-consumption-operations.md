# Client Telemetry Operations and Deployment Guide

## 1. Production Baseline and Architecture

Hosts: `ai-5820-01` (`10.0.8.5`) and `ai-ms-s1-max-01` (`10.0.8.6`)  
Gateway Listeners:
- **Workload & Telemetry (Remote HTTPS):** `https://10.0.8.5:8443` (5820) and `https://10.0.8.6:8443` (MS-S1), TLS with client Bearer token; mTLS is available but not enabled in production (`orchestrator_gateway_tls_require_client_cert: false`).
- **Monitoring (Local Loopback HTTP):** `http://127.0.0.1:8010` (`/health`, `/metrics`; local listener serves monitoring routes only, workload/admin paths return `local_origin_forbidden`).

### Worker Topology
The production fleet currently runs three active workers across two inference hosts (retired vLLM/Gufo/HIP/Vulkan records remain stopped):

1. **MiniCPM5 Worker (`ai-5820-01`, GPU 0):**
   - Worker ID: `b0-live-minicpm5-gpu0` (`aihost-llama-gpu0.service`)
   - Model ID: `MiniCPM5-15B-A2.5B-Q8_0`
   - Public Model Aliases: `engineering/minicpm5`, `engineering/fast`; `engineering/auto` default pool
   - Hardware: Intel Arc Pro B65 (GPU 0, ~32 GiB VRAM)
   - Port: `http://127.0.0.1:8002`

2. **Deep Worker (`ai-5820-01`, GPU 1):**
   - Worker ID: `b0-live-strata-deep-worker` (`aihost-strata-worker.service`)
   - Model ID: `qwen3.8-flash-next-coder-iq1_m`
   - Public Model Aliases: `engineering/deep`, `engineering/reason`
   - Hardware: Intel Arc Pro B65 (GPU 1, ~32 GiB VRAM)
   - Port: `http://127.0.0.1:8001`

3. **Loom Worker (`ai-ms-s1-max-01`, integrated Radeon 8060S):**
   - Worker ID: `ms-s1-hrx-loom-qwen4` (`aihost-hrx-loom.service`; 5820 peer `ms-s1-hrx-loom-qwen4-peer`)
   - Model ID: `Qwen/Qwen4-35B-A3B`
   - Public Model Aliases: `engineering/qwen4-loom`, `engineering/lead`, `engineering/long`, `engineering/lead-reasoning`
   - Endpoint: local `http://127.0.0.1:18080`; remote gateway `https://10.0.8.6:8443`
   - Context/concurrency: release-bound served 131072 (advertised 1048576), concurrency 64, reasoning budget 4096

---

## 2. Resource Boundaries and Overhead Controls

The Client Telemetry API is engineered for non-disruptive, bounded execution within the orchestrator gateway runtime:

- **Bounded In-Memory Ring Buffer:**
  - Implemented via `collections.OrderedDict` guarded by a reentrant `threading.Lock`.
  - Hard capacity bound: 10,000 records maximum.
  - Eviction policy: Deterministic FIFO eviction when buffer capacity is reached.
  - Memory footprint: Approximately 2.2 MiB at maximum 10,000 record saturation.
  - Zero External Database Dependencies: The buffer resides purely in gateway heap space. Gateway restart clears historical records without persistent database state.
- **Hot-Path Overhead:**
  - Timing observation uses Python's `time.monotonic()`. Monotonic timer sampling introduces less than 5 microseconds of overhead per request.
  - Request recording occurs during the terminal response validation phase (`runtime.py:complete`), completely decoupled from token streaming loops.
  - Streaming SSE delta timing uses zero-copy timestamp capture in the gateway proxy socket loop (`server.py:_completion`).
- **Query Bounds:**
  - Query parameter `limit` is strictly clamped between `1` and `100` (default `10`).
  - Queries filtering by `request_id` execute in $O(1)$ time via hash map index.
  - Queries filtering by `client_id` scan a maximum of 10,000 in-memory metadata references, executing in under 1 millisecond.

---

## 3. Client Configuration and Scopes

Client permissions are managed declaratively in Ansible host inventory:
[`inventory/production/host_vars/ai-5820-01.yml`](file:///home/mike/Projects/aihost/inventory/production/host_vars/ai-5820-01.yml).

### Scope Assignments
```yaml
orchestrator_gateway_clients:
  - client_id: nexus
    scopes: [workload, telemetry]
    default_priority: interactive
  - client_id: opencode
    scopes: [workload, telemetry]
    default_priority: interactive
  - client_id: operator
    scopes: [workload, qualification, monitoring, admin, telemetry]
    default_priority: batch
  - client_id: ansible-admin
    scopes: [admin, monitoring, telemetry]
    default_priority: batch
```

Clients configured with `telemetry` scope receive access to:
1. `GET /v1/telemetry/capabilities`
2. `GET /v1/telemetry/inference` across all scopes (`appliance`, `worker`, `request`).
3. Latency distributions and worker cache hit metrics.

Clients configured with only `workload` scope can discover capabilities and query their own requests by exact `request_id`, but are refused access to aggregate appliance or worker fleet telemetry (`403 Forbidden`).

---

## 4. Deployment Procedure

Deploying gateway updates containing the telemetry interface is executed through Ansible with zero downtime for running worker containers:

### Step 1: Commit and Update Release Identifier
Commit changes to the repository, compute the gateway content digest with `roles/orchestrator_gateway/files/gateway-artifact.py` (content-addressed release ID), and update the release pins in the affected host vars (e.g. [`inventory/production/host_vars/ai-5820-01.yml`](file:///home/mike/Projects/aihost/inventory/production/host_vars/ai-5820-01.yml)):

```yaml
orchestrator_gateway_release_id: "t5820-gateway-sha256-<artifact-digest>"
orchestrator_gateway_release_dir: "/var/lib/aihost/releases/t5820-gateway-sha256-<artifact-digest>"
```
MS-S1 uses the `ms-s1-gateway-sha256-<artifact-digest>` prefix with the same artifact digest.

### Step 2: Converge Gateway via Ansible
Run the scoped Ansible playbook targeting only the orchestrator service on `ai-5820-01`:

```bash
.venv/bin/ansible-playbook playbooks/inference.yml \
  --limit ai-5820-01 \
  --tags "orchestrator"
```

The playbook performs:
1. Creation of `/var/lib/aihost/releases/t5820-gateway-<COMMIT_SHA>`.
2. Atomic deployment of `orchestrator_gateway`, `orchestrator_runtime`, and `orchestrator_contract` under the content-addressed per-release venv/directory.
3. Updating `/etc/aihost/orchestrator-gateway/clients.json` with client scopes (including `telemetry`).
4. Graceful restart of `aihost-orchestrator-gateway.service`.
5. Inference workers (`aihost-llama-gpu0.service`, `aihost-strata-worker.service`, `aihost-hrx-loom.service`) remain online and untouched.

---

## 5. Live Operational Verification Commands

Perform the following verification checks against the deployed appliance:

### 1. Unauthenticated Rejection (HTTP 401)
```bash
curl -k -s -w "\nHTTP Status: %{http_code}\n" \
  https://10.0.8.5:8443/v1/telemetry/capabilities
# Expected: HTTP Status: 401
```

### 2. Capabilities Discovery
```bash
curl -k -s -H "Authorization: Bearer <CLIENT_TOKEN>" \
  https://10.0.8.5:8443/v1/telemetry/capabilities | jq .
# Expected: HTTP 200 with api_version="2026-10-09", supported_metrics, active_workers.
```

### 3. Appliance Scope Telemetry
```bash
curl -k -s -H "Authorization: Bearer <CLIENT_TOKEN>" \
  https://10.0.8.5:8443/v1/telemetry/inference?scope=appliance | jq .
# Expected: HTTP 200 with gateway status, workers_summary, and queue depths.
```

### 4. Worker Scope Telemetry
```bash
curl -k -s -H "Authorization: Bearer <CLIENT_TOKEN>" \
  https://10.0.8.5:8443/v1/telemetry/inference?scope=worker&worker_id=b0-live-minicpm5-gpu0 | jq .
# Expected: HTTP 200 with cache occupancies, engine counters, and latency distributions.
```

### 5. Request Telemetry & Correlation
Execute an inference request, capture `X-Request-ID`, and immediately query its telemetry:

```bash
# Send streaming request and capture X-Request-ID
REQ_ID=$(curl -k -s -D - -H "Authorization: Bearer <CLIENT_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"model": "engineering/qwen4-loom", "messages": [{"role": "user", "content": "ping"}], "stream": true}' \
  https://10.0.8.5:8443/v1/chat/completions | grep -i "x-request-id:" | awk '{print $2}' | tr -d '\r\n')

# Query telemetry for this request
curl -k -s -H "Authorization: Bearer <CLIENT_TOKEN>" \
  "https://10.0.8.5:8443/v1/telemetry/inference?request_id=${REQ_ID}" | jq .
# Expected: HTTP 200 with ttft_seconds, ttft_provenance="streaming_first_chunk", itl_provenance="streaming_delta_intervals".
```

---

## 6. Rollback Procedure

If any anomaly or operational defect is observed:

1. Update `orchestrator_gateway_release_id` in the affected host's `inventory/production/host_vars/<host>.yml` back to the previous verified content-addressed release (from the previous reviewed commit/release manifest):
   ```yaml
   orchestrator_gateway_release_id: "t5820-gateway-sha256-<previous-64-hex-digest>"
   orchestrator_gateway_release_dir: "/var/lib/aihost/releases/t5820-gateway-sha256-<previous-64-hex-digest>"
   ```
2. Re-converge the orchestrator gateway:
   ```bash
   .venv/bin/ansible-playbook playbooks/inference.yml \
     --limit ai-5820-01 \
     --tags "orchestrator"
   ```
3. Verify gateway health:
   ```bash
   curl -k -s https://10.0.8.5:8443/health | jq .
   ```
