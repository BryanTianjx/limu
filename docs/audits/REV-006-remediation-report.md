# MEMASSURE-REV-006 Remediation Report

Status: remediated 2026-12-17 (the three P0 findings of the REV-006
incremental review of `5d61c5e`, plus the two CI/packaging items).

Scope: the findings of the REV-006 incremental review of
`33b8fcc..5d61c5e`. The P1 items that the review did not re-verify
(P1-004 .. P1-009) are not re-audited here; this report covers only
what was changed and what was verified.

Method: every fix is verified by a test that was **reverse-verified** —
the fix was reverted, the test was observed to fail, and the fix was
restored. A test that has not been shown to fail without the fix is
not evidence that the fix works.

## Summary

| Finding | Verdict before | Verdict after | Evidence |
|---|---|---|---|
| P0-001 Grant lease recovery → duplicate side effect | Not fixed (enum only) | **Fixed** | `test_grant_indeterminate.py` (9) |
| P0-002 Approval identity trust root | Not fixed | **Fixed** | `test_approval_trust_root.py` (13) |
| P0-003 Isolation guard trusts a caller boolean | Not fixed | **Fixed** | `test_isolation_guard_forgery.py` (13) |
| Bandit full-report step could fail the job | New risk | **Fixed** | `test_ci_gate.py` (14) |
| P1-010 Per-distribution independent install | Partial | **Fixed** | `test_package_matrix.py` (6), local run of the CI steps |

Full suite: **302 passed** (was 259; +43 new tests).
`ruff check .` clean. `mypy core apps providers interfaces
--ignore-missing-imports` clean.

## P0-001 — Grant lease recovery

**The problem.** `recover_expired_lease()` restored the grant to
`ISSUED` and popped the claim binding. A process that died after the
provider write but before `complete_claim()` therefore left a grant
that the next worker could claim, and the same business operation ran
a second time — a duplicate side effect. The previous commit added the
`INDETERMINATE` enum but did not change the recovery path, so the
finding stood.

**The fix** (ADR-030 §1).

* `AuthorizationStore.recover_expired_lease()` moves the grant to
  `GrantState.INDETERMINATE`. The claim id and the idempotency key are
  **kept** — they identify the work in doubt.
* `GrantState.EXPIRED` (the *grant's* own validity window) is terminal
  again. The previous commit had made it transitionable, which
  conflated two different things.
* `INDETERMINATE` has exactly two exits, both explicit:
  `CONSUMED` (the side effect happened — the grant is spent and its use
  count is incremented) and `ISSUED` (it did not happen — the work is
  legitimately retryable, and the use count stays at zero).
* `AuthorizationService.resolve_indeterminate()` is the only way out.
  It requires a **named verifier**; an unattributed resolution is
  refused, because it would be a second silent path to the same
  duplicate side effect. The resolution is recorded as an audit event.
* A latent defect was found and fixed along the way:
  `_grant_from_dict()` silently dropped `claim_id`, `idempotency_key`
  and `bind_operation_id` on reload, so a reloaded grant looked
  unclaimed. The round-trip now restores them.

**Reverse verification.** With the old recovery restored, the retry
becomes `allowed=True` and the provider's write counter reaches two:
the duplicate write is real, and the new test catches it.

**Fault injection.** `test_the_provider_write_is_not_duplicated_after_a_crash`
simulates the exact scenario: claim → provider write → crash before
`complete_claim()` → lease expires → retry. The provider's write
count stays at 1.

## P0-002 — Approval identity trust root

**The problem.** The operator's approval right came from a
*session-level environment marker* (`MEMASSURE_HUMAN_PRESENT`). Any
process in the session could export it, so the marker proved only that
somebody set a variable — not that the operator approving had seen the
request being approved. The approval was *ambient*.

**The fix** (ADR-030 §2).

* A new module, `core/.../authorization/approval.py`, defines the trust
  root: an `ApprovalProvider` protocol and a `FileApprovalProvider`.
* The confirmation is a keyed MAC (HMAC-SHA-256) over the request's
  **challenge** — a digest of the request's own content (operation,
  target, scope, plan). It is valid for that request and no other.
* The key lives in a **0600 file** (`~/.memassure/approval.key`), not
  in the environment. A provider refuses to use a secret that others
  can read.
* The approver resolver may now be **request-aware**: it receives the
  request, so it checks the confirmation against *this* request's
  challenge and decides the trust level itself. Without a matching
  confirmation the operator comes back `TRUSTED_LOCAL`, which cannot
  approve.
* The CLI prints the challenge with `memassure auth request` and takes
  `--confirmation` on `memassure auth approve`. The SDK takes the same
  parameter.
* `AuthorizationService.confirmation_for(request)` is public: the
  operator has to be able to obtain the confirmation, and the way to
  obtain it is to ask the service that holds the trust root.

**Reverse verification.** With the confirmation check removed, an
approval without a confirmation succeeds — the new tests catch it.

