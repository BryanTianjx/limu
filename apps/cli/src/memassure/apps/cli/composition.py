"""The composition root -- the one place a concrete adapter is named.

Every other module in the CLI reaches the provider through the
application layer. This module is the exception, and it is a deliberate
one: composition is the act of choosing the implementations, so it is
where the concrete names belong.

The architecture test allows this file to import a provider, and
requires every other CLI module not to. That is the difference between
a composition root and an architecture violation.

The wiring it performs:

* builds the authorization service (backed by the persistent store),
* builds the evidence store,
* builds the executor that applies the policy and the authorization
  gate,
* builds the provider adapter and the provider operations,
* registers the agent hosts.
"""
from __future__ import annotations

from typing import Any, Optional

from memassure.core.application import UseCaseContext
from memassure.core.authorization import AuthorizationService
from memassure.core.authorization.store import AuthorizationStore
from memassure.core.evidence import EvidenceStore
from memassure.core.execution import Executor


def build_authorization_service(
    *, store_path: Optional[Any] = None
) -> AuthorizationService:
    """Build the authorization service.

    The store is what lets a request made by an agent be approved later
    by an operator in a different process -- the separation of duties
    ADR-019 requires.
    """
    return AuthorizationService(store=AuthorizationStore(store_path))


def build_evidence_store(directory: Optional[Any] = None) -> EvidenceStore:
    """Build the evidence store."""
    return EvidenceStore(directory)


def build_executor(
    *, authorization: Optional[AuthorizationService] = None,
    evidence: Optional[EvidenceStore] = None,
) -> Executor:
    """Build the executor that applies the policy and the authorization gate."""
    return Executor(
        authorization=authorization or build_authorization_service(),
        evidence=evidence or build_evidence_store(),
    )


def register_hosts() -> None:
    """Register the agent hosts the provider distribution provides.

    A missing provider distribution is not fatal: the core falls back to
    the generic host adapter, which reports ``NOT_CHECKED``.
    """
    try:
        from memassure.providers.hindsight import hosts as _hosts  # noqa: F401
    except Exception:  # noqa: BLE001 - the provider may not be installed
        return


def build_context(
    *,
    mode: str = "basic",
    requested_by: str = "local-operator",
) -> UseCaseContext:
    """Wire the use-case collaborators.

    The provider is built lazily, so a command that does not need it --
    ``version``, ``operation list`` -- does not require the deployment to
    exist.
    """
    register_hosts()

    authorization = build_authorization_service()
    evidence = build_evidence_store()
    executor = Executor(authorization=authorization, evidence=evidence)

    def provider_factory() -> Any:
        from memassure.providers.hindsight.adapter import HindsightProvider

        return HindsightProvider(mode=mode)

    def operations_factory() -> Any:
        from memassure.providers.hindsight.operations import HindsightOperations

        return HindsightOperations(mode=mode)

    return UseCaseContext(
        executor=executor,
        provider_factory=provider_factory,
        operations_factory=operations_factory,
        requested_by=requested_by,
    )


__all__ = [
    "build_context",
    "build_authorization_service",
    "build_evidence_store",
    "build_executor",
    "register_hosts",
]
