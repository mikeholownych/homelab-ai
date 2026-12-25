# OpenZiti integration: architecture specification and phased plan

Status: **proposal, not approved for execution**. Written 2026-12-24 against `d0ae97f6`.

Evidence tags used below:

- **[live]** read from a running host on 2026-12-24 (read-only).
- **[code]** read from this repository or an upstream source package.
- **[lab]** measured on a throwaway single-node OpenZiti 2.0.9 network with Python 3.14.6 and `openziti` 1.7.1 (libziti 1.18.3). Not the production hosts, and not the gateway code itself.
- **[docs]** upstream documentation or issue tracker, not reproduced.
- **[unverified]** must be proven before the batch that depends on it.

## 0. Decisions

| # | Decision | Reason |
|---|---|---|
| D1 | Publish the **gateway** on the overlay. Never publish llama.cpp, Strata or HRX Loom as Ziti services. | Workers are already loopback-only and protected by a per-uid nftables rule [code]. A tunneler route to them would bypass gateway admission, client scopes and evidence logging. |
| D2 | Do **not** host the gateway behind `ziti-edge-tunnel`. Embed the SDK. | The tunneler connects from the gateway host itself, so the gateway's origin policy refuses it [code, reasoned, not lab-tested]. |
| D3 | The SDK integration needs a **third gateway listener** (`overlay`) and a small uvicorn protocol override. A plain `zitify` wrapper is not enough. | Section 3 [lab]. |
| D4 | Do not use `openziti.monkeypatch` in the gateway. Bind an explicit Ziti socket and pass it to `uvicorn.Server.serve(sockets=[...])`. | Leaves the gateway's outbound worker connections on the stock socket module [lab]. |
| D5 | SSH, Vault and the Ansible/reconcile path stay on the LAN. | They are how the overlay is deployed, repaired and rolled back. |
| D6 | Keep gateway bearer tokens and ITSM JWT roles. | Ziti authorizes a service, not an HTTP path or an MCP tool. |
| D7 | Run Batch 0 first, whether or not OpenZiti proceeds. | It closes the largest exposures found, with no new infrastructure. |

"Zero listening ports" is not achievable. After all batches these still listen: SSH on every host, the Ziti controller and router ports, and Vault 8200.

## 1. Discovery

### 1.1 Listening sockets [live]

Loopback-only resolver stubs omitted.

| Host | Non-loopback | Loopback | Host firewall (ufw) |
|---|---|---|---|
| ai-5820-01 (10.0.8.5) | 22 sshd, 8443 gateway (TLS), 9100 node_exporter | 8001 Strata, 8002 llama.cpp, 8010 gateway monitoring | **All ports** allowed from 10/8, 172.16/12, 192.168/16; 8443 from anywhere. Plus `inet aihost_policy` nft table. |
| ai-ms-s1-max-01 (10.0.8.6) | 22, 8443 gateway, 9100 | 18080 loom, 8010 gateway, 8080/8081/9200 xerj | 22 from anywhere; 8443 from .95 and .5; 9100 from .2 |
| itsm-pg-01 (10.0.8.60) | 22, 5432 PostgreSQL, 8420 agentic-itsm (**HTTP**) | 5432, 8011, 8444, 9443, 9999 | 22/5432 from 10.0/16; 8420 from all RFC1918 |
| grafana (10.0.8.2) | 22, 3000 Grafana, 3100 Loki, 3200/4317/4318/9096 Tempo, 8428 VictoriaMetrics, 8880 vmalert, 9095 Loki, 12345 Alloy | 8081, 8444, 9093/9094 Alertmanager | 22, 3000 from RFC1918; 4317/4318 from .5/.6; **8428 from anywhere** |
| vault (10.0.8.254) | 22, 8200, 8201 | none | 22 and 8200 from .95 and .5 only |

There are no Docker or Podman bridge listeners in this inventory.

Reachability from mike-dev [live]: 8428, 3000, 5432, 8420, 8200, 8443 and 9100 (ai-5820-01) open; 3100, 3200, 4318, 8880, 9095, 12345 blocked.

