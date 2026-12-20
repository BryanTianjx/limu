"""Environment and provider use cases.

Executable operation handlers are module-owned trusted implementations. Public
use cases submit only structured business arguments to Executor.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from memassure.core.application import UseCaseContext, UseCaseResult, check
from memassure.core.contracts.operation_types import (
    ENVIRONMENT_INSPECT,
    PROVIDER_BANKS_INSPECT,
    PROVIDER_DIAGNOSE,
    PROVIDER_INSPECT,
)
from memassure.core.domain.check import CheckResult
from memassure.core.domain.operation import ExecutionMode


def _handle_inspect_environment(
    _op: Any, args: Dict[str, Any], runtime: Any
) -> Dict[str, Any]:
    provider = runtime.provider
    check_llm = bool(args.get("check_llm", False))
    health = provider.health(check_llm=check_llm)
    checks: List[Dict[str, Any]] = [
        check("provider.health", health.result, health.detail)
    ]
    for item in health.checks:
        checks.append(
            check(
                f"provider.{item.get('name', 'check')}",
                CheckResult.coerce(item.get("result", "NOT_CHECKED")),
                item.get("detail", ""),
                **(item.get("evidence") or {}),
            )
        )
    identity = provider.identity()
    return {
        "checks": checks,
        "summary": {
            "provider_id": provider.provider_id,
            "identity": identity,
            "capabilities": {
                key: value for key, value in vars(provider.capabilities).items()
            },
        },
    }


def _handle_inspect_provider(
    _op: Any, args: Dict[str, Any], runtime: Any
) -> Dict[str, Any]:
    provider = runtime.provider
    identity = provider.identity()
    health = provider.health(check_llm=bool(args.get("check_llm", False)))
    configuration = provider.configuration()
    checks = [
        check(
            "provider.identity",
            CheckResult.PASS
            if identity.get("status") != "unreachable"
            else CheckResult.FAIL,
            f"provider_id={identity.get('provider_id', '')} "
            f"version={identity.get('api_version', 'unknown')}",
        ),
        check("provider.health", health.result, health.detail),
    ]
    return {
        "checks": checks,
        "summary": {
            "identity": identity,
            "configuration": configuration,
            "capabilities": vars(provider.capabilities),
        },
    }


def _handle_diagnose_provider(
    _op: Any, args: Dict[str, Any], runtime: Any
) -> Dict[str, Any]:
    provider = runtime.provider
    status_code = args.get("status_code")
    body_text = str(args.get("body_text", ""))
    if status_code is not None:
        try:
            items = runtime.operations.diagnose_status(int(status_code), body_text)
        except Exception as exc:  # noqa: BLE001 - adapter boundary
            return {
                "checks": [check("provider.diagnose", CheckResult.FAIL, str(exc))],
                "summary": {},
            }
        checks = [
            check(
                f"provider.error.{item.get('category', 'UNKNOWN')}",
                CheckResult.FAIL
                if item.get("category") in {"AUTHENTICATION", "TLS", "MODEL_NOT_FOUND"}
                else CheckResult.WARN,
                item.get("summary", ""),
                remediation=item.get("remediation", ""),
                retryable=item.get("retryable", False),
            )
            for item in items
        ]
        return {"checks": checks, "summary": {"status_code": int(status_code)}}

    health = provider.diagnose()
    checks = [
        check(
            f"provider.{item.get('name', 'diagnostic')}",
            CheckResult.coerce(item.get("result", "NOT_CHECKED")),
            item.get("detail", ""),
        )
        for item in health.checks
    ]
    return {"checks": checks, "summary": {"diagnostics": health.to_dict()}}


def _handle_inspect_memory_banks(
    _op: Any, _args: Dict[str, Any], runtime: Any
) -> Dict[str, Any]:
    banks = runtime.provider.list_banks()
    return {
        "checks": [check("provider.banks", CheckResult.PASS, f"{len(banks)} bank(s)")],
        "summary": {"banks": [bank.to_dict() for bank in banks]},
    }


def inspect_environment(
    context: UseCaseContext, *, check_llm: bool = False
) -> UseCaseResult:
    """Inspect provider deployment health and environment."""
    provider = context.provider
    outcome = context.executor.run(
        operation_type=ENVIRONMENT_INSPECT,
        mode=ExecutionMode.READ_ONLY,
        target=provider.provider_id,
        implementation_args={"check_llm": check_llm},
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        evidence_type="environment",
        subject="deployment environment",
    )
    return _to_result(outcome)


def inspect_provider(
    context: UseCaseContext, *, check_llm: bool = False
) -> UseCaseResult:
    """Inspect provider identity, health and configuration."""
    provider = context.provider
    outcome = context.executor.run(
        operation_type=PROVIDER_INSPECT,
        mode=ExecutionMode.READ_ONLY,
        target=provider.provider_id,
        implementation_args={"check_llm": check_llm},
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        evidence_type="provider",
        subject="provider inspection",
    )
    return _to_result(outcome)


def diagnose_provider(
    context: UseCaseContext,
    *,
    status_code: Optional[int] = None,
    body_text: str = "",
) -> UseCaseResult:
    """Explain a provider failure using the provider's diagnostic port."""
    provider = context.provider
    outcome = context.executor.run(
        operation_type=PROVIDER_DIAGNOSE,
        mode=ExecutionMode.READ_ONLY,
        target=provider.provider_id,
        implementation_args={"status_code": status_code, "body_text": body_text},
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        evidence_type="provider",
        subject="provider diagnostics",
    )
    return _to_result(outcome)


def inspect_memory_banks(context: UseCaseContext) -> UseCaseResult:
    """List the provider's memory banks."""
    provider = context.provider
    outcome = context.executor.run(
        operation_type=PROVIDER_BANKS_INSPECT,
        mode=ExecutionMode.READ_ONLY,
        target=provider.provider_id,
        implementation_args={},
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        evidence_type="provider",
        subject="memory banks",
    )
    return _to_result(outcome)


def _handle_test_read(_op: Any, args: Dict[str, Any], _runtime: Any) -> Dict[str, Any]:
    """Minimal pure/read handler for the core's explicit test operation."""
    return {
        "checks": [check("test.read", CheckResult.PASS, "test read handler executed")],
        "summary": dict(args),
    }


def provider_implementations() -> Dict[str, Any]:
    """Return the fixed provider handler mapping for trusted composition."""
    return {
        "environment.inspect.v1": _handle_inspect_environment,
        "provider.inspect.v1": _handle_inspect_provider,
        "provider.diagnose.v1": _handle_diagnose_provider,
        "provider.banks.inspect.v1": _handle_inspect_memory_banks,
        "test.read.v1": _handle_test_read,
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
    "inspect_environment",
    "inspect_provider",
    "diagnose_provider",
    "inspect_memory_banks",
    "provider_implementations",
]
