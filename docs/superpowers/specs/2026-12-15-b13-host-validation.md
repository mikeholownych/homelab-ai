# B13 host validation

D032–035 require the mounted filesystem to match the exact LV kernel device, target and filesystem before mutation. Reject invalid sizes and reserve inputs. Interpret integral binary sizes consistently and enforce the reserve before creation. A storage-tagged run must reach the LVM guard. Applying a previously staged identical Netplan file must run once after authorization, retry after failure, and leave subsequent unchanged runs idle.

A failed Netplan apply may partially change runtime state. Invalidate any previous success checksum before attempting apply so staging the previous configuration again cannot suppress recovery.

Size and reserve strings must match in full, including the last character. Reject trailing newlines before conversion.

D033 and D214–216 require exact whole-byte LVM reports. Accept integers and decimal strings with only zero fractional digits. Reject floats, exponents and fractional bytes before mutation. A one-byte deficit or excess must remain detectable above 2^53.

XERJ prefix storb133298 located the storage preflight in lvm.yml. roles/storage/tasks/lvm.yml:7–8, :85–98 and :122–137 validate sizes, reserves and kernel device identity. playbooks/baseline.yml:47 and roles/storage/tasks/main.yml:18 propagate storage tags. roles/networking/tasks/main.yml:117 and roles/networking/handlers/main.yml:22 compare and persist the installed checksum only on successful application. Four initial regressions failed. All nine tests in tests/test_storage_contract.py passed with local Ansible, simulated device reports and a temporary Netplan executable that failed once before succeeding. No physical device operations or live networking changes.

D077–078 require MS-S1 reports to evaluate AMD driver, render node, ROCm GPU and required NPU evidence without Intel runtime checks. Missing observations must remain untested and failures must block. Independent Intel validation must run the current environment's XPU probe into the shared evidence directory before aggregation without installing or promoting a runtime.

A reused evidence directory must never supply an earlier XPU result when a probe exits without writing the validation file. Require a fresh status consistent with the exit code.

XERJ prefix ahb13agg77413 located aggregate_validation.py:486 and validate.yml:8 before edits. profiles/hardware/ms_s1_max_strix_halo.yml:4 selects ROCm. roles/hardware_validation/files/classify_hardware.py:336–344 supplies the hardware and PCI rules. roles/validation/files/aggregate_validation.py:56–66 selects AMD checks. playbooks/validate.yml:27–34 invokes roles/pytorch_xpu/tasks/collect_validation.yml:2–19 for Level Zero only. roles/pytorch_xpu/files/validate_xpu.py:9–19 supplies the count fields. Three initial cases failed and a missing script separately reproduced stale success. All 17 aggregation tests passed with classifier fixtures and a temporary local XPU probe covering success, missing executable script and structured failure. No physical GPU qualification was performed.

D079–085 require explicit Boolean provenance, authoritative firmware evidence and consistent BDF-bound Level Zero UUIDs and complete XPU ordinals. Inspect every current BAR size. Only the approved integrated devices of a profile explicitly exempting PCIe may omit link fields. Report the bound driver, leaving unknown or ambiguous driver provenance unset.

All UUID aliases recognized by the collector must agree across Level Zero, PCI and GPU records even when level_zero_uuid is absent. A partially observed driver set cannot establish a host-wide driver.

XERJ prefix b13hw0796721 found collect_hardware.py:250 and classify_hardware.py:313 before edits. roles/hardware_validation/files/classify_hardware.py:98–101, :155, :177–190 and :239–244 enforce raw identities, ordinals, firmware evidence and explicit provenance. roles/hardware_inventory/tasks/main.yml:33 passes the profile to roles/hardware_inventory/files/collect_hardware.py:267. Its lines 51–72, 131–162 and 256–260 handle PCIe applicability, BARs, conflicting identities and observed drivers. Eleven initial cases and a separate parser conflict case failed before remediation. All 46 hardware tests passed. An isolated Ansible role with the actual collection task and a stub verified the MS-S1 profile environment. No physical host acceptance was attempted.