Established connections at the time of the audit [live, one snapshot only]: PostgreSQL had loopback clients only; Grafana had one browser at 192.168.1.120 (another subnet); node_exporter on .5 was scraped from .2.

### 1.2 Findings that change the design

| ID | Finding | Evidence | Impact |
|---|---|---|---|
| F1 | VictoriaMetrics answers **unauthenticated** queries from the LAN, and ufw allows 8428 from anywhere. | HTTP 200 from mike-dev [live] | Anyone who can route to it can read all metrics. Write and delete APIs were not tested. |
| F2 | ai-5820-01 allows **every port** from all private ranges (`security_management_cidrs` in its host_vars). | [live], [code] | Any new listener is exposed by default. |
| F3 | SSH tunnels on grafana (8444) and itsm-pg-01 (8444, 9443) to the gateway run as hand-started `ssh -f -N` processes under user `mike`. No playbook or unit that creates these processes was found. 8444 is also the default port of `scripts/aihost-local-failover`; whether they exist to serve that workflow is [unverified]. | [live], [code search] | Undeclared dependency. It would not survive a reboot and is invisible to reconciliation. |
| F4 | Gateway origin policy classifies callers by source IP (`_is_local` in `orchestrator_gateway/server.py`). A non-IP peer string is treated as **remote**. | [code] | Any transport change can silently fail open or fail closed. |
| F5 | The gateway release installs with `--require-hashes --only-binary=:all:`. `openziti` 1.7.x is published as **source only**, and its build downloads libziti from GitHub. | [code] | Adding it to `gateway-requirements.lock` as is will fail the install. |
| F6 | agentic-itsm serves MCP and webhooks over plain HTTP on 8420 with bearer tokens. | [live], `.mcp.json` | Tokens cross the LAN in clear text. |
| F7 | `.mcp.json` is untracked and not git-ignored. It uses an environment reference, not a literal token. | [code] | Low risk now; one edit away from committing a token. |

### 1.3 Identity and secrets today [code]

- Vault is the only secret authority. Controller-side AppRole (`roles/vault_integration`), credentials mode 0400, `no_log`.
- `roles/vault_secrets` stages secrets on tmpfs and checks the filesystem type before writing.
- The gateway receives keys and tokens through systemd `LoadCredential=`.
- Callers authenticate with scoped bearer tokens (`monitoring`, `workload`, `admin`). Client certificates are **not** required (`ORCHESTRATOR_TLS_REQUIRE_CLIENT_CERT=false` [live]).
- agentic-itsm issues role-scoped JWTs (`observer`, `remediator`, `deployer`) and uses SSH as `itsm-exec` with a sudoers allowlist for remediation.
- Vault's firewall admits only mike-dev and ai-5820-01. MS-S1 and itsm-pg-01 cannot read Vault directly.

### 1.4 Deployment and test rules that bind this work [code]

- Tag-scoped, `--limit` deploys. `playbooks/site.yml` and `inference.yml` take the manual lease through `tasks/reliability_fence.yml`; check mode never takes it.
- Scheduled reconciliation reverts undeclared changes. Every change here must be committed and reach the pinned snapshot.
- Run only the targeted pytest file. Pre-push runs `scripts/system_spec.py validate` and `diff-inventory`, so new hosts, roles and ports must be added to `spec/aihost-system.spec.yml`.
- Gateway releases are content-addressed. New source files and dependencies must be in `gateway-artifact.py`'s manifest.
- Live probes are bounded to 8 requests or fewer.

## 2. Target architecture

### 2.1 Topology

| Component | Placement | Listens |
|---|---|---|
| Controller (1) | **New small VM** `ziti-ctrl-01`. Not an inference host (GPU reboots), not the database host. | 1280/tcp from fleet subnets |
| Edge router (1) | Same VM at first | 3022/tcp from fleet subnets |
| SDK hosts | gateway (ai-5820-01, then MS-S1), agentic-itsm | none for overlay traffic |
| Tunneler hosts | grafana (host mode), consumers that cannot embed (run mode) | none |

