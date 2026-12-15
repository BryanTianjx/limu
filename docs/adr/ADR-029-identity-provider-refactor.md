# ADR-029: Full IdentityProvider / ApprovalProvider refactor (REV-005-002)

Status: accepted (core enforcement delivered; call-site migration in progress)

## Context

REV-005-002 asked to separate the identity *claim* from the verification
*result* and to stop accepting a caller-constructed `PrincipalIdentity`
as the trusted principal. ADR-028 implemented the enforceable boundary
(UNTRUSTED denied; approval resolver-bound; execution grant-gated). This
ADR delivers the full provider refactor at the enforcement points while
preserving backward compatibility.

## Decision

1. **`TrustedIdentityProvider`** (`core/.../authorization/provider.py`)
   resolves the requester (and, if configured, the approver) from a
   trusted source. The default requester resolver is
   `resolve_local_principal` (the OS trust root); a resolver can be
   injected for tests or an alternate trust root. It never returns a
   caller-constructed object.

2. **Enforcement points.**
   - `UseCaseContext.trusted_principal()` returns the provider-resolved
     requester when an `identity_provider` is configured, ignoring the
     caller-supplied `principal`; otherwise it falls back to
     `principal` (backward compatible).
   - `Executor.run(principal_provider=...)` uses the provider-resolved
     requester and ignores any caller-supplied `principal`.
   - `core/application/integration.py` passes
     `context.trusted_principal()` instead of `context.principal` at its
     principal-bearing call sites.

3. **Backward compatibility.** Without a provider, the previous behavior
   is unchanged (caller-supplied principal, subject to the UNTRUSTED
   deny and the grant gate). Existing call sites that do not pass a
   provider keep working.

4. **Approval** remains the grant guard, resolved by the trusted
   approver (no caller-supplied approver). The `ApprovalProvider`
   protocol is provided for the same treatment of approvers; wiring it
   into the grant issuance path is the follow-up.

## Threat model

- Ordinary API caller: with a provider configured, a forged caller
  principal is ignored (execution uses the provider-resolved requester);
  without a provider, the caller principal is still subject to the
  UNTRUSTED deny and the grant gate. Residual: a caller who controls the
  composition root (and thus whether a provider is wired) can still
  omit the provider and pass a principal -- but that principal cannot
  approve and cannot execute a grant-required operation without a real
  grant. Full removal requires making the provider mandatory at the
  composition root (see migration).
- Malicious plugin / same-process code: out of scope for Python
  (see ADR-027 / threat-model-guard-pipeline.md); requires process
  isolation.
- CI runner / environment: not a code property.

## Residual / migration

- Call sites that construct `UseCaseContext` without an
  `identity_provider` still use the caller-supplied `principal` (compat).
  Migrating them to inject a `TrustedIdentityProvider` is the remaining
  work to make the trusted resolution mandatory. The principal-bearing
  path (`integration.py`) now prefers the provider.
- Other `context.executor.run(...)` call sites
  (`backup.py`, `deployment.py`, `doctor.py`, `provider.py`,
  `workflow.py`) do not pass a principal; they should be reviewed and,
  where a grant/approval is required, wired to the provider as well.
- A full API that makes the provider mandatory (removing the
  caller-supplied `principal`) is a breaking change and is a separate,
  reviewed decision; this ADR delivers the enforcement points with
  backward compatibility.

## Verification

- New: `tests/negative/test_identity_provider_refactor.py` (4 tests):
  context ignores a forged principal for the provider-resolved requester;
  the executor ignores a forged caller principal when a provider is
  configured and executes; a provider resolving UNTRUSTED is refused;
  backward compatibility without a provider.
- Existing 002 tests (`test_principal_trust_boundary.py`) and the
  001 real-grant baseline still pass; the integration path change is
  backward compatible (falls back to `context.principal`).