D086–095 require current per-key sysctl evidence, all online governors, size and count for HugeTLB, and verified host capacity before reservation. CPU errors and mismatches outrank unsupported EPP and any actual write counts as change. Kernel drift must gate enforcement. Refresh telemetry after enforcement, preserve the first NUMA baseline across drift and reject empty checksum manifests.

The power helper must use the kernel online CPU list even when a listed CPU lacks cpufreq. Ignore offline directories and fail governor validation on missing online attributes or invalid ranges.

XERJ prefix b13tun0869231 located emit_checks.yml:6 and set_cpu_power.py:80 before edits. roles/os_tuning/tasks/main.yml:24, :151 and :197 gate kernel drift, refresh telemetry and preserve the NUMA baseline. tasks/safety_gates.yml:8–13 requires host memory. files/collect_telemetry.py:53 and :187 collect online CPU and sysctl observations. tasks/emit_checks.yml:14–64 compares those and HugeTLB size and count. files/set_cpu_power.py:95 prioritizes outcomes and tasks/apply_cpu_power.yml:50–51 and :71 consume them. kernel/checksums/validate_checksums.py:55 rejects empty input. Six cases initially failed. All 42 tuning tests passed, including repeated NUMA drift, disposable enforcement and isolated CPU power writes. The real repository checksum manifest verified three files. No host tuning was applied.

D197–203 require a second unchanged baseline pass including handlers, a hard reboot boundary and fresh per-attempt checkpoints only for completed validation. Unknown statuses cannot produce a healthy aggregate. Only timezone-aware completions within the closed observation window count.

Each runtime phase must discard prior validation and promotion return codes before role selection. A skipped role or an enabled role without fresh results must leave its checkpoint unaccepted.

XERJ prefix ahb13c197463 located playbooks/commission.yml:19,32 before edits. playbooks/commission/begin.yml:10 invalidates stale acceptance. playbooks/commission.yml:160–198 repeats commission/baseline.yml:2–27 with handler flushes using playbooks/strategy_plugins/commission_linear.py:7–10 and the installed Ansible linear strategy queue hook. Recheck that private hook on Ansible upgrades. Commission lines 322–337, 514–521 and 582–599 gate reboot and runtime acceptance with roles/pytorch_xpu/tasks/main.yml:205. roles/validation/files/aggregate_validation.py:171 and :429 reject unknown statuses and out-of-window or naive timestamps. Ten initial failures, then 27 passing tests in tests/test_validation_aggregation.py including isolated localhost convergence and drift with role doubles. YAML lint and syntax passed. No physical commissioning performed.

D204–207 require explicit physical provenance, independent unique UUIDs and valid nonnegative ordinals. Warnings must preserve evidence and exit nonzero. A simulated pass may still generate fixture evidence but commissioning must demand explicit physical acceptance before either checkpoint.

Persist a missing provenance failure in hardware.json. Compare equivalent compact and hyphenated UUIDs as the same identity across devices.

XERJ b13hw0796721 returned an older _finalize at classify_hardware.py:213. Verified roles/hardware_validation/files/classify_hardware.py:239–255 on disk. D204–206 already passed including added negative ordinal coverage. Two D207 regressions failed before edits. Lines 386–387 now return 4 for warnings after evidence writes. playbooks/commission.yml:424–433 independently checks physical provenance and acceptance. All 49 tests passed including an isolated Ansible assertion with five reports. YAML lint and syntax passed. No live GPU validation performed.

D208–212 require discovery of 3D controllers, approved integrated GPUs without link data, all current BAR sizes and the observed kernel driver. MS-S1 physical acceptance requires a DSP agent matching the NPU name. Missing or conflicting device types must block acceptance.

Preserve named ROCm agents with missing or conflicting Device Type fields as unverified so another DSP observation cannot mask them.

XERJ b13hw0796721 located older parse_lspci and _classify_rocm references. On disk roles/hardware_inventory/files/collect_hardware.py:51–74, :256–260 and :361 cover approved exemptions, controller discovery, multiple BARs and observed drivers. roles/hardware_validation/files/classify_hardware.py:300–303 requires consistent DSP evidence per tests/test_hardware_inventory_rocm.py:53–57. Four regressions reproduced before changes. All 11 targeted tests passed including mixed DSP and CPU observations. No live inventory collected.

