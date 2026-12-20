"""Trusted operation implementation registry (REV-010-F010).

The registry is constructed by a trusted composition root and exposes no
mutation API. Callers select an operation type; they never supply executable
code. The OperationRegistry remains the authority for mapping an operation
type to an implementation ID.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any, Dict

from memassure.core.domain.operation import OperationContext

OperationHandler = Callable[[OperationContext, Mapping[str, Any], Any], Dict[str, Any]]


class OperationImplementationRegistry:
    """Immutable mapping from trusted implementation IDs to handlers.

    Handlers are supplied only during trusted application composition and receive
    a separate trusted runtime dependency from Executor. Caller arguments never
    carry providers, factories, or other executable collaborators. The registry copies the input mapping and wraps the copy in a read-only view,
    so later mutations to the caller's dictionary cannot replace an
    implementation after Executor construction.
    """

    def __init__(self, implementations: Mapping[str, OperationHandler]) -> None:
        if not isinstance(implementations, Mapping):
            raise TypeError("implementations must be a mapping")
        copied: Dict[str, OperationHandler] = {}
        for implementation_id, handler in implementations.items():
            if not isinstance(implementation_id, str) or not implementation_id.strip():
                raise ValueError("implementation IDs must be non-empty strings")
            if implementation_id in copied:
                raise ValueError(
                    f"duplicate operation implementation ID: {implementation_id!r}"
                )
            if not callable(handler):
                raise TypeError(
                    f"implementation {implementation_id!r} is not callable"
                )
            copied[implementation_id] = handler
        self._implementations = MappingProxyType(copied)

    def resolve(self, implementation_id: str) -> OperationHandler:
        """Resolve a registered handler; unknown IDs fail closed."""
        try:
            return self._implementations[implementation_id]
        except KeyError as exc:
            raise LookupError(
                f"unregistered operation implementation: {implementation_id!r} "
                "(REV-010-F010)"
            ) from exc

    @property
    def implementation_ids(self) -> frozenset[str]:
        """Return the immutable set of registered implementation IDs."""
        return frozenset(self._implementations)


__all__ = ["OperationHandler", "OperationImplementationRegistry"]
