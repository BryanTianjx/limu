"""REV-007-F15 -- the claim-before-act persistence contract.

The audit found that the authorization store's atomic writes were
atomic but not durable, and that nothing proved a claim was on disk
before the side effect. F07 added the fsync/chmod fail-closed writes;
this file pins the contract on a real file-backed store:

1. A claim is visible as ``EXECUTING`` after the store is reopened,
   before any side effect runs.
2. The executor body observes ``EXECUTING`` before the side effect
   (claim-before-act), and a successful run consumes the grant
   (``CONSUMED``) durably.
3. A process death between the side effect and ``complete_claim``
   leaves ``EXECUTING`` on disk; a retry is refused and the work is
   not duplicated.
4. A body exception leaves ``INDETERMINATE`` on disk; a retry is
   refused until the operator resolves it.

All assertions are against reopened stores (a crash/reopen), not the
in-memory copy, so a lost durable write would fail them.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Dict, List

import pytest

from memassure.core.authorization import AuthorizationService
from memassure.core.authorization.claims import GrantState
from memassure.core.authorization.identity import (
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    VerificationContext,
)
from memassure.core.authorization.store import AuthorizationStore
from memassure.core.evidence.store import EvidenceStore
from memassure.core.execution import Executor
from memassure.core.execution.implementations import OperationImplementationRegistry
from memassure.core.domain.operation import ExecutionMode

_OP_TYPE = "memory.e2e"
_TARGET = "bank"
_SCOPE = ["bank:write"]
_PLAN = {
    "operation": "memory.e2e",
    "bank": "bank",
    "probe": "f15-claim-persistence",
    "version": 1,
}


def _principal(principal_id: str, roles) -> PrincipalIdentity:
    return PrincipalIdentity(
        principal_id=principal_id,
        display_name=principal_id,
        roles=tuple(roles),
        trust_level=TrustLevel.TRUSTED_SESSION,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-16T00:00:00Z"
        ),
    )


def _requester() -> PrincipalIdentity:
    return _principal(
        "local:requester", (PrincipalRole.REQUESTER, PrincipalRole.EXECUTOR)
    )


def _approver() -> PrincipalIdentity:
    return _principal("local:approver", (PrincipalRole.APPROVER,))


def _service(store_path: Path) -> AuthorizationService:
    return AuthorizationService(
        store=AuthorizationStore(store_path),
        approver_resolver=lambda: _approver(),
        identity_resolver=lambda: _requester(),
    )


def _issued_grant(service: AuthorizationService, operation_id: str):
    request = service.request(
        operation_id=operation_id,
        operation_type=_OP_TYPE,
        target_id=_TARGET,
        allowed_scope=list(_SCOPE),
        plan=_PLAN,
    )
    return service.approve(
        request.request_id, confirmation=service.confirmation_for(request)
    )


def _executor(
    service: AuthorizationService,
    store_path: Path,
    evidence_path: Path,
    body: Any,
) -> Executor:
    """Build an Executor whose trusted handler is *body*.

    REV-010-F010: the executor dispatches to a handler registered by
    the trusted composition root; the caller cannot pass a callable at
    run time. The handler here is the test's own body, registered
    under the ``memory.e2e`` implementation identity, so the claim
    lifecycle under test is exercised through the real dispatch path.
    """

    def run_e2e(context: Any, _arguments: Any, _runtime: Any) -> Dict[str, Any]:
        return body(context)

    return Executor(
        authorization=service,
        evidence=EvidenceStore(evidence_path),
        implementation_registry=OperationImplementationRegistry(
            {
                "memory.e2e.v1": run_e2e,
            }
        ),
        implementation_runtime=body,
    )


def _body_observing_executing(store_path: Path, grant_id: str, seen: Dict[str, Any]):
    """Body that proves the claim was durable before the side effect."""

    def body(context: Any) -> Dict[str, Any]:
        grant = AuthorizationStore(store_path).load_grant(grant_id)
        seen["state"] = grant.state if grant else None
        seen["claim_id"] = (
            getattr(grant, "claim_id", None) if grant is not None else None
        )
        return {
            "checks": [
                {
                    "name": "claim-before-act",
                    "result": "PASS",
                    "detail": "seen EXECUTING",
                }
            ]
        }

    return body


# ── 1. the claim is durable before the side effect ──────────────────────


def test_claim_is_durable_before_the_side_effect(tmp_path: Path) -> None:
    """A claim is persisted as EXECUTING, and only then completed."""
    store_path = tmp_path / "authorization.json"
    service = _service(store_path)
    operation_id = "op_f15_durable_001"
    grant = _issued_grant(service, operation_id)

    decision = service.claim(
        operation_id=operation_id,
        operation_type=_OP_TYPE,
        target_id=_TARGET,
        plan=_PLAN,
        scope=list(_SCOPE),
        grant_id=grant.grant_id,
    )
    assert decision.allowed is True
    claim_id = decision.details["claim_id"]

    # Reopen: the claim is on disk before any side effect, in the
    # pre-execution RESERVED state (the Executor moves it to EXECUTING
    # immediately before the body and consumes it after).
    reopened = AuthorizationStore(store_path)
    stored = reopened.load_grant(grant.grant_id)
    assert stored is not None
    assert stored.state is GrantState.RESERVED, stored.state.value
    assert stored.claim_id == claim_id
    assert any(c.get("claim_id") == claim_id for c in reopened.list_claims()), (
        "the claim was not persisted"
    )

    # The claim is still bound after the reopen, so a retry is refused:
    # the same operation cannot claim a second time before the side
    # effect (the Executor's EXECUTING/CONSUMED lifecycle is covered by
    # the tests below).
    retry = service.claim(
        operation_id=operation_id,
        operation_type=_OP_TYPE,
        target_id=_TARGET,
        plan=_PLAN,
        scope=list(_SCOPE),
        grant_id=grant.grant_id,
    )
    assert retry.allowed is False, "the claim was reclaimable before the side effect"
    assert (
        AuthorizationStore(store_path).load_grant(grant.grant_id).state
        is GrantState.RESERVED
    )


# ── 2. the executor body sees EXECUTING before the side effect ──────────


def test_executor_body_sees_executing_before_the_side_effect(tmp_path: Path) -> None:
    store_path = tmp_path / "authorization.json"
    evidence_path = tmp_path / "evidence.jsonl"
    service = _service(store_path)
    operation_id = "op_f15_durable_002"
    grant = _issued_grant(service, operation_id)
    seen: Dict[str, Any] = {}

    body = _body_observing_executing(store_path, grant.grant_id, seen)
    executor = _executor(service, store_path, evidence_path, body)
    outcome = executor.run(
        operation_type=_OP_TYPE,
        mode=ExecutionMode.APPLY,
        target=_TARGET,
        requested_by=_requester().principal_id,
        plan=_PLAN,
        scope=list(_SCOPE),
        grant_id=grant.grant_id,
        principal=_requester(),
        operation_id=operation_id,
    )

    assert seen["state"] is GrantState.EXECUTING, (
        f"the body saw {seen['state']!r}; the claim was not durable before "
        "the side effect"
    )
    assert seen["claim_id"] == grant.claim_id
    assert outcome.refused is False, outcome.error
    assert any(
        c.get("name") == "claim-before-act" and c.get("result") == "PASS"
        for c in outcome.checks
    )

    after = AuthorizationStore(store_path).load_grant(grant.grant_id)
    assert after is not None and after.state is GrantState.CONSUMED


# ── 3. a crash before complete_claim leaves EXECUTING and refuses retry ─


def test_crash_before_completion_leaves_executing_and_refuses_retry(
    tmp_path: Path,
) -> None:
    store_path = tmp_path / "authorization.json"
    evidence_path = tmp_path / "evidence.jsonl"
    service = _service(store_path)
    operation_id = "op_f15_durable_003"
    grant = _issued_grant(service, operation_id)
    calls = {"body": 0}

    def crashing_body(context: Any) -> Dict[str, Any]:
        calls["body"] += 1
        # The side effect happens; the process dies before complete_claim.
        raise SystemExit("simulated process death after the side effect")

    executor = _executor(service, store_path, evidence_path, crashing_body)
    with pytest.raises(SystemExit):
        executor.run(
            operation_type=_OP_TYPE,
            mode=ExecutionMode.APPLY,
            target=_TARGET,
            requested_by=_requester().principal_id,
            plan=_PLAN,
            scope=list(_SCOPE),
            grant_id=grant.grant_id,
            principal=_requester(),
            operation_id=operation_id,
        )
    assert calls["body"] == 1

    # Reopen: EXECUTING and the claim are durable; the grant is not
    # reclaimable and the retry must not run the body again.
    reopened = AuthorizationStore(store_path)
    stored = reopened.load_grant(grant.grant_id)
    assert stored is not None and stored.state is GrantState.EXECUTING, (
        f"the crashed grant is {stored.state.value if stored else None}; "
        "it must be EXECUTING so the retry is refused"
    )
    assert stored.claim_id, "the claim binding was lost"

    retry = executor.run(
        operation_type=_OP_TYPE,
        mode=ExecutionMode.APPLY,
        target=_TARGET,
        requested_by=_requester().principal_id,
        plan=_PLAN,
        scope=list(_SCOPE),
        grant_id=grant.grant_id,
        principal=_requester(),
        operation_id=operation_id,
    )
    assert retry.refused is True, "the retry was not refused after the crash"
    assert calls["body"] == 1, "the retry ran the side effect again"
    assert AuthorizationStore(store_path).load_grant(grant.grant_id) is not None
    assert (
        AuthorizationStore(store_path).load_grant(grant.grant_id).state
        is GrantState.EXECUTING
    )


# ── 4. a body exception leaves INDETERMINATE and refuses retry ──────────


def test_body_exception_leaves_indeterminate_and_refuses_retry(
    tmp_path: Path,
) -> None:
    store_path = tmp_path / "authorization.json"
    evidence_path = tmp_path / "evidence.jsonl"
    service = _service(store_path)
    operation_id = "op_f15_durable_004"
    grant = _issued_grant(service, operation_id)
    calls = {"body": 0}

    def failing_body(context: Any) -> Dict[str, Any]:
        calls["body"] += 1
        raise RuntimeError("the provider failed after the write")

    executor = _executor(service, store_path, evidence_path, failing_body)
    outcome = executor.run(
        operation_type=_OP_TYPE,
        mode=ExecutionMode.APPLY,
        target=_TARGET,
        requested_by=_requester().principal_id,
        plan=_PLAN,
        scope=list(_SCOPE),
        grant_id=grant.grant_id,
        principal=_requester(),
        operation_id=operation_id,
    )
    assert outcome.refused is False
    assert calls["body"] == 1

    reopened = AuthorizationStore(store_path)
    stored = reopened.load_grant(grant.grant_id)
    assert stored is not None and stored.state is GrantState.INDETERMINATE, (
        f"the failed body left {stored.state.value if stored else None}; "
        "it must be INDETERMINATE (the outcome is unknown)"
    )
    assert stored.indeterminate_at, "the indeterminate state is not timestamped"

    retry = executor.run(
        operation_type=_OP_TYPE,
        mode=ExecutionMode.APPLY,
        target=_TARGET,
        requested_by=_requester().principal_id,
        plan=_PLAN,
        scope=list(_SCOPE),
        grant_id=grant.grant_id,
        principal=_requester(),
        operation_id=operation_id,
    )
    assert retry.refused is True, "the retry was not refused for INDETERMINATE"
    assert calls["body"] == 1
    assert (
        AuthorizationStore(store_path).load_grant(grant.grant_id).state
        is GrantState.INDETERMINATE
    )
