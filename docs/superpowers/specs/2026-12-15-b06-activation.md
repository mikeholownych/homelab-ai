# B06 Gateway activation recovery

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