D213–216 require exact mount identity, binary capacity accounting for 512M and 1T, preservation of oversized volumes and post-apply capacity evidence for exactly one matching VG/LV pair. Missing or ambiguous observations must fail before writing evidence.

Require one matching volume group with observed total and free bytes. Zero free space is valid. Missing capacity must never be reported as zero.

XERJ storb133298 located lvm.yml:33. Verified roles/storage/tasks/lvm.yml:85–104 and :122–148 for D213–215, including uppercase binary units and shrink disabled. D216 reproduced 1024 instead of 8192 bytes with another group's LV listed first. Lines 226–262 now require a single sized match by both names. All 11 storage tests passed including local Ansible evidence writes and rejection of absent and duplicate matches. No live volumes touched.

### D216 capacity evidence integrity

XERJ storb133298 vg_free returned lvm.yml:24. On disk roles/storage/tasks/lvm.yml:239–247 must reject Boolean, fractional and negative byte counts before writing. Accept zero free bytes and integral decimal formatting from LVM. Free bytes may not exceed group size.

tests/test_storage_contract.py:215–235 reproduced a successful write for Boolean free space. After the guard change at roles/storage/tasks/lvm.yml:242–249, all 11 storage tests passed locally, including rejection of fractional and excess free capacity and acceptance of integral decimal group size. No live storage operations.

D032, D213 and D216 require a unique target group and at most one matching logical volume before mutation. Existing volumes require either a successful probe with the declared TYPE field or a clean no-signature result. An ambiguous or failed probe cannot authorize formatting.

D032–035 and D213–216 replay on 6133646 failed six checks. An unrelated mount passed, 512M became zero, storage tags skipped the guard, staged Netplan never applied, shrink protection was absent and the wrong group supplied 1024 bytes instead of 8192. Before the added preflight checks, duplicate targets and ambiguous probe results passed. After isolating evidence paths by case, all 13 tests passed with local Ansible, simulated device reports and a temporary Netplan executable. No physical storage or network changes were performed.

D077–078 and D201 require contradictory hardware rules to block acceptance, malformed lists to remain untested and reused runs to discard both XPU output files. D199 requires an executed successful command with an integer zero result for each enabled runtime.

### Validation replay for B13 and B22

At 6133646, 32 of 33 selected cases failed. Checking the checkpoint and worker list first exposed retained stale acceptance and the retired vLLM worker directly. Five additional cases failed in the working tree before correcting duplicate and malformed rules, stale runtime output and command result checks. All 49 tests passed with local fixtures and simulated host evidence using `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_validation_aggregation.py -q --tb=short`. Installed host behavior remains unverified.

D207 requires an executed, successful hardware command with integer exit code zero before any checkpoint write. A passing report cannot override a failed, skipped or malformed command result.

D079–D085 and D204–D207 replay against 6133646 produced 20 failures in selected hardware cases. The expanded D207 Ansible fixture also failed before the command checks were added. Local verification passed all 55 cases with `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_hardware_validation.py -q --tb=short`. This covers fixture observations and local Ansible conditions only.

D092 requires the HugeTLB capacity comparison to retain MemTotal precision to the KiB. Only a unique, positive integer observation with the kernel kB unit can authorize a reservation. D091 requires a single changed governor or EPP to produce a changed result even if the other setting already matches.

D086–D095 replay at 6133646 exposed governor drift, unsupported EPP masking exit 4, a lost change, missing refresh, late kernel enforcement checks, persistent NUMA drift, missing capacity evidence and empty checksum acceptance. Separate local Ansible assertions reproduced false passes for sysctl drift and wrong HugeTLB size. Before the precision correction a 4 GiB reservation at 25% passed with 16,777,215 KiB of RAM. The boundary now rejects that observation and accepts 16,777,216 KiB. All 45 local cases passed with `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_tuning_contract.py -q --tb=short`. No host tuning was applied.

D211 requires one unambiguous, nonempty driver name per PCI function. An empty field must never consume the following line. D212 requires conflicting device types to block NPU acceptance even when field spacing differs.
A conflicting CPU agent identified by `Name : aie2p` must block acceptance even when another agent reports the expected DSP. An empty name cannot consume the next field.

