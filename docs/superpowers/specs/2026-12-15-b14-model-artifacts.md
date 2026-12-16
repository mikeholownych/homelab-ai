# B14 model artifacts

D168–172 SYCL evidence is recorded in 2026-12-15-b11-managed-services.md. D173–175 and D179 require exact URLs, safe nested paths, distinct equal basenames and stamps binding paths to hashes. Each attempt must use a new directory on the destination filesystem. Publish the complete verified directory in one rename or exchange, preserving the previous revision on failure and cleaning only this attempt's staging path.

D168 readiness must reject responses over the 1 MiB body limit even if the bounded read contains a complete JSON prefix followed by whitespace.
D168 also rejects nonstandard NaN and infinity constants anywhere in a response. D169 must install into an empty prefix and notify activation again on a rebuilt executable with identical bytes.

XERJ prefix reg173849621 located model_stamp at aihost_validators.py:185 before edits. filter_plugins/aihost_validators.py:188–204 validates paths and hashes ordered pairs. roles/model_registry/tasks/download_model.yml:63,85,114,142 isolates attempts, renders the URL and exchanges directories before cleanup. Four tests failed before implementation and all 19 tests in tests/test_model_registry_contract.py passed afterward. An isolated local Ansible fixture used file URLs, current-user ownership, disabled privilege escalation and shorter polling. Equal basenames, replacement without stale files, and checksum rejection preserving the previous tree passed. Existing directory replacement requires Linux renameat2 exchange support.

D176–178 require free space measured at the managed cache path, retention counting the selected revision first even during rollback, and a fresh managed-host stamp and artifact existence check for both planning and evidence. Missing stamps and incomplete revisions remain pending.

Case-distinct artifact directories must both be staged. A symlink in the managed revision or stamp path cannot establish that this revision owns the observed files.

XERJ prefix model176512903 located materialize.yml:6 before edits. roles/model_registry/tasks/disk_budget.yml:15 measures available blocks. prune_model_revisions.yml:34–36 reserves the selected revision. read_stamps.yml:13–21 checks target files for materialize.yml:18 and evidence.yml:20. Three regressions failed initially and all 22 tests in tests/test_model_registry_contract.py passed after implementation. A temporary localhost play verified planning, rollback retention and refreshed evidence after stamp removal. The 5 GiB versus 500 GiB case used simulated filesystem statistics.

### D176 fractional disk headroom

XERJ model176512903 located disk_budget.yml:17. The budget in roles/model_registry/tasks/disk_budget.yml:27–40 must preserve fractional model demand and reserve through the comparison. Reject a shortfall in either component and accept equality.

tests/test_model_registry_contract.py:305–317 reproduced acceptance of 120.004 GiB of demand plus a 1 GiB reserve on 121 GiB free. Removing premature rounding and integer truncation passed all 24 local tests, including the fractional reserve and exact fit cases.

D168 requires a complete HTTP response at each stage. A short body, interrupted chunk, or duplicate JSON member must never qualify the service. D169 and D172 must fail independently when the binary directory or the model fallback is absent.

D168–D172 replay against 6133646 failed all 14 selected cases. The original validator granted physical acceptance from HTTP 200, the executable directory and rebuild probe were absent, the binary copy lacked a restart notification and the null model rendered incorrectly. XERJ located validate_llama.py:16. Before the follow-up change the working tree accepted a short response and conflicting model fields, and an interrupted transfer raised IncompleteRead. roles/llama_cpp_sycl/files/validate_llama.py:16–95 now rejects all three. All 23 tests passed with `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_llama_contract.py -q --tb=short`. Evidence covers mocked HTTP, a temporary build probe, rendered unit and task ordering. No installed build, restart or GPU behavior was exercised.

D176 requires the download task to reject missing capacity observations before staging. D177 must identify the selected revision by its exact directory name among immediate children even when the cache path contains redundant separators.

D173–D179 replay against 6133646 failed nine selected tests. Direct rendering reproduced the space before /resolve/ and the shared destination /stage/m/x for a/x and b/x. Two additional tests reproduced missing capacity defaulting to 1000 GiB and incorrect retention ordering for redundant separators. The download gate now defaults missing capacity to zero. The pruning task compares immediate directory names case-sensitively. A temporary localhost Ansible run retained only the selected rev, removing newer REV and latest with retention set to one. All 26 tests passed with `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_model_registry_contract.py -q --tb=short`. Production caches were untouched.

D170–171 require a rebuild to produce its own server executable. A successful CMake exit with no server target must leave the install uncertified even if a previous build left a binary behind. A failed restart must leave both provenance files absent until a successful retry.

D175 and D177 require staging and retention to reject a model directory that links outside the configured cache. Neither operation may change the target directory or its contents. Missing model directories remain valid for initial installation.

