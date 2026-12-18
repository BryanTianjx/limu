"""Trusted identity/approval providers (REV-005-002 full refactor).

The verification result must be produced by a trusted provider, not
supplied by the caller as a ``PrincipalIdentity``. ``TrustedIdentityProvider``
resolves the requester from the operating-system trust root
(``resolve_local_principal``) unless a resolver is injected (for tests or
alternative trust roots). The application context exposes the resolved
requester via ``UseCaseContext.trusted_principal()``, and the Executor
accepts a ``principal_provider`` so a caller-supplied ``principal`` is
ignored when a trusted provider is configured.
"""

from __future__ import annotations

from typing import Callable, Optional, Protocol

from memassure.core.authorization.identity import (
    PrincipalIdentity,
    resolve_local_principal,
)


class IdentityProvider(Protocol):
    def resolve_requester(self) -> PrincipalIdentity: ...


class ApprovalProvider(Protocol):
    def resolve_approver(self) -> PrincipalIdentity: ...


class TrustedIdentityProvider:
    """Resolves the requester/approver from a trusted source.

    The default requester resolver is the OS trust root
    (``resolve_local_principal``). Inject a different resolver for tests
    or an alternate trust root; the returned identity is treated as
    verified by the pipeline, and a caller-constructed principal is never
    substituted for it.
    """

    def __init__(
        self,
        *,
        requester_resolver: Optional[Callable[[], PrincipalIdentity]] = None,
        approver_resolver: Optional[Callable[[], PrincipalIdentity]] = None,
    ) -> None:
        self._requester_resolver = requester_resolver or resolve_local_principal
        self._approver_resolver = approver_resolver

    def resolve_requester(self) -> PrincipalIdentity:
        return self._requester_resolver()

    def resolve_approver(self) -> PrincipalIdentity:
        if self._approver_resolver is None:
            raise NotImplementedError("no approver resolver configured")
        return self._approver_resolver()