**Residual, stated plainly.** Same-process code running *as the
operator* can read the operator's files, so it can produce a
confirmation. ADR-028 already holds that Python immutability is not a
security boundary against same-process code. This fix removes the
*ambient* authority (an unrelated process that merely inherited the
environment), not *same-account* authority. The latter needs process
isolation, which is out of scope.

## P0-003 — Isolation guard

**The problem.** The guard read a caller-supplied
`{"isolation": {"allowed": true}}` mapping and believed it. The caller,
not the provider, decided whether the target was disposable. The
review was right that adjusting the positive test changed no production
code.

**The fix** (ADR-030 §3).

* The guard now verifies the `IsolationProof` itself: it must be
  present, about the provider that will be written to, about the
  resource that will be written to, unexpired, and actually say the
  resource is isolated. A production resource needs a
  `ProductionApproval` that references a grant and matches the
  resource id.
* The caller may supply the **proof** — the provider is the only thing
  that knows whether a resource is disposable. The caller may not
  supply the **verdict**: the guard computes it and overwrites any
  caller-supplied value under `ISOLATION_DECISION_KEY`.
* `require_isolated=False` relaxes only the *presence* requirement; a
  proof that is present is always verified.
* The refusal now carries a **reason**, through a per-guard reason
  channel on the guard context, so the refusal can be audited.
* The application layer passes `ISOLATION_PROOF_KEY` instead of the
  old boolean mapping.

**Reverse verification.** With the old boolean check restored, the
forged-permit tests fail — the caller's `{"isolation": {"allowed":
true}}` is believed again.

**Stronger than before.** The production-bank test now observes the
refusal at the *guard*: the body is never entered and the provider's
write path is never reached. The previous behaviour relied on the
check *inside* the body noticing.

## CI — the Bandit report step

The previous commit removed the `|| true` from the full-report bandit
run while keeping it severity-unfiltered. That step would have failed
the job on the existing MEDIUM/LOW findings.

Verified on the current tree: **12 MEDIUM + 47 LOW, 0 HIGH**.

* Gating run (`--severity-level high`): exit 0 — passes.
* Full-report run *without* `--exit-zero`: **exit 1** — would have
  failed the job.
* Full-report run *with* `--exit-zero`: exit 0 — the artifact is
  produced and the job is not blocked.

The two responsibilities are now separate, and the gate precedes the
report.

## P1-010 — Per-distribution independent installation

The workflow now builds the five wheels and installs **each into its own
virtual environment**, with real dependency resolution (`--no-deps` is
not used) and a distribution-specific smoke check:

| Distribution | Smoke check |
|---|---|
| `memassure-core` | `CheckResult` imports and coerces |
| `memassure-cli` | `memassure.apps.cli.main` imports; `memassure --help` runs |
| `memassure-provider-hindsight` | `HindsightProvider` imports |
| `memassure` (SDK) | `MemAssure` constructs; the public API is present |
| `memassure-mcp` | `MemAssureMCPServer` registers tools; a `tools/list` round trip answers |

The namespace-sharing check keeps both install orders, and each order
now gets **its own** target directory — previously both matrix legs
shared one directory, so the first leg's state could satisfy the
second's assertions.

**Verified locally, not just asserted.** The workflow's own commands
were run on this machine: all five wheels built; all five installed
into their own venvs and passed their smoke checks; both install orders
reported `PEP 420 namespace sharing OK` from their own directories.
`tests/negative/test_package_matrix.py` was upgraded to the same
per-distribution venv model.

## What was not done

* **P1-004 .. P1-009** were not re-audited in this round. The REV-006
  review did not re-verify them either, because the reviewed commit did
  not touch those files. They remain open until a review says
  otherwise.
* **GitHub Actions Run #22** is an account-level runner failure
  (`runner_id=0`, zero steps, no job logs). It is not a code defect and
  it was not reproduced here: no CI run was executed in this round. The
  local gates that *can* run were run — pytest, ruff, mypy, bandit
  (both severities), the wheel builds, the per-distribution installs and
  both namespace orders.
* **No commit was made.** The changes are in the working tree for
  review.

## Files changed

Production code:
`core/.../authorization/approval.py` (new),
`core/.../authorization/__init__.py`,
`core/.../authorization/claims.py`,
`core/.../authorization/identity.py`,
`core/.../authorization/store.py`,
`core/.../contracts/isolation.py`,
`core/.../execution/guards.py`,
`core/.../execution/__init__.py`,
`core/.../application/integration.py`,
`apps/cli/.../cli/composition.py`,
`apps/cli/.../cli/__init__.py`,
`interfaces/sdk-python/.../sdk/__init__.py`.

Tests: `tests/conftest.py` (new),
`tests/negative/test_grant_indeterminate.py` (new),
`tests/negative/test_isolation_guard_forgery.py` (new),
`tests/negative/test_approval_trust_root.py` (new), plus the ten
existing test files updated for the new approval confirmation and the
new isolation contract.

CI: `.github/workflows/ci.yml`,
`tests/negative/test_ci_gate.py`,
`tests/negative/test_package_matrix.py`.

Docs: `docs/adr/ADR-030-rev006-trust-boundaries.md` (new), this
report.