### D170–171 activation integrity

Capture the newly compiled server digest before installation. If activation
replaces the installed executable, do not certify the replacement under the
requested commit. A subsequent clean rebuild must activate and publish the
original build digest.

XERJ sycl170834917 located the indexed build tasks at main.yml:39.
On c002e0a, `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_llama_contract.py -q --tb=short -k rebuild_requires_fresh`
returned a successful play despite replacement by the handler. The checks
at roles/llama_cpp_sycl/tasks/main.yml:249 and :327 now require a nonempty
regular build output and a matching installed executable after activation.
The focused test and all 28 file tests passed. The localhost fixture uses
a simulated compiler and restart handler. Production inventory does not
override the disabled defaults at roles/llama_cpp_sycl/defaults/main.yml:8–9.
No production build or restart was performed.

### D168 single completion and finite response values

XERJ sycl16893317 def validate_llama located validate_llama.py:16.
At 44d7fd8c roles/llama_cpp_sycl/files/validate_llama.py:72,88–94
decodes numbers and checks the first choice. For the single prompt
require exactly one choice with nonempty text and no choice error.
Reject floating point overflow even in nested metadata. A finite score
and one valid choice establish service readiness only.

### D173 and D179 exact pin boundaries

Reject trailing newlines in model keys, revisions and SHA-256 strings before constructing URLs, cache paths or stamps. A normal pinned revision with a nested artifact must still validate. XERJ reg173849621 identified model_stamp, currently filter_plugins/aihost_validators.py:201–205. Pin validation runs in roles/model_registry/tasks/main.yml:16–33 before downloads.

### Controller replay for D173 and D179

Compared with main at 8f117501, snapshot a26d5e28 matched the tracked
llama_cpp_sycl role, validator filter and all model_registry files except
roles/model_registry/tasks/main.yml:19–31. In an isolated archive of that
snapshot, the current tests/test_model_registry_contract.py:399 accepted
a revision consisting of main followed by a newline (1 failure, 27 passes).
Replacing only the task file with the version from 39db4c1c yielded 28
passes with the same snapshot interpreter and collections. Both runs used
`python -m pytest tests/test_model_registry_contract.py -q --tb=short -W error`.
The controller still needs the exact pin checks before B14 acceptance.

### Combined controller source at 35ce3a16

The backport includes the D173 and D179 pin checks. All 28 model registry
tests passed from its clean archive. The llama_cpp_sycl role matched main
at 235a0bb1. Using main's tests/test_llama_contract.py in that archive added
the extra choice, choice error and nested numeric overflow checks at lines
128–157. With the a26d5e28 interpreter and isolated HOME,
`python -m pytest tests/test_llama_contract.py -q --tb=short -W error`
passed all 31 cases. This covers the D168–172 source contracts. The replay
did not contact a GPU, install a binary or restart a service.

### B13 and B14 controller deployment on 16 December 2026

Both scheduled controllers moved directly from 617d1814 to 35ce3a16.
The release passed snapshot validation and its readiness record matched
the public CA inputs for both hosts. The vllm-top binary was byte-identical
to the previous release. Both rendered units passed systemd-analyze verification
and differed only in snapshot paths and revision identifiers.

With reconciliation and watchdog services idle and both locks held, Ansible
installed the two user service files. After daemon-reload, systemctl show
reported both loaded with the new release directory. Both timers were enabled
and active. All seven backup and watchdog unit checksums were unchanged.
No host playbook or worker restart was triggered. The B13 scheduled coverage
limits in 2026-12-15-b13-host-validation.md still apply. Live model registry
and accelerator acceptance remain separate.

### T5820 installed worker identity on 16 December 2026

At 35ce3a16, roles/inference_worker/tasks/main.yml:2–8 selects the container
worker configured in inventory/production/host_vars/ai-5820-01.yml:175–200.
The native SYCL build and fallback installation checks therefore require
separate isolated evidence.

`ansible-playbook -i inventory/production/hosts.yml /tmp/b14live.5CAoV3B0/check.yml --limit ai-5820-01`
passed both read-only tasks with zero changes. Both protected service PIDs and
worker process names at the expected PIDs matched. The running llama-server
selected level_zero:0, affinity mask 0 and SYCL0. It used the expected MiniCPM5
alias and model path, port 8002, context 131072 and parallelism 2.
The container model and host file shared the same device and inode and the
file had a GGUF header. This check did not hash the full model, verify the
image digest, issue inference requests or establish GPU execution.

### T5820 container image and D168 readiness on 16 December 2026

At 35ce3a16, `ansible-playbook -i inventory/production/hosts.yml /tmp/b14ready.Xo63knHL/check.yml --limit ai-5820-01`
passed five tasks with zero changes. After the protected PID checks, Podman
reported the running container at PID 716986 with the same image ID as
the inventory reference and that exact reference in RepoDigests
(inventory/production/host_vars/ai-5820-01.yml:183–196).

