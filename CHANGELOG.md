# Changelog

All notable changes to this project are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Security

- **The approval trust boundary is now a real trust root** (ADR-024,
  AUD-002-001). The approver's identity used to be a caller-supplied
  string compared against a static set of trusted names, so any caller
  could declare itself the administrator. The approver is now a
  verified `PrincipalIdentity` carrying its verification mechanism, its
  trust level and a digest of the authentication context; `approve()`
  no longer accepts an `approved_by` parameter at all.

- **Credential protection is no longer a redaction level** (ADR-026,
  AUD-002-004). `OFF` used to keep a DSN password, and the DSN rule
  itself was a regular expression that broke on a password containing
  `@` -- `postgresql://admin:S3cr3tP@ss@db/d` was redacted to
  `postgresql://admin:***@ss@db/d`, leaving `ss` in the clear. The
  credential layer is now unconditional and the DSN is parsed, not
  pattern-matched. `OFF` only switches off the incidental scrubbing.

- **Every entry point shares one redaction boundary.**
  `UseCaseResult.to_dict()` is the single serialization the CLI, the
  SDK, the MCP server and a Plugin use, so it is where the redaction
  happens. The evidence store redacts again at the point of writing,
  because a caller can construct a record directly.

- **The grant is claimed atomically before the side effect** (ADR-025,
  AUD-002-002). The previous implementation validated the grant and
  consumed it *after* the side effect, which is a validate-then-act
  race: two processes could both validate a single-use grant and both
  act on it. The claim now happens under a cross-process file lock, so
  exactly one of them wins.

- **The grant states are a real state machine.** Only `ISSUED` may be
  claimed. `REQUESTED`, `APPROVED`, `REJECTED`, `CONSUMED`, `REVOKED`,
  `EXPIRED` and `FAILED` are all refused.

- **The operation binding is strict by default.** A grant binds to one
  operation id; a reusable plan is an explicit mode.

- **Crashes are recoverable, and auditable.** A claim carries a lease;
  a claim left behind by a crash is visible in the audit trail and must
  be released explicitly. It is never silently reused.

- **Repeated work is recognised.** A claim carries an idempotency key
  derived from the operation, type, target and plan digest, so a
  repeated apply is refused instead of producing a second side effect.

- **Requester, approver and executor are separated by identity.** The
  client side (CLI, SDK, MCP) is an *identified* principal that can
  never approve; only the verified local operating-system identity can.
  A non-interactive session cannot approve at all.

### Added

- **Architecture.** The codebase is rebuilt on the LIMU design
  baseline (PRD-001, SAD-001, ADR-001..023): a modular monolith with
  ports and adapters. The layers are `domain`, `contracts`,
  `application`, `execution`, `authorization`, `policy` and `evidence`,
  and the dependency rules are enforced by
  `tests/architecture/test_layer_dependencies.py` rather than by
  convention.
- **Operation model.** Every operation carries an `operation_id`, an
  execution mode (`read_only`, `plan`, `apply`, `isolated_test`) and a
  status. The status, the check result and the process exit code are
  three separate models that are never merged.
- **Check results.** A closed four-value vocabulary: `PASS`, `WARN`,
  `FAIL`, `NOT_CHECKED`. An unknown verdict is a schema error, never a
  silent pass, and a run that skipped a check can never aggregate into a
  pass.
- **Exit-code contract.** The exit code is derived from the result:
  `0` all pass, `1` failure, `2` warning or unchecked, `3` refused,
  `64` usage error.
- **Authorization lifecycle.** Requests, approvals, grants and execution
  are separated. A grant is bound to the operation, the target, the plan
  digest and the scope; it expires, it can be revoked, it is single-use
  by default, and an agent may not approve its own request.
- **Evidence store.** Every operation writes a structured evidence
  record with a content hash, into a `0700` directory with `0600` files,
  written atomically.
- **Graded redaction.** Strict by default. A credential is never emitted
  at any redaction level, and the key-prefix rules match at a token
  boundary so that ordinary words are not corrupted.
- **Entry points.** The CLI (`memassure`), the Python SDK (`memassure`)
  and the MCP server (`memassure-mcp`) all call the same application use
  cases, so no entry point can bypass the authorization gate.
- **Skills.** Eight task skills in the host-native `SKILL.md` format:
  environment audit, provider diagnostics, deployment, agent
  integration, E2E validation, backup and restore, reliability audit and
  acceptance report.
- **Packaging.** A uv workspace with five independently versioned
  distributions sharing a PEP 420 implicit namespace.
