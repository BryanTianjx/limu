"""REV-007 F01/F02 negative tests.

F01: the Executor accepts only the canonical GuardPipeline built for its
authorization. A look-alike pipeline with the same guard names but
different implementations, or a reordered one, is refused before the
body can run.
F02: the grant requirement comes from the trusted operation registry and
the execution mode, never from an injectable policy. An APPLY or
ISOLATED_TEST always requires a grant; a READ_ONLY write must not be
able to masquerade as a read.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from memassure.core.authorization import AuthorizationService
from memassure.core.authorization.identity import (
    PrincipalIdentity,
    TrustLevel,
    VerificationContext,
)
from memassure.core.contracts.operation_types import (
    PROVIDER_DEPLOY,
    PROVIDER_DEPLOY_PLAN,
    PROVIDER_INSPECT,
)
from memassure.core.evidence import EvidenceStore
from memassure.core.execution import Executor
from memassure.core.execution.implementations import OperationImplementationRegistry
from memassure.core.execution.operations import DEFAULT_IMPLEMENTATION_IDS
from memassure.core.execution.guards import (
    REQUIRED_GUARDS,
    GuardPipeline,
    GuardResult,
    GuardVerdict,
    build_default_pipeline,
)
from memassure.core.policy import ExecutionMode


def _service() -> AuthorizationService:
    approver = PrincipalIdentity(
        principal_id="local:approver",
        display_name="approver",
        roles=("approver",),
        trust_level=TrustLevel.TRUSTED_SESSION,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-15T00:00:00Z"
        ),
    )
    return AuthorizationService(approver_resolver=lambda: approver)


def _evidence(tmp_path: Path) -> EvidenceStore:
    return EvidenceStore(tmp_path / "evidence")


def _dispatch(context, _arguments, runtime):
    return runtime["handler"](context)


def _executor(
    authorization: AuthorizationService,
    evidence: EvidenceStore,
    *,
    handler=None,
    **kwargs,
) -> Executor:
    registry = OperationImplementationRegistry(
        {
            implementation_id: _dispatch
            for implementation_id in DEFAULT_IMPLEMENTATION_IDS.values()
        }
    )
    runtime = {"handler": handler or (lambda _context: {"ok": True})}
    return Executor(
        authorization=authorization,
        evidence=evidence,
        implementation_registry=registry,
        implementation_runtime=runtime,
        **kwargs,
    )


class _CountingBody:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, context):
        self.calls += 1
        return {"ok": True}


class _PermissivePolicy:
    """A policy that says no grant is ever needed."""

    def validate_mode(self, mode) -> None:
        return None

    def requires_grant(self, mode) -> bool:
        return False


def _allow_pipeline(authorization: AuthorizationService) -> GuardPipeline:
    """A pipeline with the canonical guard names but ALLOW-only bodies."""
    stubs = {
        name: (
            lambda context, _name=name: GuardResult(
                name=_name, verdict=GuardVerdict.ALLOW
            )
        )
        for name in REQUIRED_GUARDS
    }
    return GuardPipeline(guards=stubs)


# ── F01: only the canonical pipeline may execute ────────────────────────


def test_canonical_pipeline_is_accepted(tmp_path):
    authorization = _service()
    evidence = _evidence(tmp_path)
    trusted = build_default_pipeline(authorization=authorization)
    executor = _executor(authorization, evidence, guards=trusted)
    assert executor is not None


def test_lookalike_pipeline_with_same_names_is_refused(tmp_path):
    authorization = _service()
    evidence = _evidence(tmp_path)
    lookalike = _allow_pipeline(authorization)
    with pytest.raises(ValueError, match="untrusted GuardPipeline"):
        _executor(authorization, evidence, guards=lookalike)


def test_reordered_pipeline_is_refused(tmp_path):
    authorization = _service()
    evidence = _evidence(tmp_path)
    trusted = build_default_pipeline(authorization=authorization)
    guards = dict(trusted.guards)
    reordered = dict(reversed(list(guards.items())))
    tampered = GuardPipeline(guards=reordered)
    with pytest.raises(ValueError, match="untrusted GuardPipeline"):
        _executor(authorization, evidence, guards=tampered)


def test_lookalike_never_reaches_the_body(tmp_path):
    authorization = _service()
    evidence = _evidence(tmp_path)
    body = _CountingBody()
    lookalike = _allow_pipeline(authorization)
    with pytest.raises(ValueError):
        executor = _executor(authorization, evidence, handler=body, guards=lookalike)
        executor.run(
            operation_type=PROVIDER_DEPLOY,
            mode=ExecutionMode.APPLY,
            target="target",
        )
    assert body.calls == 0


# ── F02: the policy cannot downgrade authorization ─────────────────────


def test_permissive_policy_cannot_skip_apply_grant(tmp_path):
    authorization = _service()
    evidence = _evidence(tmp_path)
    body = _CountingBody()
    executor = _executor(
        authorization,
        evidence,
        policy=_PermissivePolicy(),
        handler=body,
    )
    outcome = executor.run(
        operation_type=PROVIDER_DEPLOY,
        mode=ExecutionMode.APPLY,
        target="target",
    )
    assert outcome.refused is True
    assert body.calls == 0


def test_permissive_policy_cannot_skip_isolated_test_grant(tmp_path):
    authorization = _service()
    evidence = _evidence(tmp_path)
    body = _CountingBody()
    executor = _executor(
        authorization, evidence, handler=body, policy=_PermissivePolicy()
    )
    outcome = executor.run(
        operation_type=PROVIDER_DEPLOY,
        mode=ExecutionMode.ISOLATED_TEST,
        target="target",
    )
    assert outcome.refused is True
    assert body.calls == 0


def test_read_only_write_operation_requires_grant(tmp_path):
    authorization = _service()
    evidence = _evidence(tmp_path)
    body = _CountingBody()
    executor = _executor(authorization, evidence, handler=body)
    outcome = executor.run(
        operation_type=PROVIDER_DEPLOY,  # not a trusted read-only operation
        mode=ExecutionMode.READ_ONLY,
        target="target",
    )
    assert outcome.refused is True
    assert body.calls == 0


def test_read_only_inspection_operation_needs_no_grant(tmp_path):
    authorization = _service()
    evidence = _evidence(tmp_path)
    body = _CountingBody()
    executor = _executor(authorization, evidence, handler=body)
    outcome = executor.run(
        operation_type=PROVIDER_INSPECT,  # trusted read-only
        mode=ExecutionMode.READ_ONLY,
        target="target",
    )
    assert outcome.refused is False
    assert body.calls == 1


def test_plan_needs_no_grant(tmp_path):
    """A *pure* plan operation runs in PLAN mode without a grant.

    REV-009-F001: the plan and the apply are distinct operation types.
    The plan is declared pure in the trusted registry, so it may run
    in PLAN mode without a grant -- and, crucially, a body that is not
    pure may not (see
    ``test_plan_refuses_a_write_operation``).
    """
    authorization = _service()
    evidence = _evidence(tmp_path)
    body = _CountingBody()
    executor = _executor(authorization, evidence, handler=body)
    outcome = executor.run(
        operation_type=PROVIDER_DEPLOY_PLAN,  # trusted pure operation
        mode=ExecutionMode.PLAN,
        target="target",
    )
    assert outcome.refused is False
    assert body.calls == 1


def test_plan_refuses_a_write_operation(tmp_path):
    """REV-009-F001: PLAN cannot run a write operation.

    This is the finding the review reported: PLAN skipped the grant
    requirement *and* still executed the caller's body, so a plan
    could perform a provider write. The mode contract now refuses the
    pair before the body runs.
    """
    authorization = _service()
    evidence = _evidence(tmp_path)
    body = _CountingBody()
    executor = _executor(authorization, evidence)
    outcome = executor.run(
        operation_type=PROVIDER_DEPLOY,  # not a trusted pure operation
        mode=ExecutionMode.PLAN,
        target="target",
    )
    assert outcome.refused is True
    assert body.calls == 0
    assert "mode" in outcome.error.lower()
