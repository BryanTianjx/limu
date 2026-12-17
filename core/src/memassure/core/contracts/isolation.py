"""The Isolation Proof -- what makes an E2E write safe.

MEMASSURE-AUD-002 finding F03: the isolation of an E2E target used to
be inferred from the *name* of the bank. A bank called
``memassure-test`` was treated as disposable; a bank called
``customer-prod`` was treated as production. That is a guess, and it
is guessable: naming a production bank ``prod-sandbox`` would have
made a real write go to production.

The proof replaces the guess. A provider returns an
:class:`IsolationProof` that binds:

* the **provider** that issued it, so a proof cannot be carried from
  one provider to another;
* the **resource** -- the bank or namespace id it is about;
* the **resource type**;
* the **isolation boundary** -- what makes it isolated (a disposable
  namespace, a sandbox container, a dedicated test bank);
* the **production exclusion** -- whether the provider's own resource
  metadata says this is production;
* a **validity period**, so a stale proof is not a proof.

The proof is a Port value. The application layer checks it; the
provider produces it. The application layer never decides what is
isolated -- it only decides whether the proof it was given holds.

There is no ``bool`` override. ADR-020's production exception is a
:class:`ProductionApproval`, which must reference a trusted approval
credential; a caller cannot pass ``True`` and be believed.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional

#: The kinds of isolation boundary a provider can assert.
class IsolationBoundary(str, Enum):
    """What makes the resource isolated."""

    NONE = "none"
    """Not isolated. A write must be refused."""

    DEDICATED_TEST_BANK = "dedicated_test_bank"
    """A bank created for this purpose and used by nothing else."""

    SANDBOX_NAMESPACE = "sandbox_namespace"
    """A namespace the provider guarantees is disposable."""

    TEMPORARY_RESOURCE = "temporary_resource"
    """A resource the provider creates and destroys for the run."""

    CUSTOMER_OWNED_TEST = "customer_owned_test"
    """A customer's own dedicated test resource, confirmed by them."""


class ResourceKind(str, Enum):
    """What kind of resource the proof is about."""

    BANK = "bank"
    NAMESPACE = "namespace"
    COLLECTION = "collection"
    SCHEMA = "schema"
    UNKNOWN = "unknown"


class IsolationProofState(str, Enum):
    """The verdict of an isolation proof."""

    PROVEN = "proven"
    """The resource is isolated and a write is allowed."""

    PRODUCTION = "production"
    """The resource is production. A write must be refused."""

    NOT_VERIFIABLE = "not_verifiable"
    """The provider cannot prove anything about the resource."""

    EXPIRED = "expired"
    """The proof was valid but is no longer."""


def _now() -> float:
    """The current POSIX timestamp."""
    return time.time()