- **A machine-readable release gate manifest.** The CI gate scripts
  record the real exit code of every command a job runs; the manifest
  turns those records into the answer a release decision needs. It
  reports one state per gate group (G0 security, G1 architecture,
  G2 provider contract, G3 package matrix, G4 backup/restore,
  G5 release packaging) and keeps *did not run* apart from *passed*:
  a group with no recorded command is `NOT_CHECKED`, never `PASS`.
  A P0 security failure fails the whole release gate, and a failure
  in a group nobody classified fails it too. A group's state is
  monotone: a later passing command cannot clear an earlier failure,
  and a malformed record is a parse error that fails the manifest
  rather than a skipped line. With `--expect-complete` (which the
  full release gate passes) a command that never ran blocks the
  gate instead of being covered by the other commands of its group.
  The manifest is written by `ci/gate.sh` next to the job's evidence
  and published by `ci/release_gate.sh`.

- **An install, uninstall and rollback drill.** The release gate now
  installs the five distributions, removes them one at a time, checks
  that the survivors still work, and rolls the removals back. It also
  installs the SDK and the MCP server *without* the provider, which is
  the state a customer lands in: the server starts, and the missing
  provider is reported as a clear message instead of a traceback.
- **The architecture matrix sees the package boundaries.** Only
  absolute imports were resolved, so a relative import
  (`from ..providers.hindsight.adapter import X`) named a module the
  matrix could not see and a violation could hide behind one. The
  matrix now resolves the relative form with Python's own semantics.
  A computed dynamic import
  (`import_module(f"memassure.providers.{name}")`) names a module no
  static scan can know: it is not reported as a violation, because
  the checker must not invent a target, but it is listed, and the
  gate requires that list to be empty.
- **One client, two entry points.** The MCP server accepts an
  injected client, so the SDK and the MCP server can be given the
  same client and the same use case compared -- same operation, same
  status, same checks, same summary. The MCP server being an adapter
  over the SDK is now a fact the tests check rather than a
  convention.
- **A contract version, and a refusal when it does not match.**
  ADR-017 and ADR-022 keep the component version and the contract
  version separate, and require a major contract incompatibility not
  to be loaded silently. The core now publishes the contract version,
  every distribution declares the one it was built against, and the
  SDK, the MCP server, the CLI and the provider adapter refuse a core
  that speaks a different major version. The dependent distributions
  also declare a bounded dependency on the core, so a resolver
  refuses an incompatible core instead of installing it.
- **A declared compatibility matrix.** `compatibility.json` states
  the versions, the contract versions, the dependency ranges and the
  state of each combination of the five distributions, in ADR-022's
  four-value vocabulary. It is checked against the packaging metadata
  and the code, so a combination may only be marked `tested` when it
  pins the exact current version of every component: a declared range
  is not a tested one.

### Changed

- The `ci-release-check` Forgejo job is now a hard gate for its own
  scope instead of a subset check that could pass while one of its
  commands never ran. `ci/release_check.sh` holds the job's five
  commands and scopes manifest completeness to them, and the workflow
  calls that script rather than re-declaring the gates inline. The
  manifest gains a `scope` block (`required_groups` /
  `uncovered_groups`, schema 1.1) so a scoped PASS cannot be read as
  a full six-group release. Expected commands that match no gate group
  are still enforced, reported under `unclassified`; previously they
  were dropped from the completeness check. The full six-group gate
  remains `ci/release_gate.sh` and is unchanged.
- The repository root is `memassure/`. The `memops-foundry` name is
  retired; ADR-023 records why.
- The deployment assets, the backup and restore machinery, the provider
  error taxonomy and the host adapters are carried forward from
  HindsightDeploy.

### Fixed

- A check that reported `FAIL` could still yield a successful operation
  status.
- An unknown check verdict escaped the executor instead of being
  recorded as a failure.
- The plan digest of an authorization request changed when the request
  was reloaded from the store, so a re-approved grant did not match the
  plan it was approved for.
- The key-prefix redaction rule matched inside ordinary words, which
  corrupted authorization messages.
- A bearer token in free prose was not removed at the `off` redaction
  level.
- The Compose file path was resolved one directory too high.
- The base Compose file interpolated an empty credential-mount source
  (`${VAR:-}:/path`), which made `docker compose config` fail with
  "empty section between colons" on any host that did not set the
  variable. The optional mount moved to an override that requires
  the variable; `deploy.sh` and `systemd-install.sh` add it only
  when the path is known and refuse an empty one.
- The manifest root in the bank lifecycle module was resolved one
  directory too high, and the module could not be imported at all
  because `jsonschema` was not declared as a dependency.
- The provider adapter read `ok` from the restore drill report, which
  only carries `restore_verified`; a successful drill was reported as a
  failure.
- The provider adapter read `backup_id` and `path` from the backup
  artifact, which carries `directory` and `artifact`; every backup was
  reported with an empty identifier.
- The provider adapter read `valid` from the backup verification
  report, which carries `checksum_ok` and `manifest_ok`; a verified
  backup was reported as failed.