D208–D212 replay at 6133646 produced 14 failures and 5 passes. Calling the baseline parser with its original two arguments confirmed the missing-link rejection and omitted 3D controller. Three additional working-tree failures exposed a blank driver consuming the next line, conflicting drivers being accepted and a spaced CPU type being overlooked. All 19 fixture tests passed after correction with `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_hardware_inventory_rocm.py -q --tb=short`. Physical collection remains unverified.

## Source verification by defect

The baseline is `6133646`. The revisions below cover local fixtures and rendered tasks. Physical acceptance requires observations from the target hardware.

| Defects | Revisions | Scope |
|---|---|---|
| D032–D035, D213–D216 | `d299acb` | Storage identity, sizing, capacity and network application |
| D077–D078, D197–D203 | `283de21` | Backend-specific validation, fresh observations and commissioning |
| D079–D085, D204–D207 | `283de21`, `18c29c7` | Hardware classification, collection and commissioning gates. The additional regression cases landed in `5901beb`. |
| D086–D095 | `99f9917` | Tuning, telemetry and kernel checks |
| D208–D212 | `18c29c7` | PCI devices, driver binding and ROCm inventory |

### T5820 installed memory follow-up

The four 16 GiB DIMMs on ai-5820-01 set a 64 GiB target. Keep the existing 4 GiB tolerance for kernel reservations. Accept 61.22 GiB usable and both tolerance boundaries. A return to 32 GiB must warn and prevent physical acceptance. Missing optional PSU telemetry remains informational.

### D078 installed dual XPU acceptance

At 1aec362 the installed T5820 validator matched
roles/pytorch_xpu/files/validate_xpu.py:9–52 by SHA-256
`017f2b5ef8d9f323b7228da17c008018556be87f62b7b41f9c0d752e5aebb211`.
Using Ansible restricted to ai-5820-01, with a fresh directory
`d=/var/tmp/b13-xpu.bIAQ44Cm`, the following command passed.

```sh
timeout 45 /opt/local-ai/pytorch-xpu/current/bin/python /usr/local/libexec/local-ai-validate-xpu --expected-count 2 --output "$d/runtime.json" --validation-output "$d/xpu-validation.json"
cmp "$d/runtime.json" "$d/xpu-validation.json"
```

Both outputs had SHA-256
`50086c0cdca68785c046a923b3e44f1dea12ed80ffc7fb0808601a707aec541a`.
PyTorch 2.12.1+xpu reported physical acceptance and simultaneous visibility
of xpu:0 and xpu:1, both Arc Pro B65 devices with 31.891 GiB each.
Both synchronized scalar additions returned 3.0. The llama and Strata
service and child PIDs stayed at 716962/716986 and 716954/717199.
PyTorch warned that NumPy was absent. The role lock does not specify it
and this probe does not exercise NumPy conversion. This check did not
promote an environment or run the full commissioning workflow.

`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gpu_stack_contract.py -q --tb=short`
passed 24 tests.

### D199 and D200 runtime result overrides

After invalidating the old checkpoint, require effective runtime results to
be empty before role execution. A pinned successful return code must never
qualify a skipped role. Stop the attempt with a not_tested checkpoint.

XERJ ahb13c197463 located the indexed commission.yml:19. At 13931d1,
`.venv/bin/pytest tests/test_validation_aggregation.py -q --tb=short -k pinned_results`
produced two false passes with successful results supplied as extra variables.
The PyTorch role was skipped and the inference role supplied no validation.
The checks at playbooks/commission.yml:497 and :569 rejected both overrides.
Both focused cases and all 54 tests in the file passed with local role doubles.

Read-only inventory of /var/lib/local-ai/evidence/checkpoints showed T5820
records dated September 9 and MS-S1 records dated November 21. Neither set
included explicit physical_acceptance fields. These historical records do
not demonstrate a current full commissioning run. They remain unchanged.

### Dual-B65 contract consistency

At 3e7ee1b6 tests/test_data_contracts.py:39 still expected 32 GiB of host
memory after 607dbab0 updated profiles/hardware/d5820_dual_b65.yml:68–72.
Require 64 GiB from four 16 GiB modules in both T5820 fixtures and preserve
the P620 target of 48 GiB. Keep the independent per-GPU 32 GiB assertion.
XERJ b13hw0796721 located classify_hardware.py:90. The host check reads
the target and tolerance at roles/hardware_validation/files/classify_hardware.py:237–241.

