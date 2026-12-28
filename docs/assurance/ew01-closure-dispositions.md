# EW-01 closure dispositions

The historical thread inventory is in ew01-review-register.md. The entries below
address the latest review of 49dfec6ba4cdb94760020d1d9845c4c67ea3f884.
Review resolution remains with the reviewer. Qualification results and the exact
tested revision are recorded separately.

| Finding and source | Root cause and correction | Regression and mutation |
|---|---|---|
| H-01 [5075546780](https://github.com/mikeholownych/homelab-ai/pull/68#discussion_r5075546780) | Critical mutations could be skipped after the EPQ step failed. Run an independent required job. Keep EPQ verification on the fast gate. | test_independent_mutation_job_invariant, CLOSURE-independent-job |
| H-02 [5075546828](https://github.com/mikeholownych/homelab-ai/pull/68#discussion_r5075546828) | Repeated HEAD resolution could attribute different snapshots to one run. Pin a clean commit once, bind dependencies and verify restoration. | test_pinned_revision_invariant, CLOSURE-pinned-revision, HARNESS-source and HARNESS-cleanup |
| H-03 [5075546836](https://github.com/mikeholownych/homelab-ai/pull/68#discussion_r5075546836) | Directory ordering could select historical evidence. Select the explicit system-spec binding. Separate historical authenticity from current authorization. | test_historical_authenticity_does_not_authorize_current_release, test_release_pin_binding_and_inventory_parity |
| H-04 [5075546815](https://github.com/mikeholownych/homelab-ai/pull/68#discussion_r5075546815) | Galaxy and gateway tooling assumed a fixed environment. Use the selected interpreter and configured VENV_DIR. | test_virtual_environment_galaxy |
| H-05 [5075546846](https://github.com/mikeholownych/homelab-ai/pull/68#discussion_r5075546846) | The helper replaced the supplied evidence path. Preserve the disposable stale file, check its bytes and inventory, and assert no qualification. | TestControllerOrchestrationGating::test_check_mode_boundary, CTL-check_mode-orchestration |
| H-06 [5075546788](https://github.com/mikeholownych/homelab-ai/pull/68#discussion_r5075546788) | Schema validation alone did not test outcomes. Execute synthetic durable state transitions and compare responses. | test_fixture_outcome_invariant, CLOSURE-behavioral-outcome, CLOSURE-provider-signature and CLOSURE-provider-identity |
| H-07 [5075546797](https://github.com/mikeholownych/homelab-ai/pull/68#discussion_r5075546797), [5075546803](https://github.com/mikeholownych/homelab-ai/pull/68#discussion_r5075546803), [5075546807](https://github.com/mikeholownych/homelab-ai/pull/68#discussion_r5075546807) | Artifact response and identity bounds were incomplete, and unknown-token rejection did not establish isolation. Issue and fetch an existing artifact in session A before attempting access from B. | test_provider_session_invariant, test_provider_artifact_integrity_invariant, CLOSURE-provider-session and CLOSURE-provider-artifact |
| Controller dependency isolation | Controller validation inherited Python import paths. Use the controller interpreter in isolated mode. | test_controller_interpreter_isolation, CTL-controller-interpreter-isolation |

The historical register retains outdated locations for traceability. Each
critical mutation must pass its baseline, produce the exact designated
behavioural failure and pass after restoration. Independent exact-head review
and hosted qualification remain separate gates.
