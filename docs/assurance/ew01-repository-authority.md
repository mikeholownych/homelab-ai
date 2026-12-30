# EW-01 repository authority

The reported PR #68 snapshot was `150d6edf9ef8b81fd888d72cb10abecc4692ad8f`.
The reported `f0f0aa52` is now independently retrievable through the GitHub
commit API as `f0f0aa52893a483686b17c400158654750f442e6`. Git ancestry
shows it descends from the reported PR snapshot. It still used a synthetic
assertion test. The subsequent `7f47ce84` and `d8544b4e` commits introduce
and extend production-role controller execution tests. The final tested
source retains those commits and the intervening EC-1 and ADR changes.

The checkout initially contained `d598a73e0972ea9f571e0625f3220318f86648ef`.
Both `ew01-remediation-review` and the PR head
`feat/agent-execution-ew01-remediation` were advanced together with
`git push --atomic` to `git@github.com:mikeholownych/homelab-ai.git`.
The PR targets `main`. No force push or merge was used. The final evidence
commit may advance both refs further. Use `gh pr view 68` and
`git ls-remote origin` to verify the current head.
