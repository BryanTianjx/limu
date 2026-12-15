# ADR-028: Principal trust boundary and the approval/requester split

Status: accepted

## Context

REV-005-002 found that `PrincipalIdentity` is a public, frozen dataclass
whose constructor accepts `trust_level`, `verification` and `roles`, and
that `principal_guard` decided trust with `is_verified` -- which only
checks `verification is not None`. It never read `trust_level`. So a
caller could construct a principal with `trust_level=UNTRUSTED` plus a
`VerificationContext` and an `APPROVER` role and the principal guard
would allow it (demonstrated: the forged principal executed a
grant-required operation with a valid grant).

This ADR records the trust boundary that is now enforced, what is
deliberately out of scope, and the residual that a full
IdentityProvider/ApprovalProvider refactor would address.

## Decision

1. **`principal_guard` denies `UNTRUSTED`.** A principal with
   `trust_level is TrustLevel.UNTRUSTED` is refused even when it carries
   a verification object and approver roles. Trust is now a separate
   assertion from "has a verification object", not the same thing.
   `IDENTIFIED` and `TRUSTED_SESSION` requesters remain valid (the
   requester model uses `IDENTIFIED`, e.g. the CLI client), so the fix
   does not require a trusted session for every requester.

2. **Approval is not a principal object.** Approval is the grant guard,
   and a grant is only issued by `AuthorizationService.approve`, which
   resolves the approver from the trusted `approver_resolver` and accepts
   no caller-supplied approver (already true; kept and tested). A forged
   `TRUSTED_SESSION` principal passed to `Executor.run` is a *requester*
   assertion, not an approval: executing a grant-required operation still
   requires a real, resolver-approved grant bound to the
   operation/target/scope/plan.

3. **`Executor.run(principal=...)` is the requester**, supplied by the
   caller over the transport channel (CLI/SDK/MCP). It is not, and must
   not be treated as, an approval artifact. What a caller cannot do is
   obtain approval by constructing an object: approval needs the trusted
   resolver, and execution needs a grant.

4. **Scope / threat model.**
   - Ordinary API caller: UNTRUSTED denied (fixed); forged trusted
     identity cannot approve or execute without a grant (fixed for the
     execution path).
   - Malicious plugin or arbitrary same-process Python: NOT mitigated by
     any of this. Python immutability/conventions are not a security
     boundary against same-process code (see ADR-027 narrowing). Such
     code needs process/OS isolation and restricted IPC.
   - Transport authentication of the requester (CLI/SDK/MCP): out of
     scope here; the principal object is the requester assertion from
     that channel.

## Residual / follow-up

A caller can still present a `TRUSTED_SESSION` *requester* object
(self-asserted) -- allowed, because requesters may be identified or
trusted-session, and it is not an approval. The complete fix suggested
in REV-005-002 -- separate the identity *claim* from the verification
*result* via an `IdentityProvider` (`authenticate`/`verify`/`resolve`)
and an `ApprovalProvider` (`authenticate_approver`/`issue_approval_assertion`),
with the Executor resolving the principal from a trusted provider instead
of accepting a caller-constructed one -- is a larger refactor of the
authorization API and all CLI/SDK/MCP call sites. It is tracked as a
follow-up; this ADR implements the enforceable boundary (UNTRUSTED
denied; approval resolver-bound; execution grant-gated) that closes the
demonstrated privilege escalation without breaking the requester model.

## Consequences

- Forged `UNTRUSTED` + roles + verification no longer executes, even
  with a valid grant.
- Forged `TRUSTED_SESSION` principal alone cannot execute a
  grant-required operation (no grant = refused).
- Legitimate `IDENTIFIED` requester + real grant still executes.
- Reverse verification: with the UNTRUSTED deny removed (old logic), the
  forged UNTRUSTED + valid grant executes, so the new negative test is
  sensitive to the fix.

## Verification

- New: `tests/negative/test_principal_trust_boundary.py` (3 tests).
- Full suite: 254 passed (was 246; +8 new: 5 for REV-005-001, 3 for
  REV-005-002), no regressions.
- Reverse: old principal_guard logic executes the forged UNTRUSTED
  principal with a valid grant (probe), confirming the negative test
  fails without the fix.
