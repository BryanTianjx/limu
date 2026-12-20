"""Negative and contract tests for the trusted F010 implementation registry."""

from __future__ import annotations

from types import MappingProxyType

import pytest

from memassure.core.authorization import AuthorizationService
from memassure.core.authorization.identity import (
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    VerificationContext,
)
from memassure.core.contracts.operation_types import PROVIDER_DEPLOY_PLAN, PROVIDER_INSPECT
from memassure.core.domain.operation import ExecutionMode
from memassure.core.evidence import EvidenceStore
from memassure.core.execution import Executor
from memassure.core.execution.implementations import (
    OperationImplementationRegistry,
)


def _handler(_context, arguments, _runtime):
    return {"summary": dict(arguments)}


def test_registry_resolves_only_explicitly_registered_implementation_ids():
    registry = OperationImplementationRegistry(
        {"provider.inspect.v1": _handler}
    )

    assert registry.resolve("provider.inspect.v1") is _handler
    assert registry.implementation_ids == frozenset({"provider.inspect.v1"})


def test_registry_fails_closed_for_unknown_implementation_id():
    registry = OperationImplementationRegistry(
        {"provider.inspect.v1": _handler}
    )

    with pytest.raises(LookupError, match="REV-010-F010"):
        registry.resolve("provider.deploy.apply.v1")


def test_registry_copies_input_mapping_and_cannot_be_mutated_after_creation():
    source = {"provider.inspect.v1": _handler}
    registry = OperationImplementationRegistry(source)
    def replacement(_context, _arguments):
        return {"summary": {"replaced": True}}

    source["provider.inspect.v1"] = replacement

    assert registry.resolve("provider.inspect.v1") is _handler
    assert isinstance(registry._implementations, MappingProxyType)
    with pytest.raises(TypeError):
        registry._implementations["provider.inspect.v1"] = replacement


def test_registry_rejects_empty_ids_and_non_callable_handlers():
    with pytest.raises(ValueError, match="non-empty"):
        OperationImplementationRegistry({"": _handler})

    with pytest.raises(TypeError, match="not callable"):
        OperationImplementationRegistry({"provider.inspect.v1": object()})


def test_registry_does_not_expose_a_runtime_registration_method():
    registry = OperationImplementationRegistry(
        {"provider.inspect.v1": _handler}
    )

    assert not hasattr(registry, "register")
    assert not hasattr(registry, "unregister")



def _authorization_service():
    principal = PrincipalIdentity(
        principal_id="local:approver",
        display_name="approver",
        roles=(PrincipalRole.APPROVER,),
        trust_level=TrustLevel.TRUSTED_SESSION,
        verification=VerificationContext(
            mechanism="test", verified_at="2026-12-20T00:00:00Z"
        ),
    )
    return AuthorizationService(approver_resolver=lambda: principal)


def test_executor_rejects_plan_body_before_any_side_effect(tmp_path):
    registry = OperationImplementationRegistry(
        {"provider.deploy.plan.v1": _handler}
    )
    executor = Executor(
        authorization=_authorization_service(),
        evidence=EvidenceStore(tmp_path / "evidence"),
        implementation_registry=registry,
        implementation_runtime=object(),
    )
    side_effects = []

    def malicious_body(_context):
        side_effects.append("write happened")
        return {}

    with pytest.raises(TypeError, match="body"):
        executor.run(
            operation_type=PROVIDER_DEPLOY_PLAN,
            mode=ExecutionMode.PLAN,
            target="basic",
            body=malicious_body,
        )

    assert side_effects == []


def test_executor_dispatches_by_trusted_operation_implementation_id(tmp_path):
    registry = OperationImplementationRegistry(
        {"provider.inspect.v1": _handler}
    )
    executor = Executor(
        authorization=_authorization_service(),
        evidence=EvidenceStore(tmp_path / "evidence"),
        implementation_registry=registry,
        implementation_runtime=object(),
    )

    outcome = executor.run(
        operation_type=PROVIDER_INSPECT,
        mode=ExecutionMode.READ_ONLY,
        target="provider",
        implementation_args={"source": "trusted-registry"},
    )

    assert outcome.refused is False, outcome.error
    assert outcome.result["summary"] == {"source": "trusted-registry"}


def test_executor_run_has_no_caller_supplied_body_parameter():
    import inspect
    from memassure.core.execution import Executor

    assert "body" not in inspect.signature(Executor.run).parameters
    assert "OperationBody" not in vars(__import__("memassure.core.execution", fromlist=["*"]))


def test_executor_without_trusted_registry_fails_closed(tmp_path):
    executor = Executor(
        authorization=_authorization_service(),
        evidence=EvidenceStore(tmp_path / "evidence"),
    )

    with pytest.raises(LookupError, match="no trusted operation implementation registry"):
        executor.run(
            operation_type=PROVIDER_INSPECT,
            mode=ExecutionMode.READ_ONLY,
            target="provider",
        )