The original hardware profile subtest failed with 32 != 64 at line 91.
`.venv/bin/pytest tests/test_data_contracts.py -q --tb=short` passed
14 tests and 14 subtests after the expectation and fixture checks changed.
The T5820 reconciliation snapshot profile matched the checkout byte for byte.

### D032 storage identity across physical volumes

XERJ storb133298 search "physical volumes" located lvm.yml:33 in the
indexed preflight. At ae7025a9 roles/storage/tasks/lvm.yml:79–87 takes
the first matching physical volume. Require exactly one row for each
expected path before mutation. Reject missing or repeated matches in
either order. Permit unrelated devices alongside a unique correct match.

### D078 XPU count consistency

XERJ ahb13agg77413 search xpu located aggregate_validation.py:276.
roles/pytorch_xpu/files/validate_xpu.py:9–27 emits integer device counts.
When a PASS report contains both historical and current count fields,
each must be an integer matching the profile. Reject contradictory or
float-valued counts. Keep support for consistent historical evidence.

### D080–D081 repeated PCI observations

XERJ b13hw0796721 def classify located classify_hardware.py:22 in the
snapshot. At 9cd8644d roles/hardware_validation/files/classify_hardware.py:82
indexes PCI rows by address. Require exactly one row for each approved GPU
address regardless of order or case. An earlier contradictory UUID or XPU
ordinal must block physical acceptance even if the last record is correct.

### D082 unavailable firmware sources

XERJ b13hw0796721 def _above_4g_check located classify_hardware.py:154
in the snapshot. At c3489ebd roles/hardware_inventory/files/collect_hardware.py:338
uses "not exposed by Linux sources" when firmware evidence is unavailable.
Treat this marker and the shorter "not exposed" fixture marker as missing
even with an authoritative true value. Ignore case and whitespace.
Retain the positive bios_setup_export control.

### D086 exact sysctl readback

XERJ b13tun0869231 search sysctl located the tuning role main.yml.
At 424f3fd2 roles/os_tuning/tasks/apply_memory.yml:43–44 converts malformed
readback to zero or truncates fractions. Require successful command exit and
the declared integer in decimal form. Empty, invalid and fractional output
must fail even for a zero target. A matching zero must pass.

### D087–D089 CPU discovery errors

XERJ b13tun0869231 search governor located set_cpu_power.py:80 in the
snapshot. At 34d80fc6 roles/os_tuning/files/set_cpu_power.py:44–47
classifies a missing online CPU list as optional EPP unavailability.
roles/os_tuning/tasks/apply_cpu_power.yml:51,71 accepts that outcome.
Require exit 1 during application and validation if CPU discovery fails,
including EPP-only profiles. Reserve exit 5 for an absent optional
attribute on a known online CPU. Do not write on discovery failure.

### D092 boot reservation consistency

XERJ b13tun0869231 search "hugepages capacity safety" located main.yml:5.
At 24fa7fcb roles/os_tuning/tasks/main.yml:69–82 merges raw boot options
after safety_gates.yml:4–23 checks only structured reservations.
Reject raw HugeTLB counts or page sizes outside the capacity-checked
declaration before enforcement. Allow exact duplicates and unrelated settings.

### D197 first-pass counter provenance

XERJ ahb13c197463 search "baseline idempotency" located commission.yml:19.
At 8408a796 playbooks/commission.yml:169–182 compares a set_fact snapshot
against the strategy counter. After invalidating stale acceptance, reject
a preexisting snapshot before either pass. A supplied expression tracking
the live counter must never turn second-pass drift into a pass.

### D198–D200 OMIX reboot observation integrity

XERJ ahb13c197463 search "reboot checkpoint" returned commission.yml:42
in the index. At cd8d183a playbooks/commission.yml:285–344 reads the
marker then trusts two overridable variables. With the marker present,
an inherited false reboot flag must not bypass the stop or write pass.
Reject a supplied stat result after invalidation and before installation.
Require downstream inference evidence to stay not_tested in either case.

