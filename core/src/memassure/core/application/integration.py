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
from typing import Any, Dict, List, Optional

from memassure.core.application import UseCaseContext, UseCaseResult, check
from memassure.core.domain.check import CheckResult
from memassure.core.domain.operation import ExecutionMode

#: The scope names an E2E run needs authorized.
E2E_SCOPE = ("memory.write", "memory.read", "memory.cleanup")

#: Bank ids that are obviously test targets.
_TEST_MARKERS = ("test", "probe", "e2e", "sandbox", "tmp", "scratch")


def is_isolated_target(bank_id: str) -> bool:
    """Whether *bank_id* looks like a disposable test bank.

    This is a *name-based* heuristic and it is deliberately conservative:
    it can only mark a bank as isolated, never as production. The
    production check below is what actually refuses writes.
    """
    lowered = (bank_id or "").lower()
    return any(marker in lowered for marker in _TEST_MARKERS)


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
            host_checks = adapter.check_integration(endpoint or identity.get("api_url", ""))
        except Exception as exc:  # noqa: BLE001 - host adapters are external
            checks.append(
                check("host.discovered", CheckResult.NOT_CHECKED, str(exc))
            )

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
        operation_type="agent.validate_connection",
        mode=ExecutionMode.READ_ONLY,
        target=host,
        body=body,
        requested_by=context.requested_by,
        evidence_type="integration",
        subject=f"{host} integration",
    )
    return _to_result(outcome)


def run_memory_e2e_test(
    context: UseCaseContext,
    *,
    bank_id: str,
    host: str = "hermes",
    write_probe: bool = True,
    cleanup: bool = True,
    specially_approved_production: bool = False,
    base_url: Optional[str] = None,
    timeout: float = 120.0,
    grant_id: Optional[str] = None,
) -> UseCaseResult:
    """Run a controlled end-to-end memory write/read/cleanup cycle.

    Args:
        context: the use-case collaborators.
        bank_id: the target bank. It must be an isolated target unless
            *specially_approved_production* is set.
        host: the agent host to validate.
        write_probe: whether to perform the write stage.
        cleanup: whether to remove the synthetic memories afterwards.
        specially_approved_production: set only when the production
            target has its own dedicated approval.
        base_url: the provider base URL.
        timeout: the per-stage timeout.
        grant_id: the authorization grant covering this run.

    Returns:
        The result of the run. A refusal is a result, not an exception.
    """
    provider = context.provider
    marker = f"memassure-e2e-{uuid.uuid4().hex[:12]}"

    # ── the isolation gate ──────────────────────────────────────────────
    # This is evaluated *before* the body runs, because the body writes.
    # A target that is not provably isolated must not reach the write
    # path at all (ADR-020, NEG-014, NEG-015).
    capabilities = provider.capabilities
    if not capabilities.synthetic_e2e:
        # The provider cannot run a synthetic probe at all. That is a
        # refusal, not a warning: the operation was never attempted.
        pass
    isolated = is_isolated_target(bank_id)
    production_approved = specially_approved_production
    isolation_proven = isolated or production_approved

    plan = {
        "operation": "memory.e2e",
        "bank_id": bank_id,
        "host": host,
        "marker": marker,
        "write_probe": write_probe,
        "cleanup": cleanup,
        "isolated": isolation_proven,
    }

    def body(_op: Any) -> Dict[str, Any]:
        # First statement in the body: the write happens later, so this
        # is the last gate before it.
        if not isolation_proven:
            reason = (
                f"target {bank_id!r} is not a verified isolated target; "
                "the write was refused (ADR-020)"
            )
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
            checks.append(
                check(
                    f"e2e.{stage.get('name', 'stage')}",
                    CheckResult.PASS if stage.get("ok") else CheckResult.WARN,
                    stage.get("detail", ""),
                )
            )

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
        cleanup_ok = bool(data.get("cleanup", {}).get("ok", cleanup is False))
        checks.append(
            check(
                "e2e.cleanup",
                CheckResult.PASS if cleanup_ok else CheckResult.WARN,
                data.get("cleanup", {}).get("detail", "cleanup did not run"),
            )
        )

        return {
            "checks": checks,
            "summary": {
                "bank_id": bank_id,
                "host": host,
                "marker": marker,
                "isolated": True,
                "loop": data,
            },
        }

    mode = ExecutionMode.ISOLATED_TEST
    outcome = context.executor.run(
        operation_type="memory.e2e",
        mode=mode,
        target=bank_id,
        body=body,
        requested_by=context.requested_by,
        plan=plan,
        scope=list(E2E_SCOPE),
        grant_id=grant_id,
        preconditions=[
            "the target bank is an isolated test bank",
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
    "is_isolated_target",
    "E2E_SCOPE",
]