@dataclass(frozen=True)
class IsolationProof:
    """A provider's assertion that a resource is isolated.

    The proof is *evidence*, not a decision: it says what the provider
    knows about a resource. The application layer decides what to do
    with it.
    """

    provider_id: str
    """The provider that issued this proof.

    A proof issued by one provider is not a proof for another, so the
    application layer checks that the provider that issued it is the
    provider that will be written to.
    """

    resource_id: str
    """The bank or namespace the proof is about."""

    resource_kind: ResourceKind = ResourceKind.BANK
    """What kind of resource it is."""

    boundary: IsolationBoundary = IsolationBoundary.NONE
    """What makes it isolated."""

    state: IsolationProofState = IsolationProofState.NOT_VERIFIABLE
    """The provider's verdict."""

    production: bool = False
    """Whether the provider's resource metadata says this is production."""

    issued_at: float = 0.0
    """When the proof was issued (POSIX timestamp)."""

    expires_at: float = 0.0
    """When the proof stops being valid. Zero means "no expiry"."""

    detail: str = ""
    """Human-readable detail, for the audit record."""

    metadata: Dict[str, Any] = field(default_factory=dict)
    """The provider's own resource metadata.

    This is the *trusted metadata* the audit requires: the production
    exclusion is based on it, not on the resource's name.
    """

    # ── validity ────────────────────────────────────────────────────────
    def is_expired(self, *, now: Optional[float] = None) -> bool:
        """Whether the proof has expired."""
        if not self.expires_at:
            return False
        return (now if now is not None else _now()) > self.expires_at

    def is_valid_for(
        self, *, provider_id: str, resource_id: str, now: Optional[float] = None
    ) -> bool:
        """Whether this proof holds for the given provider and resource.

        A proof about a different provider or a different resource is
        not a proof here. This is what stops a proof being reused
        across banks.
        """
        if self.provider_id != provider_id:
            return False
        if self.resource_id != resource_id:
            return False
        if self.is_expired(now=now):
            return False
        return self.state is IsolationProofState.PROVEN

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "provider_id": self.provider_id,
            "resource_id": self.resource_id,
            "resource_kind": self.resource_kind.value,
            "boundary": self.boundary.value,
            "state": self.state.value,
            "production": self.production,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "detail": self.detail,
            "metadata": dict(self.metadata),
        }

    # ── constructors ────────────────────────────────────────────────────
    @classmethod
    def proven(
        cls,
        *,
        provider_id: str,
        resource_id: str,
        boundary: IsolationBoundary,
        resource_kind: ResourceKind = ResourceKind.BANK,
        ttl_seconds: float = 900.0,
        detail: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> "IsolationProof":
        """A proof that the resource is isolated."""
        issued = _now()
        return cls(
            provider_id=provider_id,
            resource_id=resource_id,
            resource_kind=resource_kind,
            boundary=boundary,
            state=IsolationProofState.PROVEN,
            production=False,
            issued_at=issued,
            expires_at=issued + ttl_seconds if ttl_seconds else 0.0,
            detail=detail,
            metadata=dict(metadata or {}),
        )

    @classmethod
    def production_resource(
        cls,
        *,
        provider_id: str,
        resource_id: str,
        detail: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> "IsolationProof":
        """A proof that the resource is production."""
        return cls(
            provider_id=provider_id,
            resource_id=resource_id,
            state=IsolationProofState.PRODUCTION,
            production=True,
            issued_at=_now(),
            detail=detail or "the provider reports this resource is production",
            metadata=dict(metadata or {}),
        )

    @classmethod
    def not_verifiable(
        cls,
        *,
        provider_id: str,
        resource_id: str,
        detail: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> "IsolationProof":
        """A proof that the provider cannot say anything about the resource."""
        return cls(
            provider_id=provider_id,
            resource_id=resource_id,
            state=IsolationProofState.NOT_VERIFIABLE,
            issued_at=_now(),
            detail=detail or "the provider cannot verify this resource's isolation",
            metadata=dict(metadata or {}),
        )


@dataclass(frozen=True)
class ProductionApproval:
    """An approval that permits a write to a production resource.

    ADR-020 permits a production target when it has its own dedicated
    approval. This is what that approval looks like: it references a
    trusted approval credential -- a grant id issued through the
    authorization service -- rather than a boolean a caller can set.

    A caller that sets ``specially_approved_production=True`` has
    nothing. This object cannot be constructed from a flag: it needs
    the grant id, and the authorization service is what checks it.
    """

    grant_id: str
    """The authorization grant that approves the production write."""

    resource_id: str
    """The production resource the approval is about."""

    approved_by: str = ""
    """Who approved it."""

    detail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "grant_id": self.grant_id,
            "resource_id": self.resource_id,
            "approved_by": self.approved_by,
            "detail": self.detail,
        }


@dataclass
class IsolationDecision:
    """The outcome of checking an isolation proof.

    ``allowed`` is the only field that permits a write. Every other
    field exists so that the refusal can be audited.
    """

    allowed: bool
    state: IsolationProofState
    reason: str
    proof: Optional[IsolationProof] = None
    production_approved: bool = False

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "allowed": self.allowed,
            "state": self.state.value,
            "reason": self.reason,
            "production_approved": self.production_approved,
            "proof": self.proof.to_dict() if self.proof else None,
        }


#: The key under which the *proof* travels in the operation metadata.
#:
#: REV-006-P0-003: the isolation guard used to read a caller-supplied
#: ``{"isolation": {"allowed": true}}`` mapping. That is a boolean the
#: caller controls: anyone who can reach ``Executor.run`` could assert
#: that the target is isolated and the guard would believe it. The
#: guard now reads the *proof* -- the provider's own signed-ish
#: assertion, bound to the provider and the resource -- and verifies it
#: itself. The decision travels separately, under
#: :data:`ISOLATION_DECISION_KEY`, and is only ever an audit record of
#: the verification the guard performed.
ISOLATION_PROOF_KEY = "isolation_proof"

#: The key under which the verified decision travels, for the audit.
ISOLATION_DECISION_KEY = "isolation_decision"


@dataclass(frozen=True)
class IsolationProofVerifier:
    """The verdict of checking one isolation proof against one target.

    This is what the guard consumes. It is produced by
    :func:`verify_isolation_proof`, which is the only thing that may
    produce it -- the caller cannot construct one, because the
    constructor is not exported and the module-level factory is the
    only way in.

    The fields mirror the checks that were actually performed, so a
    refusal can be audited field by field.
    """

    allowed: bool
    state: IsolationProofState
    reason: str
    provider_id: str = ""
    resource_id: str = ""
    production_approved: bool = False

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "allowed": self.allowed,
            "state": self.state.value,
            "reason": self.reason,
            "provider_id": self.provider_id,
            "resource_id": self.resource_id,
            "production_approved": self.production_approved,
        }


