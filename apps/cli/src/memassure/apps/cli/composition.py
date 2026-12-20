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

import os
from typing import Any, Optional

from memassure.core.application import UseCaseContext
from memassure.core.authorization import (
    AuthorizationService,
    AuthorizationStore,
    FileApprovalProvider,
    PrincipalRole,
    TrustedIdentityProvider,
    resolve_approver_principal,
    resolve_client_principal,
    resolve_local_principal,
)
from memassure.core.evidence import EvidenceStore
from memassure.core.execution import Executor, OperationImplementationRegistry
from memassure.core.application.runtime import ApplicationRuntime


def build_authorization_service(
    *,
    store_path: Optional[Any] = None,
    channel: str = "cli",
    event_store: Optional[Any] = None,
) -> AuthorizationService:
    """Build the authorization service.

    The store is what lets a request made by an agent be approved later
    by an operator in a different process -- the separation of duties
    ADR-019 requires.

    Two identity sources are wired:

    * the *client* principal (identified, never trusted to approve) is
      the requester and the executor -- it is the CLI or the SDK or the
      MCP client, which is the agent side;
    * the *local operator* principal (verified against the operating
      system) is the only kind that may approve.

    Neither is settable by a parameter at the call site: the channel is
    fixed by this composition root and the operator identity comes from
    the environment (MEMASSURE-AUD-002 F01).

    REV-006-P0-002: the operator's approval must additionally confirm
    the request's challenge, and the confirmation is verified against
    the approval provider's key -- a 0600 file, not an environment
    variable. A process that merely inherited the environment cannot
    produce it.

    REV-007-F08: the authorization lifecycle events (requested,
    granted, denied, revoked, claimed, consumed, indeterminate) go to
    *event_store*, defaulting to the persistent JSONL audit log. Without
    an event source the service silently drops them, so the default
    composition must never build the service without one.
    """
    provider = FileApprovalProvider()

    def approver_resolver(request: Any = None, confirmation: Any = None) -> Any:
        """The operator, resolved against the request being approved.

        The resolver receives the request *and* the confirmation, so
        the confirmation can be checked against *this* request's
        challenge. A confirmation the caller supplied directly is
        used; otherwise the environment is consulted.

        The approver must be TRUSTED_SESSION: an interactive TTY with
        the operator's human-presence marker
        (``MEMASSURE_HUMAN_PRESENT=interactive-operator-confirmed``).
        A non-interactive/agent session is not allowed to approve
        (REV-003-P0-001, ADR-019).
        """
        if request is None:
            request = _pending_request()
        return resolve_approver_principal(
            request,
            provider=provider,
            confirmation=confirmation,
            principal=resolve_local_principal(
                roles=[PrincipalRole.APPROVER], require_interactive=True
            ),
        )

    return AuthorizationService(
        store=AuthorizationStore(store_path),
        identity_resolver=lambda: resolve_client_principal(channel),
        approver_resolver=approver_resolver,
        approval_provider=provider,
        event_store=event_store if event_store is not None else build_event_store(),
    )


def _pending_request() -> Any:
    """The request the service is about to approve.

    The composition root does not know which request it is, so the
    request-aware resolver reads it from the environment variable the
    CLI sets just before approving.
    """

    request_id = os.environ.get("MEMASSURE_PENDING_REQUEST_ID", "")
    store = AuthorizationStore()
    for request in store.list_requests():
        if request.request_id == request_id:
            return request
    raise RuntimeError(f"the request being approved was not found: {request_id!r}")


def build_evidence_store(directory: Optional[Any] = None) -> EvidenceStore:
    """Build the evidence store."""
    return EvidenceStore(directory)


def build_event_store(path: Optional[Any] = None) -> Any:
    """Build the persistent event store.

    The audit trail is not optional on the default path
    (MEMASSURE-AUD-002 F11): every operation records its events to a
    JSONL log with a hash chain.
    """
    from memassure.core.contracts.event_store import JsonlEventStore

    return JsonlEventStore(path)


