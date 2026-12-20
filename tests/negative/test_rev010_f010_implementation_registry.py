"""REV-010 F010 -- trusted operation implementation identities."""

import pytest

from memassure.core.application.implementations import application_implementations
from memassure.core.contracts.operation_types import KNOWN_OPERATION_TYPES
from memassure.core.execution.operations import (
    DEFAULT_IMPLEMENTATION_IDS,
    OperationRegistry,
    default_operation_registry,
)


def test_every_known_operation_has_a_unique_trusted_implementation_id():
    registry = default_operation_registry()

    assert set(DEFAULT_IMPLEMENTATION_IDS) == set(KNOWN_OPERATION_TYPES)
    ids = [registry.implementation_id(name) for name in KNOWN_OPERATION_TYPES]
    assert len(ids) == len(set(ids))


def test_application_composition_registers_every_known_implementation():
    implementations = application_implementations()

    assert set(implementations) == set(DEFAULT_IMPLEMENTATION_IDS.values())


def test_operation_spec_carries_its_trusted_implementation_identity():
    registry = default_operation_registry()

    for operation_type in KNOWN_OPERATION_TYPES:
        spec = registry.spec(operation_type)
        assert spec.implementation_id == registry.implementation_id(operation_type)


def test_unregistered_operation_has_no_implementation_and_fails_closed():
    registry = OperationRegistry()

    with pytest.raises(ValueError, match="no trusted implementation"):
        registry.implementation_id("unregistered.operation")


def test_implementation_identity_is_not_derived_from_operation_type():
    registry = default_operation_registry()

    assert (
        registry.implementation_id("provider.deploy.plan") == "provider.deploy.plan.v1"
    )
    assert registry.implementation_id("provider.deploy") == "provider.deploy.apply.v1"
    assert registry.implementation_id(
        "provider.deploy.plan"
    ) != registry.implementation_id("provider.deploy")