### D201–D203 malformed validation and timestamp precision

XERJ ahb13agg77413 def _inference_check located aggregate_validation.py:358.
At 254fbe10 roles/validation/files/aggregate_validation.py:168–176 assumes
a check object. A malformed blocking record must produce BLOCKED even
when the other checks pass. Lines 438–445 must reject malformed offsets
and preserve the upper time bound for fractional seconds beyond Python
microsecond precision. Accept equivalent exact instants and earlier
nanosecond observations. The producer uses UTC ISO timestamps at
orchestrator_runtime/evidence.py:407.

### D204–D207 physical acceptance provenance at commissioning

XERJ b13hw0796721 def _finalize and ahb13c197463 search gpu_validation
located the classifier and commissioning phase. At 254fbe10
roles/hardware_validation/files/classify_hardware.py:254–270 allows
simulated observations to pass comparison without physical acceptance.
playbooks/commission.yml:430–442 must reject inherited result or report
variables before dispatch, after invalidating both checkpoints. Only a
fresh physical pass may write both acceptance records.

### D208–D211 numeric display class discovery

XERJ b13hw0796721 def parse_lspci located collect_hardware.py:50.
At 1e4bc045 roles/hardware_inventory/files/collect_hardware.py:69–76
uses English labels anywhere in the header. Prefer the numeric VGA,
3D and display class fields from lspci -Dnnvv. An unknown class label
must not hide an accelerator or bypass its link check. An unrelated PCI
class with VGA in its device name must not supply GPU driver evidence.
Preserve label-based discovery when numeric class fields are absent.

### D212 contradictory ROCm agent names

XERJ b13hw0796721 def parse_rocminfo located collect_hardware.py:203.
At b621cd27 roles/hardware_inventory/files/collect_hardware.py:231–238
keeps only the first Name field. Preserve each disputed top-level name
with unknown type so classify_hardware.py:315–318 blocks NPU acceptance
even alongside a healthy DSP. Ignore nested ISA names. Repeated identical
agent names remain unambiguous.

### D213 mounted filesystem root

XERJ storb133298 search "mount target" located lvm.yml:15 in the snapshot.
At 4164a906 roles/storage/tasks/lvm.yml:37,135–152 compares the target,
filesystem and kernel device. For whole-volume mounts, require findmnt
FSROOT / as well. Reject an unknown root and a bind mount of a subdirectory
on the same device before any mutation. A root mount via a device alias passes.

## Controller snapshot verification on 16 December 2026

The five backports from baseline `617d1814` through `a26d5e28` change eight
files. All eight match main at `5662d995`. The regression files came from
main. Each ran separately in an isolated checkout with warnings as errors.

| Test file under tests/ | Baseline failures | Backport | Passing after change |
| --- | ---: | --- | ---: |
| test_validation_aggregation.py | 16 | 124a0b65 | 72 |
| test_hardware_inventory_rocm.py | 6 | 461f454c | 30 |
| test_hardware_validation.py | 4 | 87b9c067 | 69 |
| test_storage_contract.py | 2 | 31abdbf3 | 15 |
| test_tuning_contract.py | 3 | a26d5e28 | 48 |

The initial storage runs also failed the tag guard because Ansible lacked
the collection path. With collections available, the baseline guard passed
and the mount identity and unique membership tests still failed. Replaying
the complete file with the built snapshot's LVM tasks passed all 15 cases.

```sh
HOME="$p" ANSIBLE_COLLECTIONS_PATH="$s/.ansible/collections" "$s/.venv/bin/python" -m pytest tests/test_storage_contract.py -q --tb=short -W error
```

Here `p` is the isolated test checkout and `s` is the built snapshot.
The snapshot readiness record matched both production CA inputs. The
vllm-top binary matched the previous build byte for byte and both rendered
units passed systemd verification. These checks cover preparation only.
They do not establish controller activation or live commissioning, storage
changes or tuning on either host.

### Scheduled coverage at a26d5e28

Both rendered controllers select reconcile.yml. At playbooks/reconcile.yml:6–19
that play imports inference and records a stamp. The roles at
playbooks/inference.yml:174–212 omit the B13 roles. A successful scheduled
stamp therefore cannot verify these changes on either host.