- The provider adapter read a `cleanup` mapping from the memory-loop
  result, which reports the cleanup as a stage plus a flag; a failed
  cleanup was reported as a clean pass.
- The provider adapter read the health report's `version`, which it does
  not carry; the version is now taken from the version check's evidence.
- The backup listing raised `NameError` because `Path` was not
  imported.
- **An atomic write could lose a concurrent write** (REV-011, REL-01).
  The temporary file was named `<name>.<pid>.tmp`, and the pid is
  unique across processes but *not* across threads of one process: two
  threads writing the same target shared one temporary file, and one
  thread's rename published the other's half-written content. The
  temporary file is now created with `tempfile.mkstemp` -- a unique
  name, claimed with `O_EXCL`, in the target's own directory -- so
  `os.replace` stays atomic and the writers stop truncating each
  other.
- **A directory fsync failure was swallowed** (REV-011, REL-02).
  `fsync_directory()` returned silently on *any* failure to open the
  directory, so a missing directory, a permission error and a real
  I/O error were all reported as "the write is durable". Only "this
  platform cannot fsync a directory" is ignorable now; every other
  failure raises `DurabilityError` and reaches the caller.
- **The proof replay cache's lock file was not a real exclusion**
  (REV-011, SEC-13). The lock's directory was created without
  tightening its mode, and the lock file was opened without
  `O_NOFOLLOW` and without any check of what it was: a symlink at
  the lock path was followed, and a lock file that belonged to another
  user or was writable by others was used as the mutual exclusion
  between processes. The directory is now tightened to `0700` before
  the lock is created, the lock is opened with `O_NOFOLLOW`, and a
  lock that is not a private, self-owned regular file is refused
  rather than used.
- **The MCP server let a missing provider escape as an unhandled
  exception.** A provider that is not installed raised a raw
  `ImportError` out of the tool call, so the MCP boundary could not
  report it as what it is: a usage error. The server now converts it
  into a tool error that names the distribution to install and
  carries no traceback.
- **The CI gate scripts wrote their evidence into the wrong
  directory.** Each script set its evidence directory *after*
  sourcing the gate helper, so the helper's default won and every
  job's records landed in one flat directory, overwriting each
  other's manifest. The evidence directory is now set first.
- **The packaging matrix could install a wheel from an earlier
  build.** The five wheels always carry the same file name, because
  the version does not move between builds of the same tree, and a
  cache keyed by that name cannot tell two builds apart. It did: the
  SDK install pulled a cached `memassure-core` from an earlier build,
  and the matrix would have reported the failure of an artifact that
  was never installed. Every install of the project's own artifacts
  now passes `--no-cache`.
- **The release gate manifest could report a pass it had not earned**
  (REV-012, #17/#23). Three ways a group could look better than it
  was: a later passing command in the same group overwrote the
  failure of an earlier one; a truncated or non-integer exit-code
  record was dropped silently, so evidence the reader could not
  interpret left the decision; and a required command that never
  ran was covered by the other commands of its group. The manifest
  now keeps each group's worst state, reports what it could not
  read in `parse_errors` instead of skipping it, and -- with
  `--expect-complete`, which the full release gate passes -- refuses
  to answer `PASS` when a command from `ci/release_gate.sh` is
  missing: the gate becomes `INCOMPLETE` and the job exits non-zero.
  A subset job that records only its own groups is still allowed to
  be `INCOMPLETE`; only the complete gate demands every command.

### Known limitations

- The design baseline is `Proposed`. The ADRs have not been marked
  Accepted.
- The Host Plugin adapters are not implemented; the host seam and its
  registry are, and the concrete adapters live in the provider
  distribution. The *interface* is now defined
  (`docs/adr/ADR-014-R1.2-host-plugin-interface-design.md`, Proposed);
  the implementation is not started and depends on a shared composition
  root in the core.
- The three `memassure workflow <name>` commands could not run: their
  operation types were not declared read-only in the trusted operation
  registry, so the mode contract refused them. This also broke the
  `memory-acceptance-report` and `memory-reliability-audit` skills,
  whose first step is one of those commands. **Fixed** — the operation
  types are now named constants in
  `memassure.core.contracts.operation_types`, shared by the call site
  and the registry. (M1-01)
- `MEMASSURE_DEPLOYMENT_CONFIG` could redirect the deployment trust
  root to another 0600 file, so a production deployment could be
  downgraded to `basic` by anything that could set that process
  environment variable. `basic` accepts unsigned isolation proofs and
  does not require an audit trail for writes. **Fixed** — the variable
  is now a fallback, consulted only when the default trust root does
  not exist; when it does, the variable is ignored and the attempt is
  recorded in the audit. (M1-08)
- The compatibility matrix reports `declared` and `not_checked`. It does
  not yet report `tested`, because there is no version-matrix test suite.
