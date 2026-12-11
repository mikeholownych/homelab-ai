# Reconciliation manager reloads

The controller user timer on mike-dev runs a pinned snapshot, not the source checkout at
`/home/mike/Projects/aihost`. Source changes require review and an explicit snapshot deployment
before they affect scheduled runs.

The retained run `2026-10-30T030426Z` used commit
`465e475d936b1d0593c1dbd560e9b4ee4ffa0e07`. Its recorded files passed SHA256SUMS verification.
It reported 141 ok, one changed (the completion stamp), and no failures, while the target journal
recorded nine manager reloads. Explicit unconditional daemon_reload options in the executed task
sequence account for these requests. This is historical run evidence, not validation of this fix.

Unit template and removal results now gate manager reloads. Worker templates and retired units
are loaded together before the existing drain/start sequence. Per-worker start/stop actions do
not repeat that reload. Policy, gateway and console handlers still restart their services when
notified, but only reload manager configuration when their unit template changed (or an obsolete gateway drop-in was removed). Monitoring
service/timer changes are loaded before managing the corresponding timer.

Acceptance after an authorized deployment:

1. Record the deployed snapshot SHA and the scheduled run evidence directory.
2. An unchanged configuration run must issue zero manager reloads attributable to the run.
   The timestamped completion stamp can still report changed; task recap alone is insufficient.
3. A controlled unit addition/change/removal must reload manager configuration before dependent
   service operations. Worker drain and health checks must remain effective.
4. Check service health, timer states, and rollback behavior. Do not treat source tests or syntax
   checks as live appliance acceptance.

Do not disable the reconciliation timer or XFS scrub to suppress warnings. The separate
October 31 03:22:43-44 UTC burst accompanied OpenIPMI disablement in session 864 and is not
part of the hourly nine-reload sequence.

## Code-only snapshot handoff without dependency changes

The controller snapshot is the authority for unattended host state. A host-local Ansible rollout is temporary unless the
snapshot commit contains the matching desired release IDs and configuration. Never update the snapshot while either
reconcile service or its snapshot lock is active.

For a reviewed, pushed commit that changes gateway code/inventory but does not change controller or tool dependencies:

1. Record the current snapshot SHA. Confirm both reconcile services are inactive, no
   `run-ansible-snapshot` process is running, and both host lock paths are idle.
2. Confirm the new commit exists in the configured source repository and that the desired artifact digest, manifest,
   and host release IDs match the reviewed values. Compare dependency inputs with the current snapshot:

   ```sh
   git diff --exit-code <old-snapshot-sha> <new-commit-sha> -- \
     requirements.txt requirements.yml vllm-top/Cargo.toml vllm-top/Cargo.lock
   ```

3. Confirm the snapshot virtualenv and built `vllm-top` binary already exist and are usable. The snapshot deployment
   normally bootstraps Python/Ansible collections and rebuilds `vllm-top` whenever the checkout moves. When the
   dependency comparison above is empty and both existing tools are verified, skip only those two tasks:

   ```sh
   .venv/bin/ansible-playbook playbooks/reconcile-controller.yml \
     -e reconcile_controller_snapshot_ref=<new-commit-sha> \
     --skip-tags controller_tools_bootstrap,controller_vllm_top_build
   ```

   Do not use these skip tags if any dependency input changed, either tool is missing, or its existing version cannot
   be verified. In those cases the no-dependency-change handoff is not applicable.

4. Verify the controller snapshot HEAD equals the new commit, its worktree is clean, and both systemd unit descriptions
   name that snapshot. Confirm both timers remain active.
5. Reconcile hosts one at a time in dependency order. Start with any host whose health or qualification is consumed
   by another host, and wait for its recorded completion and strict-health acceptance before reconciling its consumer.
   In the current Qwen4 peer topology, reconcile MS-S1 first: T5820 strict health validates the remote MS-S1 worker's
   current qualification, so deploying T5820 against an expired MS-S1 qualification makes readiness fail and
   activation recovery cannot restore strict readiness. Then reconcile T5820 and verify its peer capacity, release,
   configuration hashes and health. Do not run a separate rollout against a snapshot that still names older desired
   state.

The tag names deliberately scope the optional skips to the two tool-preparation tasks; the repository checkout,
systemd units, timers, watchdog, and gateway reconciliation remain managed by the role.
