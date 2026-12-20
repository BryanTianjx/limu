"""The memory-provider Port.

ADR-003: *Provider differences are expressed by the adapter; do not assume
all providers have the same Bank or memory model.*

So the Port is deliberately capability-driven rather than model-driven.
A provider declares what it can do (:class:`ProviderCapabilities`) and the
core asks before it assumes. When a provider lacks a capability -- for
example Hindsight cannot guarantee an isolated namespace -- the core must
degrade to a read-only pre-flight instead of pretending (ADR-020,
NEG-017).

The provider also owns its own diagnosis vocabulary: it returns
:class:`~memassure.core.domain.check.CheckResult` values so that the
four-value verdict reaches the CLI unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Protocol, runtime_checkable

from memassure.core.contracts.isolation import IsolationProof
from memassure.core.domain.check import CheckResult


@dataclass(frozen=True)
class ProviderCapabilities:
    """What a provider adapter says it can do.

    Every capability here is a *declaration*. SAD-001 §13 requires the
    declaration to be backed by an executable contract test, so an adapter
    that claims ``isolated_namespaces`` must pass the isolation contract
    test. Documenting a capability is not enough.
    """

    banks: bool = False
    """The provider has a first-class Bank-like container."""

    isolated_namespaces: bool = False
    """The provider can guarantee that writes land somewhere disposable."""

    synthetic_e2e: bool = False
    """The provider supports synthetic-data end-to-end validation."""

    backup: bool = False
    """The provider can produce a restorable backup."""

    isolated_restore: bool = False
    """The provider can restore into an isolated target."""

    diagnostics: bool = False
    """The provider can be asked why it is unhealthy."""


@dataclass
class ProviderHealth:
    """The provider's self-reported health, in the core's vocabulary."""

    result: CheckResult
    detail: str = ""
    checks: List[Dict[str, Any]] = field(default_factory=list)
    version: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "result": self.result.value,
            "detail": self.detail,
            "checks": list(self.checks),
            "version": self.version,
            "metadata": dict(self.metadata),
        }


@dataclass
class MemoryBank:
    """A provider-side memory container."""

    bank_id: str
    name: str = ""
    purpose: str = ""
    mission: str = ""
    tags: List[str] = field(default_factory=list)
    memory_units: int = 0
    managed_by_server: bool = True

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "bank_id": self.bank_id,
            "name": self.name,
            "purpose": self.purpose,
            "mission": self.mission,
            "tags": list(self.tags),
            "memory_units": self.memory_units,
            "managed_by_server": self.managed_by_server,
        }


@runtime_checkable
class ProviderPort(Protocol):
    """The seam every memory provider implements."""

    @property
    def provider_id(self) -> str:
        """Stable identifier, e.g. ``hindsight``."""
        ...

    @property
    def capabilities(self) -> ProviderCapabilities:
        """What this provider can do."""
        ...

    def identity(self) -> Dict[str, Any]:
        """Identity and version discovery (SAD-001 §6.2)."""
        ...

    def health(self, *, check_llm: bool = False) -> ProviderHealth:
        """Health inspection, optionally including a real inference probe."""
        ...

    def configuration(self) -> Dict[str, Any]:
        """Configuration inspection, already redacted by the adapter."""
        ...

    def list_banks(self) -> List[MemoryBank]:
        """List memory banks. Empty when the provider has no banks."""
        ...

    def isolation_proof(self, resource_id: str) -> IsolationProof:
        """Prove, or refuse to prove, that *resource_id* is isolated.

        The provider is the only thing that knows whether a resource is
        a disposable test bank or a customer's production data. The
        application layer never guesses from the resource's name
        (MEMASSURE-AUD-002 F03).

        A provider that cannot determine this returns a proof whose
        state is ``NOT_VERIFIABLE``. It must not return a permissive
        proof it cannot justify.
        """

    def diagnose(self) -> ProviderHealth:
        """Explain why the provider is unhealthy."""
        ...


__all__ = [
    "ProviderPort",
    "ProviderCapabilities",
    "ProviderHealth",
    "MemoryBank",
]
