"""Agent integration and controlled end-to-end validation use cases.

All executable logic is held by trusted handlers. Isolation proofs and
production approvals are passed through Executor metadata so the guard pipeline
can validate them before a handler is invoked.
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

E2E_SCOPE = ("memory.write", "memory.read", "memory.cleanup")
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
E2E_ADVISORY_STAGES = frozenset(
    {"latency", "timing", "stats", "metrics", "info", "optional"}
)


def _stage_severity(name: str, ok: bool) -> CheckResult:
    if ok:
        return CheckResult.PASS
    normalized = (name or "").strip().lower().replace("-", "_")
    if normalized in E2E_ADVISORY_STAGES:
        return CheckResult.WARN
    return CheckResult.FAIL


def _e2e_stage_check(
    name: str, stage: Dict[str, Any], write_probe: bool
) -> Tuple[str, CheckResult, str]:
    if stage.get("not_checked"):
        return name, CheckResult.NOT_CHECKED, stage.get("detail", "")
    if name == "write" and not write_probe:
        return name, CheckResult.NOT_CHECKED, "the write probe was not requested"
    return name, _stage_severity(name, bool(stage.get("ok"))), stage.get("detail", "")


def _e2e_cleanup_check(
    cleanup_info: Dict[str, Any], cleanup_requested: bool
) -> Tuple[str, CheckResult, str]:
    if not cleanup_requested:
        return "e2e.cleanup", CheckResult.NOT_CHECKED, "cleanup was not requested"
    ok = bool(cleanup_info.get("ok", False))
    return (
        "e2e.cleanup",
        CheckResult.PASS if ok else CheckResult.FAIL,
        cleanup_info.get("detail", "cleanup did not run"),
    )


def _handle_validate_agent_connection(
    _op: Any, args: Dict[str, Any], runtime: Any
) -> Dict[str, Any]:
    from memassure.core.contracts.host import HostCheck

    host = str(args.get("host", "hermes"))
    endpoint = args.get("endpoint")
    provider = runtime.provider
    checks: List[Dict[str, Any]] = []
    summary: Dict[str, Any] = {"host": host}
    identity = provider.identity()
    reachable = identity.get("status") != "unreachable"
    checks.append(
        check(
            "provider.reachable",
            CheckResult.PASS if reachable else CheckResult.FAIL,
            f"status={identity.get('status', 'unknown')}",
        )
    )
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
        checks.append(check("host.discovered", CheckResult.NOT_CHECKED, str(exc)))
    for item in host_checks:
        checks.append(check(f"host.{item.name}", item.result, item.detail))
    if not host_checks and reachable:
        checks.append(
            check(
                "host.integration",
                CheckResult.NOT_CHECKED,
                "the host adapter reported no integration checks",
            )
        )
    return {"checks": checks, "summary": summary}


def build_e2e_plan(
    bank_id: str, host: str, write_probe: bool, cleanup: bool
) -> Dict[str, Any]:
    """Return deterministic authorization-bound E2E intent."""
    return {
        "operation": "memory.e2e",
        "bank_id": bank_id,
        "host": host,
        "write_probe": write_probe,
        "cleanup": cleanup,
    }


_e2e_plan = build_e2e_plan


def _handle_memory_e2e(
    operation: Any, args: Dict[str, Any], runtime: Any
) -> Dict[str, Any]:
    bank_id = str(args["bank_id"])
    host = str(args.get("host", "hermes"))
    write_probe = bool(args.get("write_probe", True))
    cleanup = bool(args.get("cleanup", True))
    timeout = float(args.get("timeout", 120.0))
    base_url = args.get("base_url")
    provider = runtime.provider
    marker = f"memassure-e2e-{uuid.uuid4().hex[:12]}"

    if not provider.capabilities.synthetic_e2e:
        return {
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
        }

    proof = operation.metadata.get(ISOLATION_PROOF_KEY)
    production_approval = operation.metadata.get("production_approval")
    try:
        proof_key = load_isolation_proof_key()
    except ValueError:
        proof_key = None

    authorization = runtime.authorization
    authorization_store = (
        getattr(authorization, "_store", None)
        or getattr(authorization, "store", None)
        or authorization
    )
    isolation_decision = decide_isolation(
        proof=proof,
        provider_id=provider.provider_id,
        resource_id=bank_id,
        production_approval=production_approval,
        proof_key=proof_key,
        authorization_store=authorization_store,
        operation_id=operation.operation_id,
        scope=list(E2E_SCOPE),
        plan_digest=plan_digest(build_e2e_plan(bank_id, host, write_probe, cleanup)),
        deployment_mode=runtime.deployment_mode,
    )
    if not isolation_decision.allowed:
        return {
            "checks": [
                check("e2e.isolation", CheckResult.FAIL, isolation_decision.reason),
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

    result = runtime.operations.run_e2e(
        bank_id=bank_id,
        host=host,
        write_probe=write_probe,
        cleanup=cleanup,
        timeout=timeout,
        base_url=base_url or getattr(provider, "api_url", ""),
    )
    data = result.to_dict()
    checks: List[Dict[str, Any]] = []
    for stage in data.get("stages", []):
        name, severity, detail = _e2e_stage_check(
            stage.get("name", "stage"), stage, write_probe
        )
        checks.append(check(f"e2e.{name}", severity, detail))
    if not write_probe:
        checks.append(
            check(
                "e2e.write",
                CheckResult.NOT_CHECKED,
                "the write probe was not requested",
            )
        )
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


def validate_agent_connection(
    context: UseCaseContext,
    *,
    host: str = "hermes",
    endpoint: Optional[str] = None,
) -> UseCaseResult:
    """Check an agent host's wiring to the provider."""
    outcome = context.executor.run(
        operation_type=AGENT_VALIDATE_CONNECTION,
        mode=ExecutionMode.READ_ONLY,
        target=host,
        implementation_args={"host": host, "endpoint": endpoint},
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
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
    production_approval: Optional[ProductionApproval] = None,
    base_url: Optional[str] = None,
    timeout: float = 120.0,
    grant_id: Optional[str] = None,
    operation_id: Optional[str] = None,
    deployment_mode: DeploymentMode = DeploymentMode.BASIC,
) -> UseCaseResult:
    """Run a controlled E2E probe after Executor guards validate authorization.

    The legacy deployment_mode argument is retained for source compatibility;
    it is deliberately ignored. The handler uses the deployment mode injected
    by the trusted composition root, never this caller-provided value.
    """
    provider = context.provider
    proof = (
        provider.isolation_proof(bank_id)
        if provider.capabilities.synthetic_e2e
        else None
    )
    plan = build_e2e_plan(bank_id, host, write_probe, cleanup)
    metadata: Dict[str, Any] = {"production_approval": production_approval}
    if proof is not None:
        metadata[ISOLATION_PROOF_KEY] = proof
    outcome = context.executor.run(
        operation_type=MEMORY_E2E,
        mode=ExecutionMode.ISOLATED_TEST,
        target=bank_id,
        implementation_args={
            "bank_id": bank_id,
            "host": host,
            "write_probe": write_probe,
            "cleanup": cleanup,
            "base_url": base_url,
            "timeout": timeout,
        },
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        operation_id=operation_id,
        plan=plan,
        scope=list(E2E_SCOPE),
        grant_id=grant_id,
        metadata=metadata,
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
        if not outcome.error:
            outcome.error = (
                f"target {bank_id!r} is not a verified isolated target; "
                "refusing to write (ADR-020)"
            )
    return _to_result(outcome)


def integration_implementations() -> Dict[str, Any]:
    """Return trusted agent integration and E2E handlers."""
    return {
        "agent.validate_connection.v1": _handle_validate_agent_connection,
        "memory.e2e.v1": _handle_memory_e2e,
    }


def _to_result(outcome: Any) -> UseCaseResult:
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
    "build_e2e_plan",
    "integration_implementations",
]