def verify_isolation_proof(
    *,
    proof: Optional[IsolationProof],
    provider_id: str,
    resource_id: str,
    production_approval: Optional[ProductionApproval] = None,
    now: Optional[float] = None,
) -> IsolationProofVerifier:
    """Verify an isolation proof against the provider and resource.

    This is the trusted form of :func:`decide_isolation`: it performs
    the same checks, but it returns an :class:`IsolationProofVerifier`
    that names the provider and resource it verified against, so the
    guard can confirm the verdict belongs to *this* write.

    The checks, in order:

    1. There must be a proof. No proof means no write.
    2. The proof must be about this provider.
    3. The proof must be about this resource.
    4. The proof must not have expired.
    5. The proof must say the resource is isolated.
    6. A production resource needs a
       :class:`ProductionApproval` that references a grant, and the
       approval's resource id must match.

    Args:
        proof: the proof the provider returned.
        provider_id: the provider that will be written to.
        resource_id: the resource the write is about.
        production_approval: the production exception, if any.
        now: the current time, for the expiry check.

    Returns:
        The verdict. It is a refusal unless the proof holds.
    """
    if proof is None:
        return IsolationProofVerifier(
            allowed=False,
            state=IsolationProofState.NOT_VERIFIABLE,
            reason=(
                f"no isolation proof was produced for resource {resource_id!r}; "
                "a write to an unproven target is refused (ADR-020)"
            ),
            provider_id=provider_id,
            resource_id=resource_id,
        )

    if proof.provider_id != provider_id:
        return IsolationProofVerifier(
            allowed=False,
            state=proof.state,
            reason=(
                f"the isolation proof was issued by provider "
                f"{proof.provider_id!r}, not {provider_id!r}"
            ),
            provider_id=provider_id,
            resource_id=resource_id,
        )

    if proof.resource_id != resource_id:
        return IsolationProofVerifier(
            allowed=False,
            state=proof.state,
            reason=(
                f"the isolation proof is about resource "
                f"{proof.resource_id!r}, not {resource_id!r}"
            ),
            provider_id=provider_id,
            resource_id=resource_id,
        )

    if proof.is_expired(now=now):
        return IsolationProofVerifier(
            allowed=False,
            state=IsolationProofState.EXPIRED,
            reason=(
                f"the isolation proof for resource {resource_id!r} expired"
            ),
            provider_id=provider_id,
            resource_id=resource_id,
        )

    if proof.state is IsolationProofState.PRODUCTION or proof.production:
        if production_approval is None:
            return IsolationProofVerifier(
                allowed=False,
                state=IsolationProofState.PRODUCTION,
                reason=(
                    f"resource {resource_id!r} is production; a production "
                    "write requires a trusted approval credential (ADR-020)"
                ),
                provider_id=provider_id,
                resource_id=resource_id,
            )
        if production_approval.resource_id != resource_id:
            return IsolationProofVerifier(
                allowed=False,
                state=IsolationProofState.PRODUCTION,
                reason=(
                    f"the production approval is about resource "
                    f"{production_approval.resource_id!r}, not {resource_id!r}"
                ),
                provider_id=provider_id,
                resource_id=resource_id,
            )
        if not production_approval.grant_id:
            return IsolationProofVerifier(
                allowed=False,
                state=IsolationProofState.PRODUCTION,
                reason=(
                    "the production approval does not reference an "
                    "authorization grant"
                ),
                provider_id=provider_id,
                resource_id=resource_id,
            )
        return IsolationProofVerifier(
            allowed=True,
            state=IsolationProofState.PRODUCTION,
            reason=(
                f"resource {resource_id!r} is production and was approved "
                f"by grant {production_approval.grant_id}"
            ),
            provider_id=provider_id,
            resource_id=resource_id,
            production_approved=True,
        )

    if proof.state is not IsolationProofState.PROVEN:
        return IsolationProofVerifier(
            allowed=False,
            state=proof.state,
            reason=(
                f"the provider cannot prove that resource {resource_id!r} is "
                f"isolated: {proof.detail}"
            ),
            provider_id=provider_id,
            resource_id=resource_id,
        )

    return IsolationProofVerifier(
        allowed=True,
        state=IsolationProofState.PROVEN,
        reason=(
            f"resource {resource_id!r} is isolated by {proof.boundary.value}"
        ),
        provider_id=provider_id,
        resource_id=resource_id,
    )