An initial root health request failed, consistent with the loopback UID
restriction at roles/inference_policy/templates/aihost-policy.nft.j2:20.
Using the gateway account as in roles/llama_cpp_container/tasks/start_worker.yml:157–173,
the snapshot validator passed health, model discovery and one eight-token-limit
completion on port 8002. It required the MiniCPM5 alias and one nonempty
choice (roles/llama_cpp_sycl/files/validate_llama.py:87–107). Four worker
requests total including the failed health request. This establishes service
readiness only. Physical GPU execution and full model checksum remain unverified.

### T5820 full GGUF digest on 16 December 2026

The local evidence/w1211-04-minicpm5-gpu0/provenance.json:2–6 records
openbmb/MiniCPM5-15B-A2.5B-GGUF revision 9f0e57b2c67d789c4d746ea10090653fa37886c9.
The initial low-priority sha256sum check timed out after 75 seconds (124).
`ansible-playbook -i inventory/production/hosts.yml /tmp/b14hash.LYylFhaY/check.yml --limit ai-5820-01`
then passed five tasks without changes using a 120-second bound on
`ionice -c3 nice -n 19 openssl dgst -sha256 -r`. The 15,971,711,008-byte
MiniCPM5-15B-A2.5B-Q8_0.gguf matched the recorded SHA-256
`ae49af3be3980a40dd8761b9674e73b1324ff1e51afe25044ae3480eb2180f03`.
Host and container paths shared the same inode and device before and after
hashing. Protected process checks passed at both ends. This verifies local
provenance only. DRM client 2013233 on 0000:51:00.0 reported 20,461,084 KiB
resident VRAM. Residency alone does not demonstrate execution.

### T5820 worker compute activity on 16 December 2026

Using controller 35ce3a16, `ansible-playbook -i inventory/production/hosts.yml /tmp/b14cycles.NbTw4jpI/check.yml --limit ai-5820-01`
passed seven tasks with zero changes. The gateway account issued one
authenticated POST to port 8002 at /v1/completions with an eight-token limit
(inventory/production/host_vars/ai-5820-01.yml:183–199 and
roles/llama_cpp_container/tasks/start_worker.yml:167–172). HTTP 200 returned
the expected MiniCPM5 alias and one nonempty completion. Protected service
and worker identity checks passed before and after.

For llama-server PID 716986, DRM client 2013233 on PCI 0000:51:00.0,
drm-cycles-ccs advanced from 160234705586 to 160236909176 (2,203,590 cycles).
This confirms GPU compute activity by that worker during the request window.
Other traffic was not isolated, so the delta cannot be attributed exclusively
to this request or used as a per-request performance measurement.

### D172 native service and validator argument agreement

Render the native service and validator argv with the same role defaults.
A null path selects /var/lib/local-ai/models/fallback.gguf. A configured
path with spaces must remain a single model argument and its basename
must reach both the service alias and the readiness probe unchanged.

At 65a93091 the new Ansible rendering test failed because the model
argument stopped at /srv/models/Model. The validator expected the full
basename. The template now quotes the path and alias individually and
escapes systemd expansion markers. Both scoped XERJ searches missed
the symbol. Local references were roles/llama_cpp_sycl/tasks/main.yml:381
and roles/llama_cpp_sycl/templates/llama-server.service.j2:18–22.
`PATH="$PWD/.venv/bin:$PATH" timeout 150 .venv/bin/python -m pytest tests/test_llama_contract.py -q --tb=short -W error`
passed all 32 cases. systemd-analyze verify accepted both rendered units
with /usr/bin/true substituted for the absent native binary. The native
role defaults disable installation and activation (defaults/main.yml:8–9)
and production inventory enables neither. No worker rollout applies.

### D172 Unicode model identity

The native service must pass the configured UTF-8 model path and basename
unchanged, including characters outside the Basic Multilingual Plane.
Systemd interprets JSON surrogate pairs as separate escapes. A local oneshot
argument capture reproduced corruption of both arguments for 星🌙.gguf.

The new case failed at tests/test_llama_contract.py:407 before the change.
The template at roles/llama_cpp_sycl/templates/llama-server.service.j2:20
now uses Ansible JSON quoting with ensure_ascii=false. Local systemd user
oneshots captured the rendered arguments with Python in place of llama-server.
Default, quoted paths containing %n and ${HOME}, and Unicode all round-tripped.
`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_llama_contract.py -q --tb=short -W error`
passed 32 tests. Native installation and service are disabled by default
(roles/llama_cpp_sycl/defaults/main.yml:8–9) without production overrides.
