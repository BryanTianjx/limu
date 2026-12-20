"""Trusted lazy runtime dependencies for operation implementations.

The composition root creates this object. Operation handlers receive it as a
separate trusted dependency; it is never accepted in caller-controlled
implementation arguments.
"""
from __future__ import annotations

from typing import Any, Callable, Optional


class ApplicationRuntime:
    """Lazily constructed provider and operations collaborators."""

    def __init__(
        self,
        *,
        provider_factory: Optional[Callable[[], Any]] = None,
        operations_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self._provider_factory = provider_factory
        self._operations_factory = operations_factory
        self._provider: Optional[Any] = None
        self._operations: Optional[Any] = None

    @property
    def provider(self) -> Any:
        if self._provider is None:
            if self._provider_factory is None:
                raise RuntimeError("no provider adapter is configured")
            self._provider = self._provider_factory()
        return self._provider

    @property
    def operations(self) -> Any:
        if self._operations is None:
            if self._operations_factory is None:
                raise RuntimeError("no provider operations are configured")
            self._operations = self._operations_factory()
        return self._operations


__all__ = ["ApplicationRuntime"]
