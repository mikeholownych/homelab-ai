# EPQ offline evidence investigation

Release `aihost-release-sha256-dfef999bfbcb6c58072cf887cd5a766936d120df259266193e7f7e91e8fca428`, signed source `2cfb9270bdffa8fe096142b9ba64316c0579b1c6`.

- Signed payload SHA-256 `3996c3209253d52a72a384411728cc0fce80331846fdbb2ed6e89fa6495cde98`.
- Normalized system specification SHA-256 `22b85af95f5359be3ab316aadebc99555b60c582973cdc9f7a212a1cca2a5dfd`.
- Configuration SHA-256 `fa2111a29d4d100f20886449fbcee6130d036f304077ccde5656e65d07644aa0`.
- Trusted public key SPKI DER SHA-256 `c4c01de9920b2a02870be93b8eab46f75d907d1190a605195531aa2018f9b003`. The PEM file SHA-256 is `0eb24a8bed9d710b1d52bbeaef6f0e483de36e749c166945c20a692349fab1e9`.

The existing signature and release pin verify. No signed bundle, system specification or trust anchor was changed. The previously documented key fingerprint was stale and was corrected to match the actual public key and signed manifest. No private key was accessed.

| Record | Changed evidence | Classification | Previous evidence digest | Current evidence digest | Previous verification digest | Current verification digest |
|---|---|---|---|---|---|---|
| EPQ-02 | `scripts/release-bundle.py`, `docs/release-integrity.md`, `tests/test_release_manifest.py` | Changed assurance implementation and source evidence | bad0fbd687f08f7975c66bc70fc25202c69698357279ac4660237ae87793ebfe | 84ccfb34aab09323756a3574bc1bf2ed53a69b8e22d57a4108cad93b89295995 | afb94ae6902afa302c3b3cea5d50698cff18dd2579d207c7087ef448c3bc1494 | 2204c2b755d6db142d2e5a40c299302b4eb1cb4f78cef2b6a1c6707ff1c91484 |
| EPQ-05 | `docs/security/key-custody-and-rotation.md` | Changed source evidence | 00b356e5f347c6e16acb129601d25e9fb21f892ecbc13dfbcd910139a04d0860 | 3e80b36d11ef3ddb74ae1ef83e34e36ff052c3b753c68ff0d4114d9eb1f02a28 | ded4c45f6eb7e921049c82b970a98039e3899f3b17a3a457fd8566a27112e506 | 73cfe2dd6ae67810f47e40d7b33916be7727818b173de96f6dcca24828bae2ca |
| EPQ-07 | `tests/test_release_manifest.py` | Changed source evidence | 9ac3493c75b19a92b3bdd11516831651fc8687ad56f64b95c8acee264966ef97 | 25112ec1e4ff0c71aa79af5fbde021d83ee9cf947de8d1f3c76fc9d0df5c4729 | 78429e93f2079d36f7439b1957c73fb23d8eda4787330fe9047d6c1e0d192cc9 | 9c3a4ac18ce56d1f98317e75604b6dfa8e0ed4d4290b46891739a4aada3e21e9 |
| EPQ-10 | `.github/workflows/fast-gate.yml` | Changed source evidence | 2facd15b0448cf51237948358853eed722ca6486baaf0c867890ff203d55cd86 | c0a0dc5ddc041abef925e0da1a0e25d4c1162571e4a2e3a17d0bf45cb923f0ce | 43f60453eb557412ab0f6a6b136a2ddc306b29acaa8cff194c7889b31fe0ed27 | ed344e806e5be890cfe07467ee9223beed7dca9c5dc6f2eed0b0de9dccac87df |
| EPQ-13 | `.github/workflows/fast-gate.yml`, `.github/workflows/quality.yml`, `Makefile` | Changed source evidence | 6780022a7419c7a32739be876e752e2424e0b60445c9d80906f18f72183ea5c0 | 64694a95c2da230e141a312f11c26649e0486ae2cb0e756341aff917e23adfc7 | eae19ee48538163f5a0d6274c53d39737a86dc05fbb99d7b4bdebf9a01618b38 | 5e1eee600c0446e14dc19d051ba0df0f0caa0212b915e7ec6bdca92f826c6138 |
| EPQ-16 | `assurance/EPQ-1.0-tracker.json`, `docs/assurance/EPQ-1.0-tracker.md` | Changed source evidence | ba97faa666546f307b2795bcc2d529af4f487be0ff1d4ceda31bbc8ccce54766 | cd686ab99db27bf4df467e84345ae69f95adc45ffd2c68bbc069f3abbfd846ff | 41070925104b04c0c95bf96471ffa6b48c24b432cb0c5aaedbbb3a8533af5a31 | f19adeca67b3f18beb5cfde3d232ab29f282964d38e6b48fd9987546f284ea15 |

EPQ-10 and EPQ-13 include a changed fast-gate workflow. EPQ-13 also includes the changed quality workflow and Makefile. The regenerated tracker changes EPQ-16 evidence. These are source-evidence changes, with no changed signed subject or system specification.

The offline source commands and their results are in `assurance/evidence/epq-20261228-offline-source-checks.json`. Its initial release-manifest check failed on stale evidence. After regeneration, `assurance_case.py verify` passes digest consistency at 10/16 and `gate` and `verify-release-manifest.py` correctly reject the incomplete assurance case. Historical live and installed evidence was retained as historical. Independent review and hosted acceptance remain outstanding. Original records are preserved in `assurance/history/20261228-before-requalification`.

Additional offline checks on the remediation source and subsequent assurance
record updates passed `timeout 900 .venv/bin/ansible-lint .`,
`timeout 300 .venv/bin/yamllint .`, the Makefile playbook list with
`ansible-playbook --syntax-check`, and
`promtool check rules observability/prometheus/rules/aihost.rules.yml` and
`promtool test rules observability/prometheus/tests/aihost.rules.test.yml`.
The syntax check covered all 21 Makefile playbooks and the rule check found 82
rules. `pytest tests/test_assurance_case.py -q --tb=short` passed eight tests
after the tracker and evidence records were updated.
