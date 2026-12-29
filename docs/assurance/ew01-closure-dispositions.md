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

## Independent review of 6759301cf453f946e9d033807ae66fb88bc24619

The provider review identified consumed-grant replacement, cancellation by
attempt leaving an existing job running, and signed receipts lacking trusted
admission-context comparison. The provider now rejects consumed grant reuse,
resolves cancellation within its transaction, and validates receipt schema,
timestamp ordering and independently supplied context. The corresponding
EC_GRANT_REPLACEMENT, EC_CANCEL_ATTEMPT and EC_RECEIPT_CONTEXT mutations
exercise these behaviours.

The assurance review identified detached descendants escaping process-group
cleanup and missing hosted report retention. A dedicated Linux subreaper
supervises each command, and the critical job retains its report. Unsupported
containment fails closed. Independent-review labels in EPQ records remain
source-editable and require externally enforced approval and authenticated
attestation before they can establish independent authorization.

The Ansible review identified unconfined default cache and temporary paths.
The integration fixture now confines its Ansible and user directories to its
temporary tree. The production controller validates report contents, schema, freshness, invocation and identity binding;
it cannot independently attest a malicious root-controlled worker. This trust
assumption remains a limitation of offline qualification. No live worker was
qualified.

The loopback HTTPS adapter exercises synthetic submissions with disposable
mutual TLS and controller-owned certificate identity mapping. Its test is
separate from receipt signature verification. Other transport operations and
live interoperability remain unqualified.

## Additional independent CI and snapshot review

The CI review identified job-level skip conditions and filtered pull-request
triggers that could preserve the checked steps while skipping qualification.
The workflow guards now reject these conditions and failure masking, with
separate critical mutations. External required-check enforcement is still
necessary because workflow and test files can be edited together.

The 71e98a66 catalogue run found one surviving source-cleanliness mutation
and one detached-cleanup error. The source mutation had removed a redundant
check, leaving a second check active. The shared check now has a single
enforcement point. The detached-child test inherited output pipes and timed
out when subreaper protection was removed. The test now adopts and reaps an
escaped child and closes its output pipes. The intended behavioural assertion
then detects the mutation. A separate review found hidden Git index flags
could conceal changed tracked files. Qualification now rejects
assume-unchanged and skip-worktree entries, with a targeted regression and
mutation. The initial failed catalogue is retained in
`assurance/evidence/ew01-critical-71e9-incomplete.json`.

## Hosted restoration failure

The hosted run at adf96cc6 classified CLOSURE-pinned-revision as ERROR after
its restored baseline failed. A same-size, same-timestamp Python source change
can reuse stale bytecode, and a controlled reproduction demonstrated this.
The hosted artifact does not conclusively establish that cause. Supervised
commands now disable bytecode writes and clear Python cache and optimization
overrides. HARNESS-bytecode exercises restoration with an intentionally
controlled timestamp. Its targeted mutation and the full 75-mutation catalogue
passed at 2c0a7b60. Independent reviews found no new concrete defects.