A single controller is a single point of failure: new sessions cannot be created while it is down. Controller HA needs three nodes and is not justified for five hosts. In exchange, **alerting and self-repair must keep a path that does not depend on the overlay** until a controller outage has been drilled.

Versions to pin, with SHA-256, from GitHub release binaries: controller/router **2.0.9** (latest stable seen; 2.1.0 was still pre-release and lists eleven advisories; which apply to 2.0.9 was not checked, so do that and re-check the release at Batch 1), `ziti-edge-tunnel` **1.22.1**, `openziti` **1.7.1** [docs]. Do not use 2.0.x below 2.0.2: it lacks a critical certificate-validation fix (GHSA-mrpr-756c-xm47) [docs].

### 2.2 PKI, enrollment and secrets

- Ziti keeps its own PKI. Root key offline after bootstrap; do not chain it to another CA in the first rollout.
- Controller admin credential lives in Vault. Only the controller-side playbook reads it (`vault_integration`, `no_log`).
- Enrollment JWTs are one-time. The playbook creates one, writes it to tmpfs on the target (mode 0400), enrolls, and deletes it. It never appears in Ansible output or facts.
- The **enrolled identity** (which holds a private key) cannot live only on tmpfs: it would be lost at reboot and the JWT is spent. Store it encrypted with `systemd-creds` and deliver it with `LoadCredentialEncrypted=`, so plaintext exists only in the unit's tmpfs.
- Re-enrollment is the recovery and rotation path: delete identity, issue a new JWT, restart. Certificate auto-extension by the SDK is [unverified].

### 2.3 Embed or tunnel

| Workload | Method | Note |
|---|---|---|
| Gateway (FastAPI/uvicorn) | SDK, bind | Section 3 |
| agentic-itsm (FastAPI) | SDK, bind `itsm-api`; dial `gw-infer` | Same override as the gateway [unverified for this app] |
| agentic-itsm outbound HTTP (`httpx`) | Tunneler run mode on itsm-pg-01 | Async client support in the SDK is weak (ziti-sdk-py issue 99) [docs] |
| Grafana, VictoriaMetrics, Loki, Tempo | Bind to 127.0.0.1, tunneler host mode | Unmodified binaries |
| node_exporter | 127.0.0.1, tunneler host mode | Scraper host needs run mode |
| PostgreSQL | Loopback only | No service needed unless a remote client is found |
| llama.cpp, Strata, Loom | **Not published** (D1) | |
| Operator laptop, coding agents on mike-dev | Ziti tunneler | Grafana browser users need one too |

Tunneler run mode changes host DNS handling. Its interaction with `systemd-resolved` on Ubuntu 26.04 is [unverified].

### 2.4 Services and policy

Services:

| Service | Terminates at | Route allowlist |
|---|---|---|
| `gw-infer.t5820`, `gw-infer.ms1` | gateway overlay socket | `/v1/*`, `/health` |
| `gw-admin.t5820`, `gw-admin.ms1` | second overlay socket | `/admin/*` |
| `gw-telemetry` | third overlay socket | `/metrics`, `/aiops/*` |
| `itsm-api` | agentic-itsm | `/mcp`, `/healthz`, `/readyz` |
| `itsm-webhook` | agentic-itsm second socket | `/webhooks/alertmanager` |
| `obs-grafana`, `obs-vm`, `obs-loki`, `obs-tempo`, `obs-node.<host>` | tunneler | whole port |

Ziti cannot separate URL paths, so separate services with an app-side route allowlist do that work.

Identities and Dial rights. Anything not listed is denied.

