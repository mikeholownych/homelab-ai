# ADA-1 dependency assurance

## Decision and scope

Use a reviewed, digest-addressed filesystem store and an independently pinned
policy with detached Ed25519 approval. Keep acquisition, assessment, approval,
installation and release authorization separate. The existing EPQ key remains
solely a release-signing authority. No production dependency authority has been
initialized by this work. The verifier accepts a policy pin supplied through an
independent trusted channel. An owner must provision and protect that channel,
its current epoch and the approval authority before production use.

The filesystem store is appropriate for small collection and wheel sets on
controller-owned storage. Repository-managed metadata is reviewable while
third-party bytes remain outside Git. A content-addressed remote store can
replace the filesystem transport later. Automation Hub provides managed
collection distribution and signing but adds service, credential, backup and
availability obligations. A general artifact server has similar operational
cost and still needs independent promotion policy. A mutable cache or Galaxy
alone cannot establish authorization. Existing pip hash locks remain useful
for Python but do not cover collection provenance or revocation. No service is
provisioned by this change.

## Inventory and boundaries

* `requirements.yml` declares direct collections; collection archive
  `MANIFEST.json` supplies dependency constraints and `FILES.json` binds file
  hashes. Inventory closure must be checked against the actual archives.
* `requirements.in` and `requirements.txt` cover the controller Python
  environment. `requirements-quality.lock` covers lint/test tooling and
  `requirements-gateway-test.lock` covers gateway tests. Their hashes require
  platform-specific compatible wheels. Python bootstrap and bundled pip are
  part of the qualified controller image.
* Role-local locks under `roles/hrx_loom/files`, `roles/pytorch_xpu/files`,
  and `roles/orchestrator_gateway/files` govern separate managed runtime
  environments. They are inventoried here and remain governed by their role
  installation and release policies. They are not included in a controller
  bundle. `vllm-top/Cargo.lock` is a separate Rust build dependency lock.
* The Makefile, quality and fast-gate workflows, baseline Dockerfiles and
  role tasks are acquisition boundaries. CI also obtains Actions, runner
  images, Ubuntu packages and Prometheus. Container base images, OS packages,
  system libraries, kernel namespaces, libseccomp, OpenSSL, Git, Python/ensurepip and
  Bubblewrap require independently qualified images. ADA does not establish
  their provenance or promise air-gapped checkout or runner provisioning.
* The production lock, approved inventory and trusted artifact bytes are
  not yet supplied. Synthetic fixtures establish mechanisms only. Inventory
  completeness for the actual controller and target platform remains blocked
  until the owner selects and approves a complete closure.

## Normative format

Schemas in `schemas/ada/` use Draft 2020-12 and prohibit unexpected fields.
Documents reject duplicate keys and use deterministic UTF-8 JSON with ASCII
object keys, sorted keys, compact separators, and bounded integers. Floats are
unsupported. This is ADA canonical encoding and is not advertised as general
RFC 8785. The lock contains exact identities, versions, direct flags,
dependency IDs, filenames, sizes, hashes, source, license, platform and
authenticity disposition. The manifest binds the lock digest. Policy pins
bind the allowed sources, reviewed unsigned hashes, publisher keys, revocations
and epoch. A detached Ed25519 signature covers the canonical approval document,
which binds the manifest, policy, epoch and expiry. The policy pin must be
obtained independently of the bundle. A digest proves byte equality only.
Publisher verification is meaningful only with independently trusted keys.
Reviewed unsigned artifacts are installable only when explicitly enumerated in
the independently authorized policy; no default unsigned exception exists.

The verifier checks schema and graph semantics, source authorization,
revocation, expiry, file sizes and hashes, collection identity and metadata,
wheel tags and dependencies, publisher signatures when claimed, and complete
artifact inventory. Unsupported dependency forms fail closed. The manifest
never grants its own authority. The policy channel must enforce monotonic
current epochs and revocation distribution; a caller supplying an old
trusted pin can replay an old policy until expiry. Production deployment
requires an independently controlled current-pin distribution mechanism.

## Lifecycle and threats

