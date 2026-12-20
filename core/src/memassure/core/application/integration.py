"""Agent integration and end-to-end validation use cases.

Two use cases with different risk profiles:

* :func:`validate_agent_connection` -- read-only. It checks how the agent
  host is wired to the provider. It does not write.
* :func:`run_memory_e2e_test` -- a controlled write. It is the case
  ADR-020 and MA-004 are about.

The E2E rules, all of them enforced here rather than in the CLI:

1. **An isolated target is required.** Without one, the operation refuses
   to write (NEG-014).
2. **A production-looking target is refused** unless it was separately
   approved (NEG-015).
3. **Synthetic data with a unique marker.** The marker is what makes
   cleanup possible.
4. **Cleanup is reported as its own evidence.** A cleanup failure is at
   least a WARN, never a clean PASS (NEG-016).
5. **A provider that cannot isolate is not allowed to claim a sandbox**
   (NEG-017).
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional, Tuple

from memassure.core.application import UseCaseContext, UseCaseResult, check
from memassure.core.contracts.operation_types import (
    AGENT_VALIDATE_CONNECTION,
    MEMORY_E2E,
)
from memassure.core.contracts.isolation import (
    ISOLATION_PROOF_KEY,
    DeploymentMode,
    ProductionApproval,
    decide_isolation,
    load_isolation_proof_key,
)
from memassure.core.contracts.operation import plan_digest
from memassure.core.domain.check import CheckResult
from memassure.core.domain.operation import ExecutionMode

#: The scope names an E2E run needs authorized.
E2E_SCOPE = ("memory.write", "memory.read", "memory.cleanup")

#: The E2E stages whose failure is a failure, not a warning.
#:
#: MEMASSURE-AUD-002 F16: a critical stage failure used to be
#: downgraded to WARN, so a run whose write probe failed could still
#: aggregate into a "successful" E2E test. These stages are the
#: security-relevant ones: the write probe, the read-back verification
#: and the isolation proof. Their failure is FAIL.
CRITICAL_E2E_STAGES = frozenset(
    {
        "isolation",
        "write",
        "write_probe",
        "read_back",
        "readback",
        "verify",
        "verification",
        "retain",
        "recall",
        "cleanup",
        "security",
    }
)

#: The stages whose failure is advisory.
#:
#: These are the informational probes -- the ones that report on the
#: environment rather than prove that a write happened. A failure here
#: is a WARN.
E2E_ADVISORY_STAGES = frozenset(
    {
        "latency",
        "timing",
        "stats",
        "metrics",
        "info",
        "optional",
    }
)


def _stage_severity(name: str, ok: bool) -> CheckResult:
    """The check result an E2E stage's outcome maps to.

    Args:
        name: the stage name.
        ok: whether the stage succeeded.

    Returns:
        :attr:`CheckResult.PASS` when the stage succeeded.
        :attr:`CheckResult.FAIL` when a critical stage failed.
        :attr:`CheckResult.WARN` when an advisory stage failed.
    """
    if ok:
        return CheckResult.PASS
    normalized = (name or "").strip().lower().replace("-", "_")
    if normalized in E2E_ADVISORY_STAGES:
        return CheckResult.WARN
    # An unknown stage is treated as critical: it is not known to be
    # harmless, and the whole point of the finding is that a critical
    # failure must not be downgraded.
    return CheckResult.FAIL


def _e2e_stage_check(
    name: str, stage: Dict[str, Any], write_probe: bool
) -> Tuple[str, CheckResult, str]:
    """Map one E2E stage to a report check (REV-007-F11).

    A stage that did not run (``not_checked``) is ``NOT_CHECKED`` and
    never ``PASS``. A skipped write is ``NOT_CHECKED`` too, not PASS.
    """
    if stage.get("not_checked"):
        return name, CheckResult.NOT_CHECKED, stage.get("detail", "")
    if name == "write" and not write_probe:
        return name, CheckResult.NOT_CHECKED, "the write probe was not requested"
    return name, _stage_severity(name, bool(stage.get("ok"))), stage.get("detail", "")


def _e2e_cleanup_check(
    cleanup_info: Dict[str, Any], cleanup_requested: bool
) -> Tuple[str, CheckResult, str]:
    """Map the cleanup evidence to a report check (REV-007-F11).

    Cleanup that was not requested is ``NOT_CHECKED``, not a PASS: a
    skipped cleanup is not a verified cleanup. When it was requested
    and did not succeed, the probe marker stays in the provider and
    that is a FAIL, never a warning (MEMASSURE-AUD-002 F16).
    """
    if not cleanup_requested:
        return "e2e.cleanup", CheckResult.NOT_CHECKED, "cleanup was not requested"
    ok = bool(cleanup_info.get("ok", False))
    return (
        "e2e.cleanup",
        CheckResult.PASS if ok else CheckResult.FAIL,
        cleanup_info.get("detail", "cleanup did not run"),
    )


#: The name-based isolation heuristic has been removed.
#:
#: MEMASSURE-AUD-002 F03: inferring isolation from the resource's name
#: is a guess, and a guessable one -- naming a production bank
#: "prod-sandbox" would have made a real write go to production. The
#: provider's own resource metadata is the only source now; see
#: :meth:`memassure.core.contracts.provider.ProviderPort.isolation_proof`.


def validate_agent_connection(
    context: UseCaseContext,
    *,
    host: str = "hermes",
    endpoint: Optional[str] = None,
) -> UseCaseResult:
    """Check an agent host's wiring to the provider.

    Read-only: it inspects the host configuration and reports. It does
    not configure anything and it does not write a memory.
    """
    provider = context.provider

    def body(_op: Any) -> Dict[str, Any]:
        from memassure.core.contracts.host import HostCheck

        checks: List[Dict[str, Any]] = []
        summary: Dict[str, Any] = {"host": host}

        # The provider side: is there something to connect to?
        identity = provider.identity()
        reachable = identity.get("status") != "unreachable"
        checks.append(
            check(
                "provider.reachable",
                CheckResult.PASS if reachable else CheckResult.FAIL,
                f"status={identity.get('status', 'unknown')}",
            )
        )

        # The host side: is the host installed and does it have a config?
        host_checks: List[HostCheck] = []
        try:
            from memassure.core.application.hosts import discover_host

            adapter = discover_host(host)
            info = adapter.discover()
            summary["host_info"] = info.to_dict()
            checks.append(
                check(
                    "host.discovered",
                    CheckResult.PASS,
                    f"host={info.host_id} version={info.version or 'unknown'}",
                )
            )
            host_checks = adapter.check_integration(
                endpoint or identity.get("api_url", "")
            )
        except Exception as exc:  # noqa: BLE001 - host adapters are external
            checks.append(check("host.discovered", CheckResult.NOT_CHECKED, str(exc)))

        for item in host_checks:
            checks.append(
                check(
                    f"host.{item.name}",
                    item.result,
                    item.detail,
                )
            )

        if not host_checks and reachable:
            checks.append(
                check(
                    "host.integration",
                    CheckResult.NOT_CHECKED,
                    "the host adapter reported no integration checks",
                )
            )

        return {"checks": checks, "summary": summary}

    outcome = context.executor.run(
        operation_type=AGENT_VALIDATE_CONNECTION,
        mode=ExecutionMode.READ_ONLY,
        target=host,
        body=body,
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        evidence_type="integration",
        subject=f"{host} integration",
    )
    return _to_result(outcome)


def build_e2e_plan(
    bank_id: str, host: str, write_probe: bool, cleanup: bool
) -> Dict[str, Any]:
    """The deterministic plan bound to an E2E grant.

    It describes the requested work only: no synthetic marker (which
    would change every digest) and no isolation verdict (which is a
    guard result, not a request).

    It is public because the *authorization request* must describe the
    same work: the grant's ``plan_digest`` is compared against the plan
    of the run that claims it (ADR-025). A request that built a
    different plan could never be claimed by the run it authorises.
    """
    return {
        "operation": "memory.e2e",
        "bank_id": bank_id,
        "host": host,
        "write_probe": write_probe,
        "cleanup": cleanup,
    }


#: The historical private name, kept so the existing call sites and
#: tests keep working. Both names describe the same plan.
_e2e_plan = build_e2e_plan


def run_memory_e2e_test(
    context: UseCaseContext,
    *,
    bank_id: str,
    host: str = "hermes",
    write_probe: bool = True,
    cleanup: bool = True,
    production_approval: Optional[ProductionApproval] = None,
    base_url: Optional[str] = None,
    timeout: float = 120.0,
    grant_id: Optional[str] = None,
    operation_id: Optional[str] = None,
    deployment_mode: DeploymentMode = DeploymentMode.BASIC,
) -> UseCaseResult:
    """Run a controlled end-to-end memory write/read/cleanup cycle.

    Args:
        context: the use-case collaborators.
        bank_id: the target bank. It must be an isolated target unless
            *specially_approved_production* is set.
        host: the agent host to validate.
        write_probe: whether to perform the write stage.
        cleanup: whether to remove the synthetic memories afterwards.
        production_approval: the approval that permits a write to a
            production resource. It must reference an authorization
            grant; there is no boolean override (MEMASSURE-AUD-002 F03).
        base_url: the provider base URL.
        timeout: the per-stage timeout.
        grant_id: the authorization grant covering this run.
        operation_id: the operation id to run under. It must be the id
            the authorization request used, because the grant is bound
            to it (ADR-025). It is generated when it is not given.
        deployment_mode: whether this is a production or basic
            deployment. In production mode an isolation proof key is
            mandatory and unsigned proofs are refused (REV-008-F03).

    Returns:
        The result of the run. A refusal is a result, not an exception.
    """
    provider = context.provider
    marker = f"memassure-e2e-{uuid.uuid4().hex[:12]}"

    # ── the isolation gate ──────────────────────────────────────────────
    # This is evaluated *before* the body runs, because the body writes.
    # A target that is not provably isolated must not reach the write
    # path at all (ADR-020, NEG-014, NEG-015).
    #
    # The proof comes from the provider. The *name* of the bank is
    # never consulted: a production bank called "test-sandbox" is
    # production, because the provider's own metadata says so
    # (MEMASSURE-AUD-002 F03).
    capabilities = provider.capabilities

    # ── the unsupported-capability path ────────────────────────────────
    # A provider that cannot run a synthetic probe must not write, and
    # crucially its refusal must go through the Executor so that the
    # guard pipeline runs and an evidence record is written
    # (REV-003-P1-004). Returning a UseCaseResult here would bypass the
    # grant checks, the idempotency key and the evidence store entirely
    # -- an audit gap.
    #
    # The body refuses immediately: the side effect never runs, but the
    # refusal itself is recorded as evidence, exactly like any other
    # guard refusal. The plan describes the requested work (not the
    # outcome), so a grant bound to this plan matches this run.
    if not capabilities.synthetic_e2e:
        mode = ExecutionMode.ISOLATED_TEST
        outcome = context.executor.run(
            operation_type=MEMORY_E2E,
            mode=mode,
            target=bank_id,
            body=lambda _op: {
                "checks": [
                    check(
                        "e2e.isolation",
                        CheckResult.FAIL,
                        "the provider does not support a synthetic E2E probe",
                    ),
                    check("e2e.write", CheckResult.NOT_CHECKED, "not attempted"),
                ],
                "summary": {
                    "bank_id": bank_id,
                    "host": host,
                    "refused": True,
                    "unsupported": True,
                },
                "refused": True,
            },
            requested_by=context.requested_by,
            principal=context.trusted_principal(),
            operation_id=operation_id,
            plan=build_e2e_plan(bank_id, host, write_probe, cleanup),
            scope=list(E2E_SCOPE),
            grant_id=grant_id,
            preconditions=[
                "the target bank has a verifiable isolation proof",
                "the provider supports a synthetic E2E probe",
                "cleanup runs and is reported as separate evidence",
            ],
            evidence_type="validation",
            subject=f"e2e {bank_id}",
        )
        if outcome.result.get("refused"):
            outcome.refused = True
            outcome.error = (
                f"target {bank_id!r} is not supported for E2E; refusing to write"
            )
        return _to_result(outcome)

    proof = provider.isolation_proof(bank_id)
    try:
        # The E2E gate must apply the same MAC rule as the guard: pass
        # the configured key so an unsigned proof cannot be decided
        # allowed here. A malformed key makes this pre-decision lenient,
        # but the execution guard still fails closed (it denies when the
        # key is unusable), so no write can happen.
        proof_key = load_isolation_proof_key()
    except ValueError:
        proof_key = None
    e2e_plan = build_e2e_plan(bank_id, host, write_probe, cleanup)
    executor_authorization = getattr(context.executor, "authorization", None)
    authorization_store = (
        getattr(executor_authorization, "_store", None)
        or getattr(executor_authorization, "store", None)
        or executor_authorization
    )
    isolation_decision = decide_isolation(
        proof=proof,
        provider_id=provider.provider_id,
        resource_id=bank_id,
        production_approval=production_approval,
        proof_key=proof_key,
        authorization_store=authorization_store,
        operation_id=operation_id,
        scope=list(E2E_SCOPE),
        plan_digest=plan_digest(e2e_plan),
        deployment_mode=deployment_mode,
    )
    isolation_proven = isolation_decision.allowed

    # The plan is what the grant is bound to, so it must be
    # deterministic and it must describe the *requested* work, not the
    # outcome of checking it.
    #
    # Two things are therefore deliberately NOT in the plan:
    #
    # * the synthetic marker, which identifies this run's probe rather
    #   than the operation -- a random marker would make every digest
    #   unique, and no grant could ever be approved for the run it
    #   authorises;
    # * the isolation verdict, which is the *result* of a guard. If it
    #   were in the plan, the plan would differ between a request that
    #   is allowed and one that is refused, and a grant approved for
    #   the allowed one would not match the refused one.
    #
    # The isolation decision travels in the operation metadata, where
    # the isolation guard reads it.
    plan = build_e2e_plan(bank_id, host, write_probe, cleanup)

    def body(_op: Any) -> Dict[str, Any]:
        # First statement in the body: the write happens later, so this
        # is the last gate before it.
        if not isolation_proven:
            reason = isolation_decision.reason
            return {
                "checks": [
                    check("e2e.isolation", CheckResult.FAIL, reason),
                    check("e2e.write", CheckResult.NOT_CHECKED, "not attempted"),
                ],
                "summary": {
                    "bank_id": bank_id,
                    "host": host,
                    "marker": marker,
                    "isolated": False,
                    "refused": True,
                    "isolation": isolation_decision.to_dict(),
                },
                "refused": True,
            }

        result = context.operations.run_e2e(
            bank_id=bank_id,
            host=host,
            write_probe=write_probe,
            cleanup=cleanup,
            timeout=timeout,
            base_url=base_url or getattr(provider, "api_url", ""),
        )
        data = result.to_dict()
        stages = data.get("stages", [])

        checks: List[Dict[str, Any]] = []
        for stage in stages:
            name, severity, detail = _e2e_stage_check(
                stage.get("name", "stage"), stage, write_probe
            )
            checks.append(check(f"e2e.{name}", severity, detail))

        # A skipped write is NOT_CHECKED, never PASS.
        if not write_probe:
            checks.append(
                check(
                    "e2e.write",
                    CheckResult.NOT_CHECKED,
                    "the write probe was not requested",
                )
            )

        # The cleanup result is its own evidence (ADR-020).
        cleanup_info = data.get("cleanup", {}) or {}
        cleanup_requested = bool(cleanup_info.get("requested", cleanup))
        cleanup_name, cleanup_severity, cleanup_detail = _e2e_cleanup_check(
            cleanup_info, cleanup_requested
        )
        checks.append(check(cleanup_name, cleanup_severity, cleanup_detail))

        return {
            "checks": checks,
            "summary": {
                "bank_id": bank_id,
                "host": host,
                "marker": marker,
                "isolated": True,
                "isolation": isolation_decision.to_dict(),
                "loop": data,
            },
        }

    mode = ExecutionMode.ISOLATED_TEST
    outcome = context.executor.run(
        operation_type=MEMORY_E2E,
        mode=mode,
        target=bank_id,
        body=body,
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        operation_id=operation_id,
        plan=plan,
        scope=list(E2E_SCOPE),
        grant_id=grant_id,
        metadata={
            # REV-006-P0-003: the *proof* travels with the operation,
            # not a verdict. The isolation guard verifies it against
            # the provider and the target itself; the caller cannot
            # assert that the target is isolated.
            ISOLATION_PROOF_KEY: proof,
            "production_approval": production_approval,
        },
        preconditions=[
            "the target bank has a verifiable isolation proof",
            "the write uses synthetic data with a unique marker",
            "cleanup runs and is reported as separate evidence",
        ],
        evidence_type="validation",
        subject=f"e2e {bank_id}",
    )

    if outcome.result.get("refused"):
        outcome.refused = True
        outcome.error = (
            f"target {bank_id!r} is not a verified isolated target; "
            "refusing to write (ADR-020)"
        )

    return _to_result(outcome)


def _to_result(outcome: Any) -> UseCaseResult:
    """Convert an execution outcome into the shared use-case result."""
    return UseCaseResult(
        operation_id=outcome.context.operation_id,
        operation_type=outcome.context.operation_type,
        mode=outcome.context.mode.value,
        status=outcome.context.status.value,
        checks=outcome.checks,
        summary=outcome.result.get("summary", {}),
        evidence_ids=outcome.evidence_ids,
        refused=outcome.refused,
        error=outcome.error,
    )


__all__ = [
    "validate_agent_connection",
    "run_memory_e2e_test",
    "E2E_SCOPE",
]