| Identity (role) | May dial |
|---|---|
| `itsm-cp` (#itsm) | `gw-infer.*`, `obs-vm` |
| `agent-triage` (#triage) | `itsm-api`, `gw-infer.*` |
| `agent-deployer` (#deployer) | `itsm-api`, `gw-infer.*`, `gw-admin.*` |
| `operator-mike` (#operator) | `gw-*`, `itsm-api`, `obs-*` |
| `reconciler` (#reconciler) | `gw-admin.*`, `gw-infer.*` |
| `alertmanager` (#alerting) | `itsm-webhook`, `gw-telemetry` |
| `telemetry-grafana` (#telemetry) | `obs-node.*`, `gw-telemetry` |
| `telemetry-<host>` (#emitter) | `obs-loki`, `obs-tempo`, `obs-vm` |
| `peer-ms1`, `peer-t5820` (#gwpeer) | the other host's `gw-infer` |

Bind rights: each host identity binds only its own services (`#host-gw-t5820` binds `*.t5820`, and so on).

Edge router policies: all enrolled identities to `#public-routers`; all services to the same. With one router there is nothing to segment there.

**What Ziti cannot enforce here:** which MCP tool an agent calls, or which model it uses. Those stay with ITSM JWT roles and gateway client scopes. Two agents sharing one OS user can read each other's identity file, so give each its own user.

### 2.5 Posture checks

[lab]: OS and process checks enforced correctly against a Python SDK client on 2.0.9 (Linux OS check passed; Windows check and absent-process check refused the dial).

- Apply only to `gw-admin.*` dialers at first: OS = Linux, plus a process check.
- A posture role attribute that matches **no check** is accepted and the dial **succeeds** [lab]. After every change, run a negative dial test.
- `policy-advisor` can report OK for a dial that posture would block (ziti issue 4903) [docs].
- A process check on a Python service checks the interpreter binary, not your code. All posture data is self-reported by the client; root on that host can forge it.
- Tunneler posture failures on OIDC sessions are reported upstream (ziti-sdk-c issue 1147, state unknown) [docs]. Test with `ziti-edge-tunnel` before enforcing on tunneler identities.

### 2.6 Telemetry and alerting

| Signal | Source | Path |
|---|---|---|
| Health and load | Controller/router metrics | Scrape into VictoriaMetrics. Endpoint behaviour on 2.0.9 is [unverified]; a duplicate-TYPE bug in `/metrics` is listed as fixed in 2.1.0 [docs]. |
| Logins, sessions, entity changes | Controller `events:` file logger (JSON) | Alloy to Loki |
| **Posture denial** | **Router log** (`policies failed: ...`) | Alloy to Loki, plus an Alloy counter metric |
| Unauthorized dial | **None found** | See below |

[lab]: a posture denial produced no failure event in the controller's event file (only `apiSession` and `session` created); the router log carried it. A dial by an identity with no policy is told "service not available" and produced no denial event either. **Unauthorized-dial alerting cannot be promised.** Alert instead on authentication failures, unexpected policy or identity changes (`entityChange`), and unknown source addresses in `apiSession` events.

vmalert reads metrics, not Loki, so Alloy must turn the log match into a counter. Route: vmalert to Alertmanager to agentic-itsm (`/webhooks/alertmanager`), the FastAPI triage path, keeping the existing loop guard. Alerts about the overlay itself must use the LAN webhook, not `itsm-webhook`.

## 3. Gateway integration (the part that breaks if done naively)

What the lab showed [lab]:

| Observation | Consequence |
|---|---|
| Socket `accept()` returns the caller's identity name (`('agent-a', 0)`), and asyncio keeps it as `peername`. | Cryptographic caller identity is available to the app. |
| `getpeername()` on the accepted socket returns `127.0.0.1`, and uvicorn (0.54.0 and 0.58.0) uses that. | With `listener="remote"`, `_is_local` would refuse **every** overlay request with `local_origin_forbidden` [code]. |
| Under the sync engine, `client_address` would be the identity string, which `_is_local` treats as remote. | Allowed for a reason nobody intended. Production uses `asgi` [live]. |
| With the override below, identity reached the app, SSE streamed incrementally, 40 concurrent requests succeeded, and no TCP listener existed. | Approach works on a lab app. |

```python
class OverlayProtocol(H11Protocol):
    def connection_made(self, transport):
        super().connection_made(transport)
        peer = transport.get_extra_info("peername")   # accept()'s (identity, 0)
        self.client = (f"ziti:{peer[0]}", 0)

sock = ztx.bind(service)
asyncio.run(uvicorn.Server(uvicorn.Config(app, http=OverlayProtocol, loop="asyncio"))
            .serve(sockets=[sock]))
```

Required gateway changes:

1. New `listener="overlay"` in `create_asgi_gateway`: refuse unless the peer starts with `ziti:`; apply the service's route allowlist; record the identity in evidence.
2. `_is_local` and the `local`/`remote` listeners stay unchanged.
3. Bearer authentication stays.
4. The override depends on uvicorn and asyncio internals. A test must fail if an upgrade stops delivering the identity.
5. Open: identity binding (does a client token have to match its Ziti identity?). Recommended yes, as a `ziti_identity` field on the client record.
6. Open: whether `_client_gone` disconnect detection works on Ziti sockets under load [unverified].

Packaging (F5): build the `openziti` wheel once on the controller from the hash-pinned sdist with a pre-downloaded, hash-pinned libziti, store it with the release artifacts, and put its hash in `gateway-requirements.lock`. The build step needs a patch or local mirror for the GitHub download [unverified].

## 4. Rollout

Rules for every batch: additive first (overlay beside LAN path), cut consumers over one at a time, close the LAN path only after 7 days with no traffic on it. All changes go through Ansible. `openziti_enabled: false` must return a host to its previous state.

```toon
batches[5]{id,name,depends,exit_gate}:
  B0,Close existing exposures,none,"exposure tests pass; no consumer broken"
  B1,Controller + router + telemetry,B0,"controller healthy; metrics and events visible; restore from backup proven"
  B2,Identity and policy pipeline,B1,"second run changed=0; negative dials refused"
  B3,Tunneler dark services (observability),B2,"dashboards and alerts work over overlay for 7 days"
  B4,SDK gateway and ITSM then close LAN ports,B3,"all consumers on overlay; controller-outage drill passed"
```

### Batch 0: close existing exposures (no OpenZiti)

| Change | Files |
|---|---|
| Restrict 8428 to the emitters and scrapers that need it | `inventory/production/host_vars/grafana.yml` |
| Narrow ai-5820-01's RFC1918 allow to SSH; list 8443 and 9100 sources explicitly | `inventory/production/host_vars/ai-5820-01.yml`, `roles/security` if per-port support is short |
| Declare the SSH tunnels as systemd units, or remove them | new tasks in `roles/observability` and `roles/itsm_controlplane` |
| Add `.mcp.json` to `.gitignore` | `.gitignore` |

Before changing the firewall, record connections for 7 days (ufw logging), not the single snapshot in 1.1.

- Idempotency: second run reports `changed=0`.
- Rollback: revert the commit; `roles/security` keeps a state manifest of managed rules.
- Verify: from an unlisted host, `curl -m 3 http://10.0.8.2:8428/api/v1/query?query=1` fails; Grafana panels and `up` targets stay green; `ssh` still works to all hosts; one inference smoke request succeeds.

### Batch 1: control plane, router, telemetry

- Create: `roles/openziti_controller/`, `roles/openziti_router/`, `playbooks/openziti.yml`, `inventory/production/host_vars/ziti-ctrl-01.yml`, `tests/test_openziti_as_code.py`.
- Modify: `inventory/production/hosts.yml`, `spec/aihost-system.spec.yml`, `roles/observability/templates/config.alloy.j2`, alert rules used by `roles/observability/tasks/rules.yml`, backup role or timer for the controller database.
- Idempotency: PKI generation only when absent; second run `changed=0`.
- Rollback: stop and disable units, keep PKI and database. A 2.x database migration is one-way: snapshot the VM before any upgrade.
- Verify: `ss -H -tlnp` on ziti-ctrl-01 shows only 22, 1280, 3022; `ziti edge list edge-routers` shows online; a metrics series is queryable in VictoriaMetrics; restore the controller database into a scratch VM.

### Batch 2: identities and policy

- Create: `roles/openziti_identity/` (JWT, enroll, `systemd-creds`), `roles/openziti_policy/` (declarative services and policies from inventory), `inventory/production/group_vars/openziti.yml`.
- Modify: `scripts/system_spec.py` only if policy parity is to be checked at pre-push.
- Idempotency: create-or-update by name; an enrolled identity is never re-enrolled unless `openziti_reenroll=true`; orphaned objects are reported, not auto-deleted.
- Rollback: delete the identities and policies the run created (they grant nothing on the LAN path).
- Verify: no JWT or key in Ansible output (`gitleaks` on the log); `ziti edge policy-advisor identities -q`; for each row in 2.4, one permitted dial succeeds and one forbidden dial is refused; identity survives reboot.

### Batch 3: tunneler-backed services

This replaces the requested "llama.cpp behind a tunneler" scope (D1).

- Create: `roles/openziti_tunneler/`.
- Modify: `roles/observability` (bind addresses to 127.0.0.1; datasource and remote-write URLs), `roles/node_exporter` (listen address), `roles/security` host_vars.
- Order: node_exporter, then Loki/Tempo, then VictoriaMetrics, then Grafana.
- Rollback: restore bind address variables and ufw rules; stop the tunneler.
- Verify: `ss -H -tlnp` on grafana shows 22 only as non-loopback; all scrape targets up; a test alert reaches agentic-itsm; a log line and a trace arrive; DNS still resolves on every tunneler host.

### Batch 4: SDK integration, then closure

- Modify: `orchestrator_gateway/asgi.py`, `orchestrator_gateway/__main__.py`, new `orchestrator_gateway/overlay.py`; `roles/orchestrator_gateway/{defaults/main.yml,tasks/main.yml,templates/gateway.env.j2,templates/orchestrator-gateway.service.j2,files/gateway-requirements.lock,files/gateway-artifact.py}`; `services/agentic-itsm/src/agentic_itsm/main.py` and `config.py`; `roles/itsm_controlplane`.
- Tests first: `tests/test_gateway_overlay_listener.py` (non-`ziti:` peer refused; route allowlist; identity delivered; `local` and `remote` behaviour unchanged).
- Cutover order: coding agents, ITSM to gateway, webhooks, reconciler, gateway peer link. MS-S1 gateway last.
- Idempotency: a second run reports `changed=0` and builds the same content-addressed gateway release digest.
- Before starting: disable ITSM self-repair for the change window, as a restart-triggering controller loop should not act on a half-migrated path.
- Rollback: `openziti_enabled: false`, redeploy the previous gateway release, restore ufw rules. The 8443 listener is removed only in the final step, so rollback before that is a config change.
- Verify: `ss -H -tlnp` shows no 8443 or 8420 after closure; one bounded completion and one streaming completion per gateway over the overlay; one MCP `get_incident_projection` call; forbidden identity refused; stop the controller for 10 minutes and record what still works.

## 5. Open questions before Batch 1

1. Is a new VM for `ziti-ctrl-01` acceptable, and on which VLAN?
2. Which devices outside 10.0.8.0/24 need Grafana or the gateway (192.168.1.120 was seen)?
3. Are the three SSH tunnels still needed?
4. Is anything expected to reach PostgreSQL over the LAN?
5. Is the overlay worth its operating cost here? The fleet is five hosts on one LAN. Batch 0 plus TLS on 8420 addresses F1, F2 and F6 without it. OpenZiti adds per-workload identity and dark services, at the price of a controller to run, a packaged native library and a uvicorn override to maintain.

## Sources

- https://github.com/openziti/ziti/releases
- https://github.com/openziti/ziti/releases/tag/v2.1.0-pre4
- https://github.com/openziti/ziti-tunnel-sdk-c/releases
- https://github.com/openziti/ziti-sdk-py
- https://github.com/openziti/ziti-sdk-py/issues
- https://github.com/openziti/ziti-sdk-c/issues/1147
- https://github.com/openziti/ziti/issues/4903