Acquisition enters isolated quarantine. Capture upstream identity, source,
timestamp, tool versions, exact bytes, license, signature status and advisory
snapshot. Review dependency closure, integrity, publisher evidence and risk
before an independent authority signs approval. Only then publish verified
bytes. Record revocation by exact digest or signer and issue a new policy pin;
re-evaluate every dependent bundle. Retire or quarantine affected installations
and preserve forensic records. Backup artifact bytes, policy history and
approval evidence separately. Restore into quarantine and verify against the
current independently supplied policy. Never restore authority from an old
backup alone.

| Threat | Control and limit |
| --- | --- |
| Compromised Galaxy, publisher or mirror | Quarantine and independent approval; verified publisher signatures where available. A compromised trusted publisher can still publish malicious content. |
| Namespace confusion, mutable references, downgrade | Exact identity, version, source, dependency graph and policy pin. Updates require review. |
| Replacement, poisoned cache, replay | Byte lengths and SHA-256, immutable content-addressed publication, current policy and revocation. External pin freshness is essential. |
| Malicious manifest or signer | Independent policy pin and Ed25519 approval; untrusted embedded keys cannot authorize. Compromised approval authority requires revocation and independent recovery. |
| Traversal, links, special files, bombs | Bounded archive inspection, safe paths, type and member limits, metadata checks before installation. Wheels and collections still contain executable code requiring review. |
| Shadowing, hidden network acquisition | Isolated staging, explicit collection path, system path scanning disabled, hash-locked local pip and Bubblewrap sandbox and kernel seccomp socket denial. |
| TOCTOU, concurrent promotion, interruption | Verify bytes before atomic publication, no replacement of existing identities, new generation published only after verification. Controller-owned directories and OS integrity remain prerequisites. |
| Evidence fabrication, compromised CI | Revision-bound evidence and independently pinned policy; evidence is not release authorization. Protect workflows, tooling, authority pins and approvals with externally enforced review. |
| Backup of revoked bytes | Historical retention is separate from eligibility; restoration rechecks current policy. |

## Installation and recovery

Use `python -m tools.ada verify`, `install`, `publish`, `restore` or
`sbom` with explicit paths and the independently obtained `--policy-pin`.
See `python -m tools.ada --help`. Supply a new destination on the same
filesystem for atomic installation. Installation requires Linux Bubblewrap, libseccomp
and user namespaces, a qualified Python interpreter with jsonschema and
packaging, OpenSSL and Git. Run from a clean committed tree. The installer
never selects an existing environment as active. Operators select a verified
generation through a separately authorized controller change. On failure retain
the old generation, inspect the error and remove only abandoned staging after
checking ownership. Never substitute system or home collections.

During a seven-day Galaxy outage, verified, unrevoked locally available
bundles can be verified and installed without Galaxy. Existing tests and
syntax checks can run using the resulting environment if their other
prerequisites are present. Missing bundles, new dependency acquisition and
legacy bootstrap remain blocked except for the six-wheel quarantine exception below. After restoration, review upstream security
advisories and artifact guidance first. Acquire only with explicit authorization
into quarantine, compare same-version bytes against historical records, and
obtain independent approval before promotion. Availability alone grants no trust.
The legacy guard remains closed until a reviewed policy change.

## CI, assurance and operational limits

Existing EPQ release authorization remains unchanged. ADA evidence records
source revision, manifest, policy and inventory digests and invocation identity.
It does not requalify an existing signed release. Map ADA to existing dependency
and source-integrity claims only after actual evidence review. Preserve the
reported 10/16 historical state. Full platform qualification and trusted
production inventory are separate gates.

CI bootstrap is deliberately blocked during containment. The offline test
suite uses synthetic artifacts and ephemeral test keys only. The legacy
Galaxy failure records on PR #68 remain historical. The dependency installer
is not a fully air-gapped CI provisioner. Vulnerability intelligence is
unavailable unless an independently dated advisory snapshot is supplied;
SBOM output alone does not establish absence of vulnerabilities.

## Acquisition and approval procedure

1. Obtain owner authorization and confirm official restoration and advisory
   guidance. Keep acquisition credentials outside Git and installation jobs.
2. Resolve exact versions for the controller platform, download into quarantine,
   record provenance and verify publisher signatures using independently
   provisioned keys. Compare existing identity/version digests and escalate
   changes as integrity incidents.
