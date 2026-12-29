"""Controlled shared-memory use cases backed by Namespace isolation.

All business memory operations (recall, retain, update) resolve a logical
namespace (``personal:*``, ``project:*``, ``agent:*``) through
:func:`~limu.core.execution.guards.namespace_guard` inside the Executor.
Handlers exclusively use ``operation.metadata["resolved_bank_id"]`` written by
the guard and never accept raw bank names from callers.
"""

from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional

from limu.core.application import UseCaseContext, UseCaseResult, check
from limu.core.contracts.operation_types import (
    MEMORY_RECALL,
    MEMORY_RETAIN,
    MEMORY_UPDATE,
)
from limu.core.domain.check import CheckResult
from limu.core.domain.operation import ExecutionMode

MEMORY_RETAIN_SCOPE = ("memory.write",)
MEMORY_UPDATE_SCOPE = ("memory.write",)


def build_memory_retain_plan(
    namespace: str,
    content: str,
    *,
    context: str = "general",
    tags: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Return deterministic authorization-bound retain intent."""
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    return {
        "operation": MEMORY_RETAIN,
        "namespace": namespace,
        "content_sha256": digest,
        "context": context,
        "tags": list(tags or []),
    }


def build_memory_update_plan(
    namespace: str,
    memory_id: str,
    *,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    """Return deterministic authorization-bound update intent."""
    return {
        "operation": MEMORY_UPDATE,
        "namespace": namespace,
        "memory_id": memory_id,
        "payload": dict(payload),
    }


def _resolved_bank_id(operation: Any) -> str:
    bank_id = str(operation.metadata.get("resolved_bank_id", "")).strip()
    if not bank_id:
        raise RuntimeError(
            "resolved_bank_id missing from operation metadata; "
            "refusing unguarded memory operation"
        )
    return bank_id


def _namespace_check(operation: Any, namespace: str, bank_id: str) -> Dict[str, Any]:
    decision = operation.metadata.get("namespace_decision") or {}
    principal_id = decision.get("principal_id", operation.requested_by)
    return check(
        "memory.namespace",
        CheckResult.PASS,
        f"namespace={namespace} bank_id={bank_id} principal={principal_id}",
    )


def _handle_memory_recall(
    operation: Any, args: Dict[str, Any], runtime: Any
) -> Dict[str, Any]:
    bank_id = _resolved_bank_id(operation)
    namespace = str(args["namespace"])
    query = str(args["query"])
    budget = str(args.get("budget") or "mid")

    response = runtime.operations.recall_memory(
        bank_id=bank_id,
        query=query,
        budget=budget,
    )
    items = (
        list(response.get("results", []))
        if isinstance(response, dict)
        else []
    )
    return {
        "checks": [
            _namespace_check(operation, namespace, bank_id),
            check(
                "memory.recall",
                CheckResult.PASS,
                f"recalled {len(items)} item(s) from {bank_id}",
            ),
        ],
        "summary": {
            "namespace": namespace,
            "bank_id": bank_id,
            "query": query,
            "budget": budget,
            "results": items,
            "response": response,
        },
    }


def _handle_memory_retain(
    operation: Any, args: Dict[str, Any], runtime: Any
) -> Dict[str, Any]:
    bank_id = _resolved_bank_id(operation)
    namespace = str(args["namespace"])
    content = str(args["content"])
    memory_context = str(args.get("context") or "general")
    tags = list(args.get("tags") or []) or None
    async_write = bool(args.get("async", False))

    retain_kwargs: Dict[str, Any] = {
        "bank_id": bank_id,
        "content": content,
        "context": memory_context,
        "tags": tags,
    }
    if async_write:
        retain_kwargs["async_write"] = True
    response = runtime.operations.retain_memory(**retain_kwargs)
    return {
        "checks": [
            _namespace_check(operation, namespace, bank_id),
            check(
                "memory.retain",
                CheckResult.PASS,
                f"retained memory in {bank_id}",
            ),
        ],
        "summary": {
            "namespace": namespace,
            "bank_id": bank_id,
            "context": memory_context,
            "tags": tags or [],
            "response": response,
        },
    }


def _handle_memory_update(
    operation: Any, args: Dict[str, Any], runtime: Any
) -> Dict[str, Any]:
    bank_id = _resolved_bank_id(operation)
    namespace = str(args["namespace"])
    memory_id = str(args["memory_id"])
    payload = dict(args.get("payload") or {})

    response = runtime.operations.update_memory(
        bank_id=bank_id,
        memory_id=memory_id,
        payload=payload,
    )
    return {
        "checks": [
            _namespace_check(operation, namespace, bank_id),
            check(
                "memory.update",
                CheckResult.PASS,
                f"updated memory {memory_id} in {bank_id}",
            ),
        ],
        "summary": {
            "namespace": namespace,
            "bank_id": bank_id,
            "memory_id": memory_id,
            "payload": payload,
            "response": response,
        },
    }


def recall_memory(
    context: UseCaseContext,
    *,
    namespace: str,
    query: str,
    budget: str = "mid",
) -> UseCaseResult:
    """Recall facts from an authorized logical namespace (read-only)."""
    outcome = context.executor.run(
        operation_type=MEMORY_RECALL,
        mode=ExecutionMode.READ_ONLY,
        target=namespace,
        implementation_args={
            "namespace": namespace,
            "query": query,
            "budget": budget,
        },
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        metadata={"namespace": namespace},
        evidence_type="execution",
        subject=f"recall {namespace}",
    )
    return _to_result(outcome)


def retain_memory(
    context: UseCaseContext,
    *,
    namespace: str,
    content: str,
    memory_context: str = "general",
    tags: Optional[List[str]] = None,
    async_write: bool = False,
    grant_id: Optional[str] = None,
    operation_id: Optional[str] = None,
) -> UseCaseResult:
    """Store one memory item in an authorized logical namespace (APPLY + grant)."""
    plan = build_memory_retain_plan(
        namespace,
        content,
        context=memory_context,
        tags=tags,
    )
    outcome = context.executor.run(
        operation_type=MEMORY_RETAIN,
        mode=ExecutionMode.APPLY,
        target=namespace,
        implementation_args={
            "namespace": namespace,
            "content": content,
            "context": memory_context,
            "tags": list(tags or []),
            "async": bool(async_write),
        },
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        operation_id=operation_id,
        plan=plan,
        scope=list(MEMORY_RETAIN_SCOPE),
        grant_id=grant_id,
        metadata={"namespace": namespace},
        preconditions=[
            "the caller holds write permission on the resolved namespace",
            "the operation holds a valid authorization grant bound to this plan",
        ],
        evidence_type="execution",
        subject=f"retain {namespace}",
    )
    return _to_result(outcome)


def update_memory(
    context: UseCaseContext,
    *,
    namespace: str,
    memory_id: str,
    payload: Optional[Dict[str, Any]] = None,
    state: Optional[str] = None,
    content: Optional[str] = None,
    grant_id: Optional[str] = None,
    operation_id: Optional[str] = None,
) -> UseCaseResult:
    """Update or invalidate one memory unit in an authorized namespace (APPLY + grant)."""
    merged_payload: Dict[str, Any] = dict(payload or {})
    if state is not None:
        merged_payload["state"] = state
    if content is not None:
        merged_payload["content"] = content

    plan = build_memory_update_plan(
        namespace,
        memory_id,
        payload=merged_payload,
    )
    outcome = context.executor.run(
        operation_type=MEMORY_UPDATE,
        mode=ExecutionMode.APPLY,
        target=namespace,
        implementation_args={
            "namespace": namespace,
            "memory_id": memory_id,
            "payload": merged_payload,
        },
        requested_by=context.requested_by,
        principal=context.trusted_principal(),
        operation_id=operation_id,
        plan=plan,
        scope=list(MEMORY_UPDATE_SCOPE),
        grant_id=grant_id,
        metadata={"namespace": namespace},
        preconditions=[
            "the caller holds write permission on the resolved namespace",
            "the operation holds a valid authorization grant bound to this plan",
        ],
        evidence_type="execution",
        subject=f"update {namespace} {memory_id}",
    )
    return _to_result(outcome)


def memory_implementations() -> Dict[str, Any]:
    """Return trusted shared-memory operation handlers."""
    return {
        "memory.recall.v1": _handle_memory_recall,
        "memory.retain.v1": _handle_memory_retain,
        "memory.update.v1": _handle_memory_update,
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
    "MEMORY_RETAIN_SCOPE",
    "MEMORY_UPDATE_SCOPE",
    "build_memory_retain_plan",
    "build_memory_update_plan",
    "memory_implementations",
    "recall_memory",
    "retain_memory",
    "update_memory",
]