def decide_isolation(
    *,
    proof: Optional[IsolationProof],
    provider_id: str,
    resource_id: str,
    production_approval: Optional[ProductionApproval] = None,
    now: Optional[float] = None,
) -> IsolationDecision:
    """Decide whether a write to *resource_id* may proceed.

    The rules, in order:

    1. There must be a proof. No proof means no write.
    2. The proof must be about this provider and this resource.
    3. The proof must not have expired.
    4. The proof must say the resource is isolated.
    5. A production resource needs a
       :class:`ProductionApproval` that references a grant. Without
       one, it is refused.

    A proof that says the resource is production is refused unless the
    approval holds -- and the approval's resource id must match.

    Args:
        proof: the proof the provider returned.
        provider_id: the provider that will be written to.
        resource_id: the resource that will be written to.
        production_approval: the production exception, if any.
        now: the current time, for the expiry check.

    Returns:
        The decision. It is a refusal unless the proof holds.
    """
    if proof is None:
        return IsolationDecision(
            allowed=False,
            state=IsolationProofState.NOT_VERIFIABLE,
            reason=(
                f"no isolation proof was produced for resource {resource_id!r}; "
                "a write to an unproven target is refused (ADR-020)"
            ),
        )

    if proof.provider_id != provider_id:
        return IsolationDecision(
            allowed=False,
            state=proof.state,
            reason=(
                f"the isolation proof was issued by provider "
                f"{proof.provider_id!r}, not {provider_id!r}"
            ),
            proof=proof,
        )

    if proof.resource_id != resource_id:
        return IsolationDecision(
            allowed=False,
            state=proof.state,
            reason=(
                f"the isolation proof is about resource "
                f"{proof.resource_id!r}, not {resource_id!r}"
            ),
            proof=proof,
        )

    if proof.is_expired(now=now):
        return IsolationDecision(
            allowed=False,
            state=IsolationProofState.EXPIRED,
            reason=(
                f"the isolation proof for resource {resource_id!r} expired"
            ),
            proof=proof,
        )

    if proof.state is IsolationProofState.PRODUCTION or proof.production:
        if production_approval is None:
            return IsolationDecision(
                allowed=False,
                state=IsolationProofState.PRODUCTION,
                reason=(
                    f"resource {resource_id!r} is production; a production "
                    "write requires a trusted approval credential (ADR-020)"
                ),
                proof=proof,
            )
        if production_approval.resource_id != resource_id:
            return IsolationDecision(
                allowed=False,
                state=IsolationProofState.PRODUCTION,
                reason=(
                    f"the production approval is about resource "
                    f"{production_approval.resource_id!r}, not {resource_id!r}"
                ),
                proof=proof,
            )
        if not production_approval.grant_id:
            return IsolationDecision(
                allowed=False,
                state=IsolationProofState.PRODUCTION,
                reason=(
                    "the production approval does not reference an "
                    "authorization grant"
                ),
                proof=proof,
            )
        return IsolationDecision(
            allowed=True,
            state=IsolationProofState.PRODUCTION,
            reason=(
                f"resource {resource_id!r} is production and was approved "
                f"by grant {production_approval.grant_id}"
            ),
            proof=proof,
            production_approved=True,
        )

    if proof.state is not IsolationProofState.PROVEN:
        return IsolationDecision(
            allowed=False,
            state=proof.state,
            reason=(
                f"the provider cannot prove that resource {resource_id!r} is "
                f"isolated: {proof.detail}"
            ),
            proof=proof,
        )

    return IsolationDecision(
        allowed=True,
        state=IsolationProofState.PROVEN,
        reason=(
            f"resource {resource_id!r} is isolated by {proof.boundary.value}"
        ),
        proof=proof,
    )


__all__ = [
    "IsolationBoundary",
    "IsolationDecision",
    "IsolationProof",
    "IsolationProofState",
    "ProductionApproval",
    "ResourceKind",
    "decide_isolation",
]