Production ansible-inventory --host resolved storage_lvm.enabled and
features.os_tuning to true on both targets. See inventory/production/host_vars/
ai-5820-01.yml:29,64–65 and ai-ms-s1-max-01.yml:32,424–425.
Storage applies through playbooks/baseline.yml:44–51 and tuning through
playbooks/site.yml:69–72. Neither is dormant. The separate validation path
at playbooks/validate.yml:17–37 selects inventory, classification, tuning
discovery and aggregation with tuning mutations disabled. Keep live storage
and tuning acceptance separate from that path and from the commissioning
evidence checks at playbooks/commission.yml:418–448.

### T5820 storage verification on 16 December 2026

From deployed controller 35ce3a16, a temporary play included the storage
role's lvm task file with runtime management disabled. It also required an
enabled declaration, an existing LV and successful findmnt and blkid probes
so an absent device or mount could not skip acceptance.

`ansible-playbook -i inventory/production/hosts.yml /tmp/b13storage.UQN9uNTv/check.yml --check --limit ai-5820-01 -e storage_manage_runtime=false`
returned 16 ok, 12 skipped, zero changed, failed or unreachable.
Both expected PVs had unique membership in ubuntu-vg. The existing
local-ai-lv met the 550 GiB minimum. The XFS mount at /var/lib/local-ai
matched the kernel device and filesystem root (inventory/production/host_vars/ai-5820-01.yml:64–74,
roles/storage/tasks/lvm.yml:67–153). Creation, formatting, mounting and
evidence writes were excluded. This check covers only the existing T5820 layout.

### T5820 CPU and memory readback on 16 December 2026

At 35ce3a16, `ansible-playbook -i inventory/production/hosts.yml /tmp/b13cpu.DDWfB58z/check.yml --limit ai-5820-01`
confirmed the selected d5820_dual_b65 profile and completed six tasks with
zero changes or failures. The snapshot's roles/os_tuning/files/set_cpu_power.py
ran with `--validate --governor performance --epp performance`. Both reports
matched all eight online CPUs with empty mismatch lists. The output of
`sysctl -n vm.swappiness vm.dirty_ratio vm.dirty_background_ratio vm.zone_reclaim_mode`
matched 1, 10, 5 and 0 exactly (profiles/tuning/d5820_dual_b65.yml:14–16,47–51).
This confirms current values only. It does not exercise enforcement or reboot persistence.

### T5820 hardware classification on 16 December 2026

From 35ce3a16, `ansible-playbook -i inventory/production/hosts.yml /tmp/b13hw.tKUhEX47/check.yml --limit ai-5820-01`
ran the inventory collector once with the selected d5820_dual_b65 profile
(inventory/production/host_vars/ai-5820-01.yml:11 and
roles/hardware_inventory/tasks/main.yml:29–40). The one changed task wrote
private JSON files on the controller. After correcting their local ownership
while retaining mode 0600, the same observation was classified locally with
`python roles/hardware_validation/files/classify_hardware.py --profile "$p/expected.json" --observed "$p/observed.json" --output-dir "$p/out"`
where p is the temporary play directory.

The classifier exited 0 with 12 passes. Machine, CPU, GPU count and model,
absence of unexpected GPUs, GPU memory, Level Zero, dual PCI address correlation,
Resizable BAR, above-4G decoding, PCIe link health and memory capacity passed.
PSU inventory remained informational and not tested. No host configuration
changed. This classification does not exercise inference or commissioning.

### MS-S1 hardware classification on 16 December 2026

The a9144051 controller collector, classifier and MS-S1 profile matched
8097cec0 byte for byte. From that snapshot, with p=/tmp/ms-hw.pJJ1tlY4,
`.venv/bin/ansible-playbook -i inventory/production/hosts.yml "$p/check.yml" --limit ai-ms-s1-max-01`
ran the collector once. The sole changed task wrote private controller
files (0600 in a 0700 directory). No host configuration changed.

