# ADR-030: The three REV-006 trust boundaries — indeterminate grants, verified isolation, bound approvals

- **状态**: Accepted
- **日期**: 2026-12-17
- **关联审计**: MEMASSURE-REV-006 (P0-001, P0-002, P0-003)
- **修订**: ADR-025 (grant claim), ADR-028 / ADR-029 (principal trust), ADR-020 (isolation)

## Context

The REV-006 review of commit `5d61c5e` found three P0 findings that a
state-enum addition did not close:

* **P0-001** — an expired claim lease restored the grant to `ISSUED`
  and dropped the claim binding, so a process that died *after* the
  provider write but *before* `complete_claim()` would let the same
  work run again. The duplicate side effect was real.
* **P0-002** — the operator's approval right came from a *session-level
  environment marker* (`MEMASSURE_HUMAN_PRESENT`). Any process in the
  session could export it, so the marker proved only that somebody set
  a variable — not that the operator approving had seen the request.
* **P0-003** — the isolation guard read a caller-supplied
  `{"isolation": {"allowed": true}}` mapping and believed it. The
  caller, not the provider, decided whether the target was disposable.

All three share a shape: **the decision was taken by the wrong party**.
The executor took the decision about the grant; the environment took
the decision about the approval; the caller took the decision about
isolation. This ADR records the three corrections.

## Decision

### 1. An expired claim lease makes the grant *indeterminate*, not issued

`AuthorizationStore.recover_expired_lease()` moves the grant to
`GrantState.INDETERMINATE` instead of `ISSUED`. The claim binding and
the idempotency key are **kept** — they are what the operator verifies
against, and what proves which work is in doubt.

`INDETERMINATE` leaves the state only through an explicit resolution:

* `side_effect_happened=True` → the grant becomes `CONSUMED` and its
  use count is incremented. The work is spent.
* `side_effect_happened=False` → the grant returns to `ISSUED` and the
  work is legitimately retryable. The use count stays at zero.

The resolution requires a trusted resolver principal (a
``PrincipalIdentity`` with ``TRUSTED_SESSION`` trust and the
resolver role, not the requester or approver); a free-text
label is not accepted. An unattributed resolution is refused,
because it would be a second silent path to the same duplicate
side effect. The resolution is recorded as an audit event.

An expired *grant* (its own validity window) stays terminal. The two
are different things, and the previous commit conflated them.

**Consequence:** a crashed holder strands its grant until somebody
verifies. That is the intended trade: a stranded grant costs an
operator one decision, a duplicate side effect costs the customer the
integrity of their memory.

### 2. An approval is bound to the request it approves

The approval now has two independent halves:

1. **Who** is approving — the verified local identity (ADR-024,
   ADR-028). Unchanged.
2. **That they saw this request** — a confirmation of the request's
   *challenge*, a digest of the request's own content (operation,
   target, scope, plan).

The confirmation is a keyed MAC (HMAC-SHA-256) produced by an
`ApprovalProvider`. The default provider, `FileApprovalProvider`, keys
on a 32-byte secret in a **0600 file** (`~/.memassure/approval.key`),
not in the environment. A provider refuses to use a secret that is
readable by others.

Why a file and not an environment variable: an environment variable is
inherited by every descendant process, is routinely captured in logs
and in agent context, and is exactly how the ambient authority arose.
The file is not inherited. Within a single OS account there is no
in-process boundary (ADR-028's threat model) — what this removes is
the *ambient* authority: the ability of an unrelated process to approve
by setting a variable.

The approver resolver may now be **request-aware**: it receives the
request, so it can check the confirmation against *this* request's
challenge and decide the trust level itself. A resolver that takes no
positional argument keeps the older, identity-only behaviour.

The CLI prints the challenge with `memassure auth request` and accepts
`--confirmation` on `memassure auth approve`.

### 3. The isolation guard verifies the proof; the caller supplies it, not the verdict

The guard now reads the provider's `IsolationProof` and verifies it
itself:

* the proof must be present;
* it must be about the provider that will be written to;
* it must be about the resource that will be written to;
* it must not have expired;
* it must actually say the resource is isolated;
* a production resource needs a `ProductionApproval` that references a
  grant, and the approval's resource id must match.

The caller may still supply the proof — the provider is the only thing
that knows whether a resource is disposable. The caller may **not**
supply the verdict. The guard computes it and writes it to the
operation context under `ISOLATION_DECISION_KEY`; a caller-supplied
value under that key is overwritten.

`require_isolated=False` relaxes only the *presence* requirement. A
proof that is present is always verified.

The guard's refusal now carries a **reason**, through a per-guard
reason channel on the guard context. A refusal that cannot be audited
cannot be acted on.

## Threat model

- **Ambient process** (the REV-006 scenario): an unrelated process in
  the session cannot approve (the confirmation is keyed by a file it
  does not have) and cannot forge isolation (the guard verifies the
  proof). **Fixed.**
- **Agent with a grant**: a grant whose lease expires no longer
  returns to the pool automatically. **Fixed.**
- **Same-process code running as the operator**: can read the
  operator's files, so it can produce a confirmation. **Not fixed, and
  out of scope** — ADR-028 already states that Python immutability is
  not a security boundary against same-process code. The fix removes
  *ambient* authority, not *same-account* authority.
- **CI runner / environment**: not a code property.

## Consequences

- A crashed executor leaves a grant in `INDETERMINATE`. An operator
  must resolve it. The CLI/SDK expose `resolve_indeterminate`.
- An approval now needs a confirmation. Every existing approval call
  site was updated; the tests that assert the *refusal* paths were
  updated to supply a matching confirmation so they still test what
  they meant to test.
- The isolation guard is stricter: a proof for another resource, from
  another provider, expired, or unverifiable, is refused. The
  production-bank test now observes the refusal at the *guard*, which
  is stronger than the old "the body noticed".
- The `memassure` namespace no longer accepts an `isolation` metadata
  mapping. The application layer passes `ISOLATION_PROOF_KEY`.

## Verification

- New: `tests/negative/test_grant_indeterminate.py` (9 tests),
  `tests/negative/test_isolation_guard_forgery.py` (13 tests),
  `tests/negative/test_approval_trust_root.py` (13 tests).
- Full suite: 302 passed (was 259).
- Reverse verification (the negative tests are sensitive to the fix):
  * reverting `recover_expired_lease()` to restore `ISSUED` → the
    retry becomes `allowed=True` and the provider write count reaches
    two;
  * reverting the guard to the boolean check → the forged-permit
    tests fail (the caller's `{"isolation": {"allowed": true}}` is
    believed again);
  * removing the confirmation check → the "approval without a
    confirmation" tests fail (the approval succeeds).
- `ruff check .` clean; `mypy core apps providers interfaces
  --ignore-missing-imports` clean.
- Bandit: 0 HIGH (the gating run passes); 12 MEDIUM + 47 LOW, which
  the non-gating `--exit-zero` report run keeps as an artifact.
