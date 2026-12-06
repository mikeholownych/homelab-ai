# Google gateway review live runbook

This runbook permits low-rate synthetic requests to the actual Homelab-AI gateway hosts only. It does not permit load, worker interruption, queue saturation, tool execution, memory pressure, host changes outside Ansible, or any client project access.

## Preconditions

- Run from `mike-dev` at the Homelab-AI checkout, with `ai-5820-01` and `ai-ms-s1-max-01` positively identified.
- Read-only strict health must report ready, fresh workers, zero queued/active work, and the expected release ID. If any precondition fails, do not send inference requests.
- Run the Ansible playbook under `/home/mike/.local/share/aihost/reconcile/lock/ansible-snapshot.lock`.
- The `qualification` token is read from each target with `slurp` and `no_log`; never print, copy or save it. CA certificates are the published Homelab-AI certificates under `evidence/<host>/gateway-ca.crt`.
- Evidence output path is unique and mode `0600`; the JSON contains request IDs, route/cache headers, status, choice/finish/usage metadata, content length/hash and timing only. It never contains prompts, outputs, tool arguments or credentials.

## Procedure

1. Record `git rev-parse HEAD`, `git status --short --branch`, inventory/config hashes, and strict `/health` results for both hosts.
2. Use the bounded probe below. It sends sequentially one non-stream and one stream request per gateway, `concurrency=1`, temperature 0, a configurable output-token maximum (default 32, hard cap 512), cache bypass, reasoning off, 90-second absolute gateway deadline, verified TLS. It advertises no tools and performs no action. Before probing a model that exhausted a 32-token request on reasoning alone, select a larger documented cap; the run metadata records the cap.
3. Check only status, choice index/cardinality, `finish_reason`, usage presence, SSE `[DONE]`, event order and redacted correlation/route headers. Do not open raw model content (the harness does not store it).
4. Capture post-check health and compare service/release identity, worker readiness, queue/active counts and resource signals. Mark each behavior `PASS_LIVE`, `FAIL`, or `NOT_RUN_RISK`; do not convert a smoke to production qualification.

```sh
flock --wait 60 /home/mike/.local/share/aihost/reconcile/lock/ansible-snapshot.lock \
  .venv/bin/ansible-playbook -i inventory/production/hosts.yml \
  playbooks/gateway_review_probe.yml
```

The probe uses the already-installed Python standard library and the existing `.venv` Ansible tooling. It does not install packages. Local fake-provider tests, not live requests, must cover malformed tool arguments, truncation, timeout, queue-full, breaker-open and worker loss.

## Deployment and rollback gate

Do not deploy unless the exact gateway source has an immutable identity verified by the release gate, the gateway role can stage it using existing dependencies without downloading/upgrading packages, both hosts are healthy and idle, current deployed ID/config hashes and prior activation are captured, and the reviewed gateway-only Ansible diff excludes TLS, credentials, firewall, model and unrelated service changes. Canary one host at a time. On failed strict readiness, unexpected model route, incomplete/duplicate terminal SSE, private reasoning leakage, or error increase, stop rollout and invoke the role's documented activation recovery/rollback using the previous release. Record recovery outcome; no direct host edits.

If the current commit-only release identity contract cannot identify the local worktree because commit/push is prohibited, mark deployment `BLOCKED` and do not deploy under the old release ID. A live smoke against the old release is evidence only for that old artifact.