`.venv/bin/python roles/hardware_validation/files/classify_hardware.py --profile "$p/expected.json" --observed "$p/observed.json" --output-dir "$p/out"`
exited zero with simulated=false and 13 passes. ROCm reported gfx1151
as GPU with 61.3 GiB and aie2p as DSP. The GPU driver, render node,
amdxdna module and /dev/accel/accel0 checks passed
(roles/hardware_validation/files/classify_hardware.py:273–328,
profiles/hardware/ms_s1_max_strix_halo.yml:71–74). Above-4G decoding,
Resizable BAR and PCIe link checks were inapplicable to this integrated
GPU. Optional PSU telemetry remained untested. This verifies physical
classification for D077 and D208–D212, excluding inference and aggregate
report publication.

### D077 installed aggregator with physical evidence on 16 December

Ansible fetch retrieved /usr/local/libexec/local-ai-validate-aggregate
from MS-S1. It matched roles/validation/files/aggregate_validation.py at
1037ea07 byte for byte. A private local replay used the preceding physical
hardware.json and pci.json, the selected profile JSON and node ID
ai-ms-s1-max-01. All six AMD driver, render, GPU and NPU checks passed.
No Level Zero, PyTorch XPU or Intel stack check appeared. The overall
report remained NOT_TESTED because this replay supplied hardware inputs only.

Two simulated copies exercised roles/validation/files/aggregate_validation.py:154–156,190–195,289–323.
Removing rocm_npu_agent yielded NOT_TESTED for that check. Appending a
conflicting failed observation yielded BLOCKED for the check and report,
one blocking failure and exit 1. All three documents passed
schemas/validation.schema.json. No managed report was replaced.

### D078 current Intel XPU evidence on 16 December 2026

The installed T5820 validator and aggregator matched the SHA-256 digests
of roles/pytorch_xpu/files/validate_xpu.py and roles/validation/files/aggregate_validation.py
at 433ab6db. From controller a9144051,
`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/xpu39.pl9F0oxp/check.yml --limit ai-5820-01 -e "root=$PWD"`
ran roles/pytorch_xpu/tasks/collect_validation.yml:2–42 once in a fresh
temporary directory. Ten tasks succeeded. Changes were temporary directory
creation, transfer of the report to the controller and directory removal.
Both worker units and their child processes retained their PIDs.

PyTorch 2.12.1+xpu saw both Arc Pro B65 devices in one process. Each
reported 31.891 GiB and returned 3.0 for the tensor sum. The local aggregator
combined that report with the earlier physical hardware and PCI files.
Level Zero and PyTorch XPU passed. Omitting the XPU report yielded
NOT_TESTED for that check. Changing only observed_count to one in a
simulated copy yielded BLOCKED and exit 1. All three reports passed
schemas/validation.schema.json. This verifies the collection role and
aggregation separately. The complete validation play was not run and
the hardware-only report remained NOT_TESTED overall.

### T5820 installed aggregate with live checks on 16 December 2026

From a9144051, the temporary play reused roles/validation/tasks/main.yml:35–76
with the real inventory, installed tuning input and a private evidence
directory containing the earlier T5820 hardware, PCI and XPU observations.
It captured the validator exit code for explicit assertions. The first
run observed validated completions at 16:00:50 UTC for MiniCPM5 and
16:20:32 UTC for Strata. No inference was generated by the checks.

`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/val40.5H9BnOei/check.yml --limit ai-5820-01 -e git_commit_sha="$(git rev-parse HEAD)"`
confirmed exit zero, simulated=false and overall PASS. Twenty checks
passed and six were inapplicable. Explicit assertions confirmed required
services, reconciliation freshness, Vault login and self-revocation,
both workers' completion evidence and Intel stack acceptance
(inventory/production/host_vars/ai-5820-01.yml:40–56). Both runs removed
their temporary host directories. This verifies installed aggregation
with existing observations. It does not establish new commissioning,
reboot persistence or publication of a complete validation play.

### Additional finding — MS-S1 live validation inputs

The exclusive Loom deployment must check the active worker, gateway,
node exporter and metrics timer, controller stamp and a recent validated
completion from the selected worker. An inactive required unit fails.
A retired worker's completion cannot satisfy the live worker check.
Keep Vault access untested until its applicability or credentials are
established. Use existing evidence without originating inference.
