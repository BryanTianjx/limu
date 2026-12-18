# REV-005-006 Re-audit: #1 Trusted Principal, #2 Atomic Grant Claim, #3 Isolation Proof, #4 Credential Redaction

Status: re-audited 2026-12-15 (read-only verification of the four key
safety paths; fixes only where a gap was found).

Method: read the decision/claim/redaction logic, ran the existing NEG
suites, and checked the 002 fix (UNTRUSTED denied) and the 001 real-grant
baseline. No new gaps found that require code changes in this re-audit.

## #1 Trusted Principal — PASS (with 002 fix)

- `AuthorizationService.approve()` resolves the approver via the trusted
  `approver_resolver` and accepts no caller-supplied approver
  (`core/.../authorization/__init__.py`). Approval cannot be forged by
  constructing a principal.
- `principal_guard` now denies `UNTRUSTED` even with a `VerificationContext`
  and approver roles (REV-005-002, `guards.py`), so a caller-constructed
  untrusted identity cannot execute a grant-required operation.
- Requester is a caller assertion over the transport; approval is the
  grant, resolver-bound. Separation of duties holds (approver != requester
  in the grant flow).
- Evidence: `tests/negative/test_auth_trust_boundary.py`,
  `tests/negative/test_principal_trust_boundary.py` (3 tests, reverse
  verified: old logic executes the forged principal; new test fails
  without the fix), and the 001 real-grant positives.
- Residual (documented, ADR-028): a self-asserted `TRUSTED_SESSION`
  *requester* assertion remains possible; full IdentityProvider refactor
  is the follow-up. Not an approval forgery.

## #2 Atomic Grant Claim / Release / Retry — PASS

- `store.py` performs claim/completion/release under `file_lock` (atomic
  read-modify-write on the lock file). A completed claim is terminal for
  its idempotency key; a released claim is distinguishable from a claimed
  one and allows a fresh retry; an expired lease is reclaimed as
  `expired`, not `released` (P1-001 fix). The completed/released logic
  and the idempotency semantics are present and covered.
- Evidence: `tests/negative/test_grant_claims.py` (in the 47-test NEG run)
  plus the P1-001 retry/release/expiry coverage from the prior round.
- Residual: concurrency under very high contention is covered by the file
  lock but not load-tested here; the lock is the serialization point.

## #3 Isolation Proof — PASS

- `decide_isolation` binds the proof to provider/resource, enforces
  expiry, and requires an explicit production approval for isolated
  execution; it reads an explicit isolation decision from metadata and
  refuses when none is supplied in isolated-test mode
  (`core/.../contracts/isolation.py`). Binding and expiry checks are
  present.
- Evidence: `tests/negative/test_isolation_proof.py` (in the 47-test NEG
  run), including the "real isolated bank runs with a valid proof" and
  "refused without/with invalid proof" cases.

## #4 Credential Redaction — PASS

- `protect_credentials` is unconditional and applies at every level
  (including `RedactionLevel.OFF`); the DSN is handled by a parser using
  the RFC 3986 last-`@` split (so a password containing `@` is not
  mis-split) and redacts userinfo; evidence re-redaction on write is
  present (`core/.../evidence/redaction.py`).
- Evidence: `tests/negative/test_p0_contract.py` / redaction NEG cases
  (in the broader suite) plus the documented OFF-mode and DSN parsing
  behavior in the module.

## Summary

| Area | Re-audit result | Evidence |
|------|----------------|----------|
| #1 Trusted Principal | PASS (002 fix applied) | auth_trust_boundary + principal_trust_boundary (3) + reverse |
| #2 Atomic Grant Claim | PASS | grant_claims (NEG) + P1-001 coverage |
| #3 Isolation Proof | PASS | isolation_proof (NEG) |
| #4 Credential Redaction | PASS | p0_contract / redaction NEG + OFF/DSN logic |

No code changes were required by this re-audit. The earlier P0 items
(REV-005-001/002) were fixed in the prior round and re-confirmed here.