3. Inspect archive contents, licenses and dependency constraints. Review
   vulnerability intelligence with its timestamp and explicitly disposition
   unavailable or stale intelligence.
4. Submit candidate lock, manifest and evidence for independent review.
   The separately authorized operator signs canonical approval bytes offline
   using a dedicated dependency approval key. Do not copy the private key
   into CI or reuse EPQ release authority. Publish the policy pin through an
   independently protected channel.
5. Verify and publish to the trusted content store. Record approval and
   revocation history. Install only from a verified bundle into a new generation.

Signing and production promotion remain blocked pending owner custody,
backup/recovery and approval-channel decisions. Store encrypted key backups
under operator control with tested recovery. On compromise revoke the signer,
replace the protected policy pin through an authorized ceremony, assess all
affected bundles, and retain historical evidence. No automatic rotation exists.

## Research

* [Ansible collection installation](https://docs.ansible.com/ansible/latest/collections_guide/collections_installing.html)
* [Ansible collection verification](https://docs.ansible.com/ansible/latest/collections_guide/collections_verifying.html)
* [pip secure installs](https://pip.pypa.io/en/stable/topics/secure-installs/)
* [Galaxy incident](https://forum.ansible.com/t/galaxy-ansible-com-currently-down/47041)

Ansible offline installation with dependency suppression is used only after
independent metadata closure validation. Collection publisher signatures and
Galaxy server signatures have distinct trust policies. Ansible verification
alone does not establish authorization of locally built artifacts or Python
wheel provenance.

## Work packages and migration

| Package | Boundary and acceptance |
| --- | --- |
| ADA-01/02 | Inventory, trust model and decision in this document |
| ADA-03/04 | Strict lock, manifest and policy schemas; semantic graph validation |
| ADA-05/06 | Atomic content store, bounded archive and signature inspection |
| ADA-07/08/09 | Verified bundle publication, network-denied staging and installed inventory |
| ADA-10/11 | Explicit operator acquisition, independent approval, revocation and restore |
| ADA-12/13 | CycloneDX inventory and revision-bound evidence; CI incident guard and EPQ mapping |
| ADA-14/15 | Behavioral mutations and independent review of exact revisions |
| ADA-16 | Operator procedures, rollback and recovery |

Migration starts with an independently qualified controller image and synthetic
qualification. Acquire a real candidate only after authorization and incident
resolution. Review and promote the first production bundle independently.
Keep the previous qualified generation for rollback subject to current
revocation policy. A failed install leaves it untouched. Repository protection
must require independent reviews of trust pins, scripts and workflows and
prevent self-approval; CODEOWNERS alone cannot enforce that. No protection
settings or live controller configuration are changed here.

## Candidate generation

Run `python -m tools.ada.candidate --help` for the offline candidate builder.
Provide an isolated directory containing exactly the explicitly selected local
artifacts, a JSON array of descriptors, a resolver identifier and a new output
path. Descriptors contain the identity, kind, version, filename, source,
direct flag, license, authenticity claim, platform and provenance, plus
publisher fields when applicable. The builder observes sizes, hashes and
metadata-derived relationships and checks version constraints. It never
contacts a resolver or signs or approves the result. Descriptor trust and
provenance claims require independent assessment. A locally generated digest
is not an authorization. The ordinary verifier additionally checks the
current independently pinned policy and the repository's declared controller
requirements before any installation or publication.

The builder requires an explicitly resolved exact selection. Resolving
previously unselected upstream versions is an operator-controlled acquisition
activity and remains suspended during the incident. It is not a network
resolver. Existing requirements for Python platforms and separate role
environments must be assessed before a production candidate can be approved.

### One-time owner exception for six PyPI wheels

On 2026-12-31 the owner authorized quarantine-only retrieval of the six
preselected binary wheels in `request.json` with SHA-256
`376198fb1b356cecc72e0c942618813f4dd73e94881d63bc77d75c85500dd69f`.
For audit, obtain the original request from the owner-held ADA-1 HOLD
evidence or read `review/request.json` in the frozen quarantine packet
(SHA-256 `94b5dbfb8c9c4a1a31c68a16d7dad4cbe9e5c05ec60ee47931e5d9156beb600b`).
Verify the request digest above. Neither evidence copy authorizes a retry.
All six downloads completed on 2026-12-31. The exception is exhausted.

The selection is black 26.10.1, bracex 3.2.3, certifi 2026.10.19, filelock
4.3.0, urllib3 2.8.0 and wcmatch 13.0. Use only each exact HTTPS URL on
`files.pythonhosted.org`, without redirects, credentials, indexes or resolution.
Check the request digest before retrieval. Record UTC acquisition times and
origin, and require the exact filename, length and SHA-256 before admitting
each file to offline review. Keep bytes in a separate untrusted quarantine.
The exception ends once these six files have been acquired.

This exception permits static inspection only. It does not authorize code
execution, installation, cache publication, signing, approval, Galaxy traffic,
or any change to the bootstrap guard. Production remains on HOLD.

### Managed acquisition boundary during the Galaxy incident

The managed bootstrap entry point is `python -m tools.ada.incident_guard`.
It fails closed before acquisition. Make and quality CI invoke it before
Galaxy, the container harness invokes it before contacting Docker, and both
container definitions invoke it with networking disabled before any collection
installation. Direct image builds therefore remain blocked as well. The
approved offline path uses the verified local bundle, offline/no-deps flags,
and the network-denied sandbox. Existing cached artifacts receive no approval
from their presence. The guard cannot prevent an operator from manually
running a global Galaxy executable outside these managed paths. Restoration
requires an authorized policy change after upstream security guidance.

### Offline CI controller on PRs

Fast repository checks and repository quality share the
`.github/actions/ada-controller` bootstrap. GitHub-hosted runners stage a
single repository release asset before installation. The asset must be
safe for all repository readers and PR code to read. It contains no secrets.
Ubuntu runner provisioning, transport, Prometheus and base-image builds
still need network access. The ADA installer denies network access and
uses only local inputs. No job contacts Galaxy for collections.

The repository administrator supplies three variables independent of
the checkout. `ADA_CONTROLLER_ASSET_ID` identifies the numeric release
asset. `ADA_CONTROLLER_ZIP_SHA256` pins the raw ZIP bytes.
`ADA_CONTROLLER_POLICY_SHA256` pins canonical ADA policy JSON and must
track the authorized epoch and revocations. Withhold these variables until
independent approval. Missing inputs block both jobs before bundle retrieval.
Never use a PR artifact, PR-supplied policy pin or repository signing key
as the approval authority.

Use a ZIP of regular files without directory entries. Place `manifest.json`,
`policy.json`, `approval.json` and the base64 detached `approval.sig` at the
root and each locked archive at `artifacts/<filename>`. Limit both ZIP and
expanded payload to 512 MiB and the total count to 4096. The independently
signed manifest must bind the resolver string `ada-ci-only-v1` through its
lock digest. Production verification rejects that profile. Normal schema,
expiry, publisher, revocation, dependency and inventory checks still apply.

The CPython 3.12 Linux x86-64 CI selection in `tools/ada/controller-ci.lock`
is pending. It combines the frozen controller candidate selection with
the exact gateway-test versions for shared distributions, matching
`requirements-quality.lock` and `requirements-gateway-test.lock`. It grants
no approval. Production still requires the controller locks described above.
The CI bundle must additionally include all collections in `requirements.yml`
and their validated dependencies. No unsigned or pending manifest suffices.

The installer creates a new runner-local generation. Subsequent checks
revalidate approval, source revision, installation evidence, tree digest,
interpreter and collection search path. The digest passed between steps
detects drift within the same job. It cannot authenticate a compromised
runner. Container builds check the signed envelope with networking disabled.
CI checks declared collection runtime constraints against the sealed
controller and Resolute's pinned Core 2.20.1. Noble runs the controller
Core 2.21.3 from the verified generation mounted read-only at
`/ada-controller`. Its Python 3.12 interpreter runs the mounted playbook
launcher in isolated mode. The inventory keeps managed modules on
`/usr/bin/python3`. Never fall back to Noble's distro Core 2.16.3.
Requalify this mount on changes to the Python ABI, image or controller lock. Only the host harness supplies
collections via a read-only mount after
revalidation. The harness keeps its network disabled. Discard the generation
at job end. To withdraw a bundle, remove the asset variables and revoke the
approval through the independent policy channel. Do not reuse old runner state.
