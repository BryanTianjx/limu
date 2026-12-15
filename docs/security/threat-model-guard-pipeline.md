# Threat Model: Guard Pipeline and Authorization Trust Boundary

Status: accepted (REV-005-003)

Scope: the Guard Pipeline (principal/target/isolation/scope/grant/
idempotency) and the principal/grant authorization trust boundary.

## Assets

- A side effect (write to a bank / provider) must not occur unless the
  required guards passed and a valid, single-use grant was claimed.
- The authorization grant and its single-use claim.
- The evidence/audit trail (must not be forgeable or dropped on refusal).
- Principal trust (who may request, who may approve).

## Adversaries and what is / is not mitigated

1. **Ordinary API caller** (a legitimate integration that constructs
   objects and calls the public API).
   - Mitigated: pipeline state immutability at the ordinary API layer
     (ADR-027): clearing/replacing `_guards`/`_order`/`_required`,
     rebinding `run`, and adding attributes raise. `UNTRUSTED` principals
     are refused even with a verification object and roles
     (REV-005-002). Approval is the grant guard, resolved by the trusted
     approver -- a caller-supplied approver is not accepted.
   - Not mitigated by Python alone: a caller that is already code inside
     the process can reach more than the ordinary API (see 3).

2. **Malicious plugin / untrusted extension code** running in the same
   Python process.
   - **Not mitigated** by ADR-027 or the guard pipeline. Python private
     names, `__slots__`, and `__setattr__` are not a security boundary
     against same-process code: `object.__setattr__`, monkeypatching the
     class, or direct module tampering can still reach internals. This is
     a process isolation problem, not a language problem.
   - Required control: run untrusted plugins/extensions in a **separate
     process** with OS-level isolation (container/landlock/seccomp or a
     separate service), restricted IPC, and least-privilege OS
     permissions. The Guard Pipeline runs in the trusted host process
     and only trusts results/inputs crossing that boundary with their
     integrity checks (guard_id/order/duplicate/forged checks).

3. **Same-process arbitrary code execution / malicious dependency**.
   - Out of scope for the guard pipeline: if an attacker can execute
     arbitrary code in the trusted process, they can bypass the pipeline
     directly. Mitigations are supply-chain (pinned/dependabot-locked
     deps, signed artifacts where available) and process isolation for
     any code you do not fully trust.

4. **CI runner / environment failure** (zero steps, runner allocation,
   billing). Not a code property; see the CI gate notes. A CI run with
   zero steps provides no verification evidence and must not be treated
   as a pass.

## Trust boundaries

- Untrusted caller input -> Guard Pipeline -> side effect. The pipeline
  is the enforcement point; the body must not run on refusal.
- Requester identity is a caller-supplied assertion (over the transport
  channel). Approval authority is NOT a caller-supplied object: it is the
  grant issued by the trusted approver resolver. A forged requester
  object cannot approve and cannot execute a grant-required operation
  without a real grant.
- Plugin/extension -> host process: must cross a process/IPC boundary,
  not a Python function call, if the plugin is untrusted.

## Residual risks

- A caller can present a self-asserted `TRUSTED_SESSION` *requester*
  object; this is allowed because requesters may be identified or
  trusted-session and it is not an approval. The full
  IdentityProvider/ApprovalProvider refactor (resolve the principal from
  a trusted provider rather than accepting a caller object) is the
  follow-up that removes even this assertion.
- Python immutability is an API guardrail, not a sandbox. Untrusted
  in-process code remains a process-isolation problem.
- CI evidence is only valid when jobs actually execute (non-zero steps,
  logs present). Zero-step runs are not passes.

## Mapping

- REV-004-003 / ADR-027: ordinary-API state immutability (not a
  process boundary).
- REV-005-001: real-grant baseline so integrity refusals are
  distinguishable from grant refusals.
- REV-005-002 / ADR-028: UNTRUSTED denied; approval resolver-bound;
  execution grant-gated; full IdentityProvider refactor tracked.
- REV-005-003: this document narrows the guarantee and records the
  process-isolation requirement for untrusted code.
