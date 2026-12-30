# EC-1 provider acceptance

The proposed manifest is `tools/ec1/contract-manifest.json`. Its digest binds
the listed bytes and provider source revision. The Nexus agreement remains
unestablished until both owners record independently verified agreement.

| Boundary | Offline evidence | Remaining qualification |
|---|---|---|
| Canonical bytes and schema selection | `tools/ec1/qualify.py`, `canonical.ts`, vectors and strict schema tests | Independent Nexus comparison |
| Admission and reservation | `test_ec1_provider.py` atomic capacity and identity tests | Deployed resource enforcement |
| Idempotency and ownership | Provider duplicate, conflict and identity tests | Cross-process deployment qualification |
| Lease fencing | Provider renewal, expiry, consumed grant tests | Actual execution fencing |
| Cancellation and recovery | Provider cancel-by-attempt and restart tests | Real process effects and recovery |
| Receipts | Provider signed wrong-context, tamper and revocation tests | Operator-managed signing and revocation |
| Artifact isolation | Session A issuance and fetch followed by session B rejection | Deployed identity and transfer testing |
| HTTPS identity | `test_ec1_https.py` loopback mTLS, duplicate JSON and bounded body reads | Other operations, certificate lifecycle and live interoperability |
| Event retention | SQLite event sequence and expiry controls | Deployed retention and reconciliation |

The provider is an offline synthetic state machine. It does not launch jobs,
expose a production listener or authorize worker execution. The loopback
adapter implements synthetic submission only. Test PKI is generated solely
inside disposable fixtures. A passing state-machine scenario does not establish
transport recovery or live provider behaviour.
