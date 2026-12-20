"""Environment and provider use cases.

These are the read-only inspections: they look at the deployment and at
the provider and report what they found, in the four-value vocabulary.

None of them changes anything, so they all run in
:attr:`~memassure.core.domain.operation.ExecutionMode.READ_ONLY` and none
of them needs an authorization grant (NEG-004: a read-only command must
not fail because no mode flag was passed).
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


def inspect_environment(
    context: UseCaseContext,
    *,
    check_llm: bool = False,
) -> UseCaseResult:
    """Inspect the provider deployment's environment.

    Args:
        context: the use-case collaborators.
        check_llm: also run a real LLM inference probe. The container
            healthcheck does not exercise inference, so a stack can report
            healthy while every retain call fails.

    Returns:
        The result of the inspection.
    """
    provider = context.provider

    def body(_op: Any) -> Dict[str, Any]:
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
                    k: v for k, v in vars(provider.capabilities).items()
                },
            },
        }

    outcome = context.executor.run(
        operation_type=ENVIRONMENT_INSPECT,
        mode=ExecutionMode.READ_ONLY,
        target=provider.provider_id,
        body=body,
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        evidence_type="environment",
        subject="deployment environment",
    )
    return _to_result(outcome)


def inspect_provider(
    context: UseCaseContext,
    *,
    check_llm: bool = False,
) -> UseCaseResult:
    """Inspect the provider's identity, health and configuration.

    This is the *state* question: what is this provider, is it up, how is
    it configured. It does not attempt to explain a failure -- that is
    :func:`diagnose_provider`, and keeping them separate is what MA-006
    asked for.
    """
    provider = context.provider

    def body(_op: Any) -> Dict[str, Any]:
        identity = provider.identity()
        health = provider.health(check_llm=check_llm)
        configuration = provider.configuration()

        checks: List[Dict[str, Any]] = [
            check(
                "provider.identity",
                CheckResult.PASS if identity.get("status") != "unreachable" else CheckResult.FAIL,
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

    outcome = context.executor.run(
        operation_type=PROVIDER_INSPECT,
        mode=ExecutionMode.READ_ONLY,
        target=provider.provider_id,
        body=body,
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
    """Explain a provider failure.

    Args:
        context: the use-case collaborators.
        status_code: the HTTP status that was observed, when there was
            one. Supplying it makes the diagnosis specific.
        body_text: the response body, already redacted by the caller.

    Returns:
        The result of the diagnosis.
    """
    provider = context.provider

    def body(_op: Any) -> Dict[str, Any]:
        if status_code is not None:
            # Classify the observed failure through the Port, so the
            # taxonomy stays on the provider side of the boundary.
            try:
                items = context.operations.diagnose_status(status_code, body_text)
            except Exception as exc:  # noqa: BLE001 - adapter boundary
                return {
                    "checks": [
                        check("provider.diagnose", CheckResult.FAIL, str(exc))
                    ],
                    "summary": {},
                }
            checks = [
                check(
                    f"provider.error.{item.get('category', 'UNKNOWN')}",
                    CheckResult.FAIL
                    if item.get("category")
                    in {"AUTHENTICATION", "TLS", "MODEL_NOT_FOUND"}
                    else CheckResult.WARN,
                    item.get("summary", ""),
                    remediation=item.get("remediation", ""),
                    retryable=item.get("retryable", False),
                )
                for item in items
            ]
            return {"checks": checks, "summary": {"status_code": status_code}}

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

    outcome = context.executor.run(
        operation_type=PROVIDER_DIAGNOSE,
        mode=ExecutionMode.READ_ONLY,
        target=provider.provider_id,
        body=body,
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        evidence_type="provider",
        subject="provider diagnostics",
    )
    return _to_result(outcome)


def inspect_memory_banks(context: UseCaseContext) -> UseCaseResult:
    """List the provider's memory banks."""
    provider = context.provider

    def body(_op: Any) -> Dict[str, Any]:
        banks = provider.list_banks()
        return {
            "checks": [
                check(
                    "provider.banks",
                    CheckResult.PASS,
                    f"{len(banks)} bank(s)",
                )
            ],
            "summary": {"banks": [b.to_dict() for b in banks]},
        }

    outcome = context.executor.run(
        operation_type=PROVIDER_BANKS_INSPECT,
        mode=ExecutionMode.READ_ONLY,
        target=provider.provider_id,
        body=body,
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        evidence_type="provider",
        subject="memory banks",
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
    "inspect_environment",
    "inspect_provider",
    "diagnose_provider",
    "inspect_memory_banks",
]
