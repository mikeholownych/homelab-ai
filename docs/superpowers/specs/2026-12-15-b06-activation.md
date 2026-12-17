# B06 Gateway activation recovery

## D518 R5 readmission after failed activation

When the gateway activation rescue restores the previous files, it must
readmit the exact workers drained by that activation before waiting for strict
gateway readiness. Strict readiness is impossible while every worker remains
drained, so waiting first strands the admission barrier until the recovery
deadline. Reuse `tasks/r5_restore.yml` so ownership stamps, zero in-flight work,
fresh healthy observations, and the pre-activation release identity are all
checked before any worker is readmitted. If any check fails, preserve the
drains and the activation journal for operator attention. After verified
readmission, retry the durable recovery helper and require its restored receipt
before reporting the original activation failure.

D514 requires observed inactive state before removing first-install files and before terminal cleanup. Wait within the recovery deadline without repeating the stop. D515 requires any requested restart to replace the prior invocation, even for a configuration-only rollback. D516 requires the restored files to match their recorded presence, bytes and modes at verification. D517 requires a valid pending journal to remain recoverable when the historical receipt is malformed. Retain manual-attention evidence on timeout or drift.

XERJ prefix ahfix6133646act514 located roles/orchestrator_gateway/files/gateway-activation.py:249. Reviewed receipt cleanup at lines 261–267 and rollback at lines 314–349. Eight tests failed initially. An additional case showed that a partial receipt with matching ID could still discard recovery data. After corrections, .venv/bin/pytest tests/test_gateway_activation_journal.py -q --tb=short passed 25 tests, including local Ansible template comparison and simulated asynchronous service operations. D514–D517 are Green locally pending review and installed verification. Keep pending journals intact when reverting the helper. Older versions do not recognize the new restore_files step, so finish pending recovery before downgrading.

D517 also covers deeply nested invalid history and a matching historical receipt with a nonfinite completion time. Neither can establish completion. Recovery must restore the pending baseline in both cases.

Both additional cases failed before the change at roles/orchestrator_gateway/files/gateway-activation.py:275–283. The targeted file now passes all 27 cases.

## D517 terminal receipt compatibility

A historical receipt must describe a terminal transition possible from the
pending phase. A prepared transaction has no terminal outcome. Activation
can finish as accepted, while rollback can finish as restored only at the
verification step or as stopped on first install at the start step. Preserve
the late recovery paths from failed state. XERJ ahfix6133646act514 resolved
recover at indexed gateway-activation.py:249. Check the actual finish calls
at roles/orchestrator_gateway/files/gateway-activation.py:291–385.

D515–D516 require an active, unchanged invocation across strict health checks and a complete file comparison before issuing acceptance or restoration receipts. A retry after a transient transition must finish without another restart.

Five regression cases failed before the change at gateway-activation.py:196–245. All 38 activation tests passed after the change, including repeated commit and recovery with simulated systemd transitions.

## Recovery across helper invocations

D514–D517 require a fresh helper reading the same journal to leave terminal
receipts unchanged without repeating service mutations. Unrepaired file drift
must remain latched across invocations. After exact manual repair, verify
restoration before returning idle on a further invocation.

XERJ ahfix6133646act514 located gateway-activation.py:249. The helper installed
by roles/orchestrator_gateway/tasks/main.yml:837–843 matched the tested file
on ai-5820-01 and ai-ms-s1-max-01 by SHA-256
`207d204f67ee2cd9bb5c37f309f74f160c78316018b5122a76f1442cde2019b2`.
Read-only Ansible checks on each host found an active recovery timer,
an accepted last.json and no pending journal. This establishes installed
identity and normal state. Service interruption was simulated locally.

With the updated test file and the helper from 6133646,
`python -m pytest tests/test_gateway_activation_journal.py -q --tb=short -k 'first_install_waits or async_same_release or delayed_restore or malformed_history'`
failed all eight selected cases. With the matching installed revision,
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_activation_journal.py -q --tb=short`
passed 38 cases. The fresh helper at tests/test_gateway_activation_journal.py:43
checked receipt bytes, pending state and absence of repeated service mutations.

### D517 receipt replay follow-up

XERJ ahfix6133646act514 query receipt, gateway-activation.py:229 in the index.
At 63a62a4e gateway-activation.py:247–252 and 296–308 read the same receipt.
After cleanup a matching accepted ID requires a nonblank target, an explicit
previous release (null for first install) and a finite nonnegative completion
time. Reject ambiguous keys without changing evidence. With pending state,
ignore ambiguous output and resume normal recovery from the durable journal.

At 63a62a4e all nine cases selected by `-k 'commit_replay or duplicate_receipt'`
failed because malformed output was accepted. After sharing the parser,
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_activation_journal.py -q --tb=short`
passed 47 cases using temporary journals.

### D517 interrupted deletion of terminal metadata

XERJ ahfix6133646act514 located commit at gateway-activation.py:229.
At ff65fe9c the cleanup at roles/orchestrator_gateway/files/gateway-activation.py:192,325
can lose metadata.json before removing pending. Interrupt deletion after
removing metadata for accepted and restored transactions. A fresh helper
must preserve the terminal receipt, remove residual snapshots and perform
no service actions. A subsequent recovery must be idle.

All four test_partial_terminal_cleanup_preserves_receipt cases failed
at ff65fe9c. Rename pending to .completed and sync its parent before
deletion. Keep cleanup errors separate from service recovery failures.
The four focused tests and all 51 tests in tests/test_gateway_activation_journal.py
passed. SystemExit and OSError simulate interrupted cleanup with fixture services.
