"""Negative and contract tests for the trusted F010 implementation registry."""

from __future__ import annotations

from types import MappingProxyType

import pytest

from memassure.core.execution.implementations import (
    OperationImplementationRegistry,
)


def _handler(_context, arguments):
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
    replacement = lambda _context, _arguments: {"summary": {"replaced": True}}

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