def build_executor(
    *,
    authorization: Optional["AuthorizationService"] = None,
    evidence: Optional[EvidenceStore] = None,
    events: Optional[Any] = None,
    provider_id: str = "",
    implementation_registry: Optional[OperationImplementationRegistry] = None,
    implementation_runtime: Optional[ApplicationRuntime] = None,
) -> Executor:
    """Build the executor that applies the policy and the authorization gate.

    *provider_id* is the provider the executor will write to. The
    isolation guard verifies that the isolation proof was issued by
    that provider, so a proof cannot be carried over from another one
    (REV-006-P0-003).

    The pipeline is built for the deployment mode the Executor itself
    uses, so this composition root can never hand the Executor a
    weaker pipeline than its own trusted configuration
    (REV-008-F03).
    """
    from memassure.core.execution.deployment_mode import resolve_deployment_mode
    from memassure.core.execution.guards import build_default_pipeline

    authorization = authorization or build_authorization_service(event_store=events)
    # REV-009-F002: the deployment mode comes from the deployment trust
    # root (a protected configuration file), not from the process
    # environment alone. The environment can raise the level but never
    # lower it, so a child process cannot weaken a deployment the
    # trusted root declared production.
    #
    # M1-08: the environment could also name *where* the trust root
    # lives (``MEMASSURE_DEPLOYMENT_CONFIG``), which replaced it rather
    # than lowering the level -- the same effect by a different route.
    # That variable is now a fallback, consulted only when the default
    # trust root does not exist.
    deployment = resolve_deployment_mode()
    deployment_mode = deployment.mode
    pipeline = build_default_pipeline(
        authorization=authorization,
        provider_id=provider_id,
        deployment_mode=deployment_mode,
    )
    return Executor(
        authorization=authorization,
        evidence=evidence or build_evidence_store(),
        events=events,
        guards=pipeline,
        implementation_registry=implementation_registry,
        implementation_runtime=implementation_runtime,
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
    """Wire use-case collaborators and trusted operation implementations."""
    register_hosts()

    def provider_factory() -> Any:
        from memassure.providers.hindsight.adapter import HindsightProvider

        return HindsightProvider(mode=mode)

    def operations_factory() -> Any:
        from memassure.providers.hindsight.operations import HindsightOperations

        return HindsightOperations(mode=mode)

    from memassure.core.application.provider import provider_implementations
    from memassure.core.application.backup import backup_implementations
    from memassure.core.application.deployment import deployment_implementations
    from memassure.core.application.workflow import workflow_implementations
    from memassure.core.application.doctor import doctor_implementations
    from memassure.core.application.integration import integration_implementations

    implementations = provider_implementations()
    implementations.update(backup_implementations())
    implementations.update(deployment_implementations())
    implementations.update(workflow_implementations())
    implementations.update(doctor_implementations())
    implementations.update(integration_implementations())

    authorization = build_authorization_service()
    from memassure.core.execution.deployment_mode import resolve_deployment_mode

    runtime = ApplicationRuntime(
        provider_factory=provider_factory,
        operations_factory=operations_factory,
        authorization=authorization,
        deployment_mode=resolve_deployment_mode().mode,
    )
    evidence = build_evidence_store()
    events = build_event_store()
    executor = build_executor(
        authorization=authorization,
        evidence=evidence,
        events=events,
        provider_id="hindsight",
        implementation_registry=OperationImplementationRegistry(
            implementations
        ),
        implementation_runtime=runtime,
    )

    return UseCaseContext(
        executor=executor,
        requested_by=requested_by,
        principal=resolve_client_principal("cli"),
        identity_provider=TrustedIdentityProvider(
            requester_resolver=lambda: resolve_client_principal("cli")
        ),
        runtime=runtime,
    )


__all__ = [
    "build_context",
    "build_authorization_service",
    "build_evidence_store",
    "build_event_store",
    "build_executor",
    "register_hosts",
]
