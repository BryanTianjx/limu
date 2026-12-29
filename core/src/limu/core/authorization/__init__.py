"""Authorization -- the gate every side-effecting operation passes through.

MEMASSURE-AUD-001 MA-002 is the sharpest P0 finding in the audit:

    *the proposal defines ``auth grant --op <op_id>`` without saying who
    may issue it, which creates a self-approval risk; and a plan that
    changes after approval could still reuse the old authorization.*

ADR-019 answers both. This module implements that answer.

The lifecycle (SAD-001 §C)::

    Plan Created
        -> Authorization Requested
        -> Trusted Approval
        -> Grant Issued
        -> Grant Validated (target + scope + plan_digest + expiry)
        -> Apply Execution
        -> Grant Consumed / Audit Evidence

The three properties that make it a gate rather than a formality:

1. **Separation of duties.** A request and its approval must come from
   different principals. An agent may request; only a trusted approver may
   approve. :meth:`AuthorizationService.approve` refuses a self-approval
   (NEG-005).
2. **Binding.** A grant is bound to an operation id, a target, a plan
   digest and a scope. If any of those change, the grant does not apply
   (NEG-006, NEG-007).
3. **Single use.** A grant carries an expiry and a use limit. Once
   consumed it cannot be replayed (NEG-008).

And the refusal itself is evidence: a denied operation is recorded as
denied, never as a success (NEG-009).
"""

from __future__ import annotations

import inspect
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional

from limu.core.contracts.authorization import make_idempotency_key
from limu.core.contracts.operation import plan_digest
from limu.core.contracts.store import EventStorePort

from .approval import (
    APPROVAL_CONFIRMATION_ENV,
    ApprovalCredential,
    FileApprovalProvider,
)
from .claims import (
    DEFAULT_CLAIM_LEASE_SECONDS,
    GrantClaim,
    GrantState,
    IllegalGrantTransition,
)
from .identity import (
    IdentityError,
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    assert_separation_of_duties,
    resolve_agent_principal,
    resolve_client_principal,
    resolve_local_principal,
    untrusted_principal,
)


class AuthorizationError(RuntimeError):
    """Raised when an operation is not authorised.

    A caller that catches this must not perform the mutation. The whole
    point of the gate is that the refusal happens *before* any effect.
    """


class AuthorizationDenied(AuthorizationError):
    """Raised when a grant is missing, mismatched, expired or spent.

    Kept distinct from :class:`AuthorizationError` so the CLI can map it
    to the REFUSED exit code (3) rather than the FAILURE code (1).
    """


def _now_ts() -> float:
    return time.time()


def _now_iso() -> str:
    """The current UTC time in the audit timestamp format."""
    return _iso_timestamp(_now_ts())


def _iso_timestamp(ts: float) -> str:
    """Format a POSIX timestamp as an ISO-8601 UTC timestamp."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


@dataclass
class AuthorizationRequest:
    """A request for permission to perform a side-effecting operation."""

    operation_id: str
    operation_type: str
    target_id: str
    allowed_scope: List[str] = field(default_factory=list)
    plan: Any = field(default_factory=dict)
    requester: Optional[PrincipalIdentity] = None
    justification: str = ""
    request_id: str = field(default_factory=lambda: f"req_{uuid.uuid4().hex}")
    created_at: str = field(default_factory=lambda: _iso(_now_ts()))
    state: GrantState = GrantState.REQUESTED

    @property
    def digest(self) -> str:
        """The plan digest this request is bound to."""
        return plan_digest(self.plan)

    @property
    def challenge(self) -> str:
        """The challenge an operator must confirm to approve this request.

        REV-006-P0-002: the challenge binds the approval to *this*
        request's content. It is shown to the operator, who confirms
        it; a confirmation produced for a different request does not
        approve this one.
        """
        from limu.core.authorization.identity import approval_challenge

        return approval_challenge(
            request_id=self.request_id,
            operation_type=self.operation_type,
            target_id=self.target_id,
            plan_digest=self.digest,
        )

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation.

        The plan is included because the grant's binding is its digest.
        A request whose plan cannot be recovered cannot be re-approved
        against the same plan, and the digest would silently change.

        The challenge is included because the operator has to see it
        to be able to confirm it (REV-006-P0-002).
        """
        return {
            "request_id": self.request_id,
            "operation_id": self.operation_id,
            "operation_type": self.operation_type,
            "target_id": self.target_id,
            "allowed_scope": list(self.allowed_scope),
            "plan": self.plan,
            "plan_digest": self.digest,
            "challenge": self.challenge,
            "requested_by": (
                self.requester.principal_id if self.requester else "unknown"
            ),
            "requester": (self.requester.audit_record() if self.requester else None),
            "justification": self.justification,
            "created_at": self.created_at,
            "state": self.state.value,
        }


@dataclass
class AuthorizationGrant:
    """An issued authorization.

    A grant is a *capability*, not a setting. It authorises exactly one
    operation on exactly one target with exactly one plan, a bounded
    number of times, until it expires.
    """

    grant_id: str
    request_id: str
    operation_id: str
    operation_type: str
    target_id: str
    allowed_scope: List[str]
    plan_digest: str
    approver: Optional[PrincipalIdentity]
    approval_source: str
    issued_at: str = field(default_factory=lambda: _iso(_now_ts()))
    expires_at: Optional[str] = None
    max_uses: int = 1
    uses: int = 0
    """Completed side effects this grant authorised.

    Incremented by ``complete_claim`` when a side effect *succeeded*.
    It is never rolled back: a released claim produced no side effect,
    so there is nothing to undo (REV-003-P1-001).
    """
    attempts: int = 0
    """How many times this grant was claimed.

    Counts attempts, not results. A claim that was released increments
    this and leaves ``uses`` alone, so a retried grant is not mistaken
    for a spent one.
    """
    state: GrantState = GrantState.ISSUED
    metadata: Dict[str, Any] = field(default_factory=dict)
    claim_id: Optional[str] = None
    """The claim currently held on this grant, if any."""
    claimed_at: Optional[str] = None
    """When the claim was taken."""
    idempotency_key: Optional[str] = None
    """The idempotency key of the work this grant authorises."""
    #: Whether this grant binds to one operation id only. The default is
    #: strict (ADR-024 / MEMASSURE-AUD-002 F07); a reusable plan is an
    #: explicit mode with its own policy.
    bind_operation_id: bool = True
    indeterminate_at: Optional[str] = None
    """When the grant entered the ``INDETERMINATE`` state.

    The grant's claim lease expired while the side effect was in
    flight, so the outcome of the side effect is unknown
    (REV-006-P0-001). The grant leaves that state only through an
    explicit resolution.
    """
    indeterminate_reason: str = ""
    """Why the grant became indeterminate."""
    resolution: Optional[Dict[str, Any]] = None
    """How an indeterminate grant was resolved, if it was.

    Records what was verified, by whom and when. ``None`` while the
    grant is still in doubt.
    """

    version: int = 0
    """On-disk version of this grant, incremented on every save.

    Used for compare-and-swap in :meth:`AuthorizationStore.save_grant`
    so that a stale in-memory grant cannot overwrite a newer state
    written by another process (REV-008-F01).
    """

    # ── state predicates ────────────────────────────────────────────────
    @property
    def is_expired(self) -> bool:
        """True when the grant has passed its expiry."""
        if self.expires_at is None:
            return False
        return _now_ts() > _parse_iso(self.expires_at)

    @property
    def is_spent(self) -> bool:
        """True when the grant has used up its allowance."""
        return self.uses >= self.max_uses

    @property
    def is_valid(self) -> bool:
        """True when the grant may still be used."""
        return (
            self.state is GrantState.ISSUED
            and not self.is_expired
            and not self.is_spent
        )

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "grant_id": self.grant_id,
            "request_id": self.request_id,
            "operation_id": self.operation_id,
            "operation_type": self.operation_type,
            "target_id": self.target_id,
            "allowed_scope": list(self.allowed_scope),
            "plan_digest": self.plan_digest,
            "approved_by": (self.approver.principal_id if self.approver else "unknown"),
            "approver": (self.approver.audit_record() if self.approver else None),
            "approval_source": self.approval_source,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "max_uses": self.max_uses,
            "uses": self.uses,
            "attempts": self.attempts,
            "state": self.state.value,
            "metadata": dict(self.metadata),
            "claim_id": self.claim_id,
            "claimed_at": self.claimed_at,
            "idempotency_key": self.idempotency_key,
            "bind_operation_id": self.bind_operation_id,
            "indeterminate_at": self.indeterminate_at,
            "indeterminate_reason": self.indeterminate_reason,
            "resolution": dict(self.resolution) if self.resolution else None,
            "version": self.version,
        }


def _parse_iso(value: str) -> float:
    """Parse an ISO-8601 UTC timestamp into a POSIX timestamp.

    Falls back to "now" for an unparsable value, which makes the grant
    look expired rather than eternally valid. Failing closed is the
    correct direction for an expiry check.
    """
    try:
        return time.mktime(time.strptime(value, "%Y-%m-%dT%H:%M:%SZ")) - time.timezone
    except (ValueError, TypeError):
        return _now_ts()


@dataclass
class AuthorizationDecision:
    """The recorded outcome of an authorization check."""

    allowed: bool
    reason: str
    grant_id: Optional[str] = None
    operation_id: str = ""
    decided_at: str = field(default_factory=lambda: _iso(_now_ts()))
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "grant_id": self.grant_id,
            "operation_id": self.operation_id,
            "decided_at": self.decided_at,
            "details": dict(self.details),
        }


class AuthorizationService:
    """The application-level authorization gate.

    Every entry point -- CLI, MCP, SDK, Plugin -- calls this same object.
    That is what makes "no entry point can bypass the gate" true rather
    than aspirational (MA-005, NEG-018).
    """

    def __init__(
        self,
        *,
        event_store: Optional[EventStorePort] = None,
        identity_resolver: Optional[Any] = None,
        approver_resolver: Optional[Any] = None,
        approval_provider: Optional[Any] = None,
        clock: Optional[Callable[[], float]] = None,
        store: Optional[Any] = None,
    ) -> None:
        """Create the service.

        Args:
            event_store: where authorization decisions are recorded.
            identity_resolver: a callable returning the identified
                principal of the calling client (the requester and the
                executor). Defaults to the local client channel.
            approver_resolver: a callable returning the verified local
                principal, which is the only kind that may approve.
                Defaults to the local operating-system identity.
            approval_provider: the approval trust root -- the thing
                that issues and verifies the operator's confirmation of
                a request's challenge (REV-006-P0-002). Defaults to
                the file-backed provider.
            clock: monotonic-ish clock, injectable for tests.
            store: an optional :class:`~limu.core.authorization.store.
                AuthorizationStore` that persists requests and grants, so
                that a request made in one process can be approved in
                another. That separation is the point of the lifecycle.
        """
        self._events = event_store
        self._identity_resolver = identity_resolver or (
            lambda: resolve_client_principal("local")
        )
        self._approver_resolver = approver_resolver or resolve_local_principal
        self._approval_provider = approval_provider
        self._clock = clock or _now_ts
        self._store = store
        self._requests: Dict[str, AuthorizationRequest] = {}
        self._grants: Dict[str, AuthorizationGrant] = {}
        self._load_from_store()

    def _load_from_store(self) -> None:
        """Load persisted requests and grants."""
        if self._store is None:
            return
        from .store import AuthorizationStoreError

        try:
            for request in self._store.list_requests():
                self._requests[request.request_id] = request
            for grant in self._store.list_grants():
                self._grants[grant.grant_id] = grant
        except AuthorizationStoreError:
            # Corrupt files or schema mismatches must fail closed rather than
            # silently resetting the authorization state to empty.
            raise
        except Exception:  # noqa: BLE001 - custom test stubs may omit list_*
            return

    def _refresh_request(self, request_id: str) -> Optional[AuthorizationRequest]:
        """Return the latest request from store when backed by persistence."""
        if self._store is not None and hasattr(self._store, "load_request"):
            stored = self._store.load_request(request_id)
            if stored is not None:
                self._requests[request_id] = stored
                return stored
        return self._requests.get(request_id)

    def _refresh_grant(self, grant_id: str) -> Optional[AuthorizationGrant]:
        """Return the latest grant from store when backed by persistence."""
        existing = self._grants.get(grant_id)
        if self._store is not None and hasattr(self._store, "load_grant"):
            stored = self._store.load_grant(grant_id)
            if stored is not None:
                if existing is not None and (
                    existing.state,
                    existing.version,
                    existing.uses,
                    existing.claim_id,
                ) == (
                    stored.state,
                    stored.version,
                    stored.uses,
                    stored.claim_id,
                ):
                    return existing
                self._grants[grant_id] = stored
                return stored
        return existing

    def _refresh_grants(self) -> None:
        """Sync in-memory grants from the store so cross-process updates appear."""
        if self._store is not None and hasattr(self._store, "list_grants"):
            for grant in self._store.list_grants():
                self._grants[grant.grant_id] = grant

    def confirmation_for(self, request: AuthorizationRequest) -> str:
        """The confirmation an operator supplies to approve a request.

        REV-006-P0-002: the confirmation is a keyed MAC over the
        request's challenge, produced by the approval provider. The
        operator reads it (the CLI prints it) and passes it back, and
        the service verifies it against *this* request.

        It is a public method on purpose: the operator has to be able
        to obtain it, and the way to obtain it is to ask the service
        that holds the trust root -- not to guess.

        Args:
            request: the request to be approved.

        Returns:
            The confirmation string.
        """
        provider = self._approval_provider or FileApprovalProvider()
        return provider.mac_for(request.challenge)

    def _resolve_approver(
        self,
        req: AuthorizationRequest,
        *,
        confirmation: Optional[str] = None,
    ) -> PrincipalIdentity:
        """Resolve the approver of a request.

        REV-006-P0-002: an approver resolver may be *request-aware*:
        it then receives the request, so it can check the operator's
        confirmation against this request's challenge and decide the
        trust level itself. A resolver that takes no argument is
        called without one, which is the older, identity-only form.

        A resolver that takes *two* positional parameters also
        receives the confirmation, so it does not have to look for it
        in the environment: the caller may have supplied it directly.

        Args:
            req: the request being approved.
            confirmation: the operator's confirmation, when there is
                one.

        Returns:
            The approver principal.
        """
        resolver: Any = self._approver_resolver
        parameters: Mapping[str, Any] = {}
        try:
            parameters = inspect.signature(resolver).parameters
        except (TypeError, ValueError):  # pragma: no cover - builtins
            parameters = {}
        # A request-aware resolver takes *positional* parameters.
        # Keyword-only parameters (``resolve_local_principal(roles=...)``)
        # are not the request, so they must not be mistaken for it.
        positional = [
            parameter
            for parameter in parameters.values()
            if parameter.kind
            in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            )
        ]
        if len(positional) >= 2:
            return resolver(req, confirmation)
        if len(positional) == 1:
            return resolver(req)
        return resolver()

    def _require_confirmation(
        self,
        req: AuthorizationRequest,
        *,
        confirmation: Optional[str],
    ) -> str:
        """Require a confirmation of the request's challenge.

        REV-006-P0-002: this is the second half of the approval trust
        root. The approver's identity says *who* is approving; the
        confirmation says *that they saw this request*.

        The confirmation is a keyed MAC over the request's challenge,
        produced by the approval provider. It is therefore valid for
        this request and no other, and it cannot be produced by a
        process that merely inherited the environment: the key lives in
        a 0600 file, not in an environment variable.

        Args:
            req: the request being approved.
            confirmation: the explicit confirmation, if any.

        Returns:
            The confirmation that was accepted.

        Raises:
            AuthorizationDenied: when the confirmation is missing or
                does not match the request's challenge.
        """
        provider = self._approval_provider or FileApprovalProvider()
        if confirmation is None:
            confirmation = os.environ.get(APPROVAL_CONFIRMATION_ENV, "")
        challenge = req.challenge
        expected = provider.mac_for(challenge)
        if not confirmation:
            self._record(
                "authorization_rejected",
                {
                    "request_id": req.request_id,
                    "reason": (
                        "the approval was not confirmed: an operator must "
                        "confirm the request's challenge, because a "
                        "session-level environment marker is not a trust "
                        "root (REV-006-P0-002)"
                    ),
                    "expected_confirmation": expected,
                },
            )
            raise AuthorizationDenied(
                "the approval was not confirmed: confirm the request's "
                f"challenge (the expected confirmation is {expected!r})"
            )
        if not provider.verify_credential(
            ApprovalCredential(
                request_id=req.request_id,
                challenge=challenge,
                principal_id="",
                uid=0,
                issued_at="",
                mac=confirmation,
            ),
            challenge=challenge,
        ):
            self._record(
                "authorization_rejected",
                {
                    "request_id": req.request_id,
                    "reason": (
                        "the confirmation does not match the request's "
                        "challenge: the approval was not made against this "
                        "request"
                    ),
                    "expected_confirmation": expected,
                },
            )
            raise AuthorizationDenied(
                "the confirmation does not match the request's challenge: "
                "the approval was not made against this request"
            )
        return confirmation

    # ── request / approve ───────────────────────────────────────────────
    def request(
        self,
        *,
        operation_id: str,
        operation_type: str,
        target_id: str,
        allowed_scope: List[str],
        plan: Any,
        justification: str = "",
    ) -> AuthorizationRequest:
        """Record an authorization request.

        The requester is always resolved from the environment through the
        trusted identity resolver. There is deliberately **no** ``requester``
        parameter: a caller-supplied identity is not a trust root
        (MEMASSURE-AUD-002 F01, REV-003-P0-001).
        """
        req = AuthorizationRequest(
            operation_id=operation_id,
            operation_type=operation_type,
            target_id=target_id,
            allowed_scope=list(allowed_scope),
            plan=plan,
            requester=self._identity_resolver(),
            justification=justification,
        )
        self._requests[req.request_id] = req
        self._record("authorization_requested", req.to_dict())
        if self._store is not None:
            self._store.save_request(req)
        return req

    def approve(
        self,
        request_id: str,
        *,
        approval_source: str = "local-cli",
        expires_in_seconds: Optional[int] = 3600,
        max_uses: int = 1,
        confirmation: Optional[str] = None,
    ) -> AuthorizationGrant:
        """Approve a request and issue a grant.

        The approver's identity is resolved from the environment through
        :attr:`_approver_resolver` -- it is never accepted from the
        caller. There is deliberately **no** ``approver`` parameter: a
        caller-supplied identity object is not a trust root
        (MEMASSURE-AUD-002 F01, REV-003-P0-001).

        REV-006-P0-002: the identity alone is not enough either. The
        session-level human-presence marker can be exported by any
        process in the environment, so it proves only that somebody set
        a variable. The approver must additionally confirm the
        request's *challenge*: a digest of the request's own content.
        The confirmation therefore binds the approval to this exact
        request, and a process that merely inherited the environment
        cannot produce it.

        Args:
            request_id: the request to approve.
            approval_source: where the approval came from (audit trail).
            expires_in_seconds: lifetime of the grant; ``None`` means it
                does not expire on a timer (it is still single-use).
            max_uses: how many times the grant may be used.
            confirmation: the operator's confirmation of the request's
                challenge. When it is ``None``, the confirmation is
                read from the environment; when it is given, it is
                used as-is.

        Returns:
            The issued grant.

        Raises:
            AuthorizationDenied: if the request is unknown, already
                decided, the approver is not trusted to approve, the
                approver is the requester (separation of duties), or
                the confirmation does not match the request.
            IdentityError: when the separation of duties is violated.
        """
        req = self._refresh_request(request_id)
        if req is None:
            raise AuthorizationDenied(f"unknown authorization request: {request_id}")
        if req.state is not GrantState.REQUESTED:
            raise AuthorizationDenied(
                f"authorization request {request_id} is already {req.state.value}"
            )
        # The approver is resolved from the environment, not from a
        # parameter. A caller cannot inject a forged identity.
        #
        # REV-006-P0-002: the resolver is request-aware, so it can
        # check the operator's confirmation against *this* request's
        # challenge before deciding the trust level.
        approver = self._resolve_approver(req, confirmation=confirmation)

        if not approver.can_approve:
            self._record(
                "authorization_rejected",
                {
                    "request_id": request_id,
                    "approver": approver.audit_record(),
                    "reason": ("the approver is not verified and trusted to approve"),
                },
            )
            raise AuthorizationDenied(
                f"principal {approver.principal_id!r} is not trusted to approve "
                f"(trust level {approver.trust_level.value})"
            )

        # REV-006-P0-002: the approval must be bound to this request.
        # The identity says *who* is approving; the confirmation says
        # *that they saw this request*.
        self._require_confirmation(req, confirmation=confirmation)

        requester = req.requester or untrusted_principal("no requester recorded")
        try:
            assert_separation_of_duties(requester=requester, approver=approver)
        except IdentityError as exc:
            self._record(
                "authorization_rejected",
                {
                    "request_id": request_id,
                    "approver": approver.audit_record(),
                    "requester": requester.audit_record(),
                    "reason": str(exc),
                },
            )
            raise AuthorizationDenied(str(exc)) from exc

        expires_at = (
            _iso(self._clock() + expires_in_seconds)
            if expires_in_seconds is not None
            else None
        )
        grant = AuthorizationGrant(
            grant_id=f"grant_{uuid.uuid4().hex}",
            request_id=req.request_id,
            operation_id=req.operation_id,
            operation_type=req.operation_type,
            target_id=req.target_id,
            allowed_scope=list(req.allowed_scope),
            plan_digest=req.digest,
            approver=approver,
            approval_source=approval_source,
            expires_at=expires_at,
            max_uses=max_uses,
            version=1,
        )
        if self._store is not None:
            # F05: the request state, the grant and the request write
            # happen under one lock and one atomic replace, so a second
            # approver cannot mint a second grant. A repeat returns the
            # stored grant instead of issuing a new one.
            stored, created = self._store.approve_request(req.request_id, grant)
            if not created:
                current = self._store.load_request(req.request_id)
                if current is None or current.state is not GrantState.APPROVED:
                    raise AuthorizationDenied(
                        f"authorization request {request_id} is not approved"
                    )
                grant = stored
                req = current
            else:
                req.state = GrantState.APPROVED
            self._grants[grant.grant_id] = grant
            self._record("authorization_granted", grant.to_dict())
            return grant

        # No persistent store: single-process transition.
        if req.state is not GrantState.REQUESTED:
            raise AuthorizationDenied(
                f"authorization request {request_id} is already {req.state.value}"
            )
        req.state = GrantState.APPROVED
        self._grants[grant.grant_id] = grant
        self._record("authorization_granted", grant.to_dict())
        return grant

    def reject(self, request_id: str, *, by: str, reason: str) -> AuthorizationDecision:
        """Reject a pending request."""
        req = self._refresh_request(request_id)
        if req is None:
            raise AuthorizationDenied(f"unknown authorization request: {request_id}")
        req.state = GrantState.REJECTED
        decision = AuthorizationDecision(
            allowed=False, reason=reason, operation_id=req.operation_id
        )
        self._record("authorization_rejected", {**decision.to_dict(), "by": by})
        if self._store is not None:
            self._store.save_request(req)
        return decision

    def revoke(self, grant_id: str, *, by: str, reason: str) -> AuthorizationDecision:
        """Revoke an issued or reserved grant.

        F04: revocation goes through the same persisted transition rules
        as every other write. A grant that is executing, indeterminate,
        consumed, failed or expired cannot be revoked here; revoking it
        would hide a side effect that may already have happened.
        """
        grant = self._refresh_grant(grant_id)
        if grant is None:
            raise AuthorizationDenied(f"unknown authorization grant: {grant_id}")
        if self._store is not None:
            if not self._store.revoke_grant(grant_id, by=by, reason=reason):
                raise IllegalGrantTransition(
                    f"a grant in state {grant.state.value} cannot be revoked"
                )
            stored = self._store.load_grant(grant_id)
            if stored is not None:
                self._grants[grant_id] = stored
                grant = stored
        else:
            if grant.state not in (GrantState.ISSUED, GrantState.RESERVED):
                raise IllegalGrantTransition(
                    f"a grant in state {grant.state.value} cannot be revoked"
                )
            grant.state = GrantState.REVOKED
        decision = AuthorizationDecision(
            allowed=False,
            reason=reason,
            grant_id=grant_id,
            operation_id=grant.operation_id,
        )
        self._record("authorization_revoked", {**decision.to_dict(), "by": by})
        return decision

    # ── the gate ────────────────────────────────────────────────────────
    def claim(
        self,
        *,
        operation_id: str,
        operation_type: str,
        target_id: str,
        plan: Any,
        scope: List[str],
        grant_id: Optional[str] = None,
        claimed_by: str = "",
        lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS,
    ) -> AuthorizationDecision:
        """Atomically claim the authorisation for a side effect.

        This is the gate. It replaces the old validate-then-act pair:
        the claim happens **before** the side effect, under a
        cross-process lock, so two processes racing for the same
        single-use grant produce exactly one winner.

        The checks performed are the same as before, and each one
        refuses:

        * the grant must exist;
        * its state must be ``ISSUED`` (a whitelist -- ``REQUESTED``,
          ``APPROVED``, ``REJECTED``, ``CONSUMED``, ``REVOKED``,
          ``EXPIRED`` and ``FAILED`` are all refused);
        * it must not be revoked, expired or spent;
        * it must bind to this operation type, target, plan digest and
          scope;
        * by default it must bind to this operation id.

        Returns:
            The decision. ``allowed`` is True only when the claim was
            taken; the grant's claim id is in ``details["claim_id"]``.

        Raises:
            AuthorizationDenied: never from here; a refusal is a
                decision, not an exception, so the caller can record it
                as evidence.
        """
        grant = self._resolve_grant(grant_id, operation_id)
        if grant is None:
            return self._deny(
                operation_id, "no authorization grant is present for this operation"
            )

        # ── expired lease recovery ────────────────────────────────────
        # A grant still held by a claim whose lease has passed belongs
        # to a process that died. The lease time decides, so the grant
        # is moved out of RESERVED before the state whitelist is
        # consulted -- otherwise the grant would stay stranded in
        # RESERVED for ever (REV-003-P1-001).
        #
        # REV-006-P0-001: the recovery moves the grant to
        # INDETERMINATE, not back to ISSUED. The side effect may have
        # happened before the holder died, so the grant must not be
        # silently reclaimable. The whitelist below then refuses it:
        # only an explicit resolution can release it.
        if (
            self._store is not None
            and grant.state in (GrantState.RESERVED, GrantState.EXECUTING)
            and self._store.recover_expired_lease(grant.grant_id)
        ):
            # The store is the authority on the grant's state. Re-read
            # it and bring the in-memory copy back in step, so the
            # whitelist below sees the recovered state.
            recovered = self._store.load_grant(grant.grant_id)
            if recovered is not None:
                self._grants[grant.grant_id] = recovered
                grant = recovered

        # ── state whitelist ──────────────────────────────────────────
        if grant.state is GrantState.INDETERMINATE:
            # The side effect outcome is unknown. The grant must not
            # be executed again until somebody verified out of band
            # what actually happened (REV-006-P0-001).
            return self._deny(
                operation_id,
                "the authorization grant is indeterminate: the claim lease "
                "expired while the side effect was in flight, so the work "
                "must be verified before it may run again",
                grant_id=grant.grant_id,
            )
        if grant.state is not GrantState.ISSUED:
            return self._deny(
                operation_id,
                f"the authorization grant is {grant.state.value}; only an "
                "issued grant may be claimed",
                grant_id=grant.grant_id,
            )
        if grant.state is GrantState.REVOKED:
            return self._deny(
                operation_id,
                "the authorization grant was revoked",
                grant_id=grant.grant_id,
            )
        if grant.is_expired:
            grant.state = GrantState.EXPIRED
            return self._deny(
                operation_id,
                "the authorization grant has expired",
                grant_id=grant.grant_id,
            )
        if grant.is_spent:
            return self._deny(
                operation_id,
                f"the authorization grant has been used {grant.uses} time(s) "
                f"and its limit is {grant.max_uses}",
                grant_id=grant.grant_id,
            )
        if grant.operation_type != operation_type:
            return self._deny(
                operation_id,
                f"grant permits {grant.operation_type}, not {operation_type}",
                grant_id=grant.grant_id,
            )
        if grant.target_id != target_id:
            return self._deny(
                operation_id,
                f"grant is bound to target {grant.target_id!r}, not {target_id!r}",
                grant_id=grant.grant_id,
            )
        if grant.plan_digest != plan_digest(plan):
            return self._deny(
                operation_id,
                "the plan changed after the authorization was approved",
                grant_id=grant.grant_id,
            )
        allowed_scopes = {
            part.strip()
            for item in grant.allowed_scope
            for part in str(item).split(",")
            if part.strip()
        }
        missing = [s for s in scope if s not in allowed_scopes]
        if missing:
            return self._deny(
                operation_id,
                f"scope not covered by the grant: {', '.join(sorted(missing))}",
                grant_id=grant.grant_id,
            )

        # ── strict operation binding (F07) ────────────────────────────
        if grant.bind_operation_id and grant.operation_id != operation_id:
            return self._deny(
                operation_id,
                f"grant is bound to operation {grant.operation_id}, not {operation_id}",
                grant_id=grant.grant_id,
            )

        # ── the atomic claim ──────────────────────────────────────────
        idempotency_key = make_idempotency_key(
            operation_id, operation_type, target_id, grant.plan_digest
        )
        claim = self._perform_claim(
            grant,
            operation_id=operation_id,
            idempotency_key=idempotency_key,
            claimed_by=claimed_by,
            lease_seconds=lease_seconds,
        )
        if claim is None:
            return self._deny(
                operation_id,
                "the authorization grant was claimed by another execution",
                grant_id=grant.grant_id,
            )

        decision = AuthorizationDecision(
            allowed=True,
            reason="the authorization grant was claimed for this operation",
            grant_id=grant.grant_id,
            operation_id=operation_id,
            details={
                "claim_id": claim.claim_id,
                "idempotency_key": idempotency_key,
                "lease_expires_at": claim.lease_expires_at,
            },
        )
        self._record("authorization_claimed", decision.to_dict())
        return decision

    def _perform_claim(
        self,
        grant: AuthorizationGrant,
        *,
        operation_id: str,
        idempotency_key: str,
        claimed_by: str,
        lease_seconds: int,
    ) -> Optional[GrantClaim]:
        """Take the claim, atomically.

        When a persistent store is configured, the claim is taken in the
        store under a cross-process lock. Without a store there is no
        cross-process concern to protect, and the in-memory grant is
        updated directly.
        """
        if self._store is None:
            if grant.state is not GrantState.ISSUED:
                return None
            claim = GrantClaim(
                claim_id=f"claim_{uuid.uuid4().hex}",
                grant_id=grant.grant_id,
                operation_id=operation_id,
                idempotency_key=idempotency_key,
                claimed_by=claimed_by,
                claimed_at=_now_iso(),
                lease_expires_at=_iso_timestamp(_now_ts() + lease_seconds),
            )
            grant.state = GrantState.RESERVED
            grant.claim_id = claim.claim_id
            grant.claimed_at = claim.claimed_at
            grant.idempotency_key = idempotency_key
            # ``uses`` counts *completed* side effects, not attempts.
            # A claim that is later released must not look spent
            # (REV-003-P1-001).
            grant.attempts += 1
            return claim

        claim = self._store.claim(
            grant.grant_id,
            operation_id=operation_id,
            idempotency_key=idempotency_key,
            claimed_by=claimed_by,
            lease_seconds=lease_seconds,
        )
        if claim is None:
            return None
        # Keep the in-memory copy in step with the store.
        grant.state = GrantState.RESERVED
        grant.claim_id = claim.claim_id
        grant.claimed_at = claim.claimed_at
        grant.idempotency_key = idempotency_key
        # ``uses`` counts *completed* side effects; the increment
        # happens in complete_claim, when the side effect actually
        # finished (REV-003-P1-001).
        grant.attempts += 1
        return claim

    def begin_execution(self, claim_id: str, *, reason: str = "") -> bool:
        """Move a reserved claim to ``EXECUTING`` before the side effect.

        After this point a release is refused; only an explicit
        indeterminate recording or a trusted resolution may move the
        grant. Returns False when the claim is unknown or not in a
        state that may start execution.
        """
        if self._store is not None:
            if not self._store.begin_execution(claim_id, reason=reason):
                return False
            for stored in self._store.list_grants():
                if stored.claim_id == claim_id:
                    self._grants[stored.grant_id] = stored
                    return True
            return False
        for grant in self._grants.values():
            if grant.claim_id != claim_id:
                continue
            if grant.state is GrantState.EXECUTING:
                return True
            if grant.state is not GrantState.RESERVED:
                return False
            grant.state = GrantState.EXECUTING
            return True
        return False

    def indeterminate_claim(self, claim_id: str, *, reason: str) -> bool:
        """Record that a executing claim's outcome is unknown.

        The grant becomes ``INDETERMINATE`` and stays bound to its
        claim. Only :meth:`resolve_indeterminate` with a trusted verifier
        may leave that state.
        """
        if self._store is not None:
            if not self._store.mark_indeterminate(claim_id, reason=reason):
                return False
            for stored in self._store.list_grants():
                if stored.claim_id == claim_id:
                    self._grants[stored.grant_id] = stored
                    return True
            return False
        for grant in self._grants.values():
            if grant.claim_id != claim_id:
                continue
            if grant.state is GrantState.INDETERMINATE:
                return True
            if grant.state is not GrantState.EXECUTING:
                return False
            grant.state = GrantState.INDETERMINATE
            grant.indeterminate_reason = reason
            return True
        return False

    def complete_claim(self, claim_id: str, *, outcome: str = "succeeded") -> bool:
        """Finish a claim and move the grant to its terminal state.

        A successful side effect consumes the grant; a failed one spends
        it too, because the side effect may have partially happened.
        """
        if self._store is not None:
            completed = self._store.complete_claim(
                claim_id,
                outcome=outcome,
                grant_state=(
                    GrantState.CONSUMED.value
                    if outcome == "succeeded"
                    else GrantState.FAILED.value
                ),
            )
            if completed:
                for grant in self._grants.values():
                    if grant.claim_id == claim_id:
                        grant.state = (
                            GrantState.CONSUMED
                            if outcome == "succeeded"
                            else GrantState.FAILED
                        )
                        grant.claim_id = None
                        if outcome == "succeeded":
                            # ``uses`` counts completed side effects.
                            grant.uses += 1
            return completed

        for grant in self._grants.values():
            if grant.claim_id == claim_id:
                if grant.state is not GrantState.EXECUTING:
                    # Not started, indeterminate or terminal: no
                    # completion is legal (REV-007-F04).
                    return False
                grant.state = (
                    GrantState.CONSUMED if outcome == "succeeded" else GrantState.FAILED
                )
                grant.claim_id = None
                if outcome == "succeeded":
                    # ``uses`` counts completed side effects.
                    grant.uses += 1
                return True
        return False

    def release_claim(self, claim_id: str, *, reason: str = "") -> bool:
        """Release a claim without consuming the grant.

        The failure path: the side effect did not happen, so the grant
        returns to ``ISSUED`` and may be claimed again.
        """
        if self._store is not None:
            released = self._store.release_claim(claim_id, reason=reason)
            if released:
                for grant in self._grants.values():
                    if grant.claim_id == claim_id:
                        grant.state = GrantState.ISSUED
                        grant.claim_id = None
                        # ``uses`` is NOT rolled back. It counts
                        # completed side effects, and a released claim
                        # produced none. Rolling the counter back would
                        # let an already-executed side effect run
                        # again (REV-003-P1-001).
            return released

        for grant in self._grants.values():
            if grant.claim_id == claim_id:
                # Only a pre-execution claim may be released.
                if grant.state is not GrantState.RESERVED:
                    return False
                grant.state = GrantState.ISSUED
                grant.claim_id = None
                # ``uses`` is not rolled back -- see above.
                return True
        return False

    def consume(self, grant_id: str) -> AuthorizationDecision:
        """Consume a grant after a successful operation.

        Deprecated in favour of :meth:`complete_claim`, which takes the
        claim id rather than the grant id and can record a failure as
        well as a success.
        """
        consumed = False
        for grant in self._grants.values():
            if grant.grant_id != grant_id:
                continue
            if grant.claim_id:
                # The grant is mid-claim: complete the claim.
                self.complete_claim(grant.claim_id, outcome="succeeded")
                consumed = True
            elif grant.state is GrantState.ISSUED:
                # The grant was issued but never claimed. Consuming it
                # directly is still a legal transition and must not be
                # a silent no-op.
                grant.state = GrantState.CONSUMED
                consumed = True
            else:
                raise IllegalGrantTransition(
                    f"a grant in state {grant.state.value} cannot be consumed"
                )
            break

        decision = AuthorizationDecision(
            allowed=consumed,
            reason=(
                "authorization grant consumed"
                if consumed
                else "the authorization grant was not in a consumable state"
            ),
            grant_id=grant_id,
            details={"consumed": consumed},
        )
        self._record("authorization_consumed", decision.to_dict())
        return decision

    def resolve_indeterminate(
        self,
        grant_id: str,
        *,
        side_effect_happened: bool,
        verifier: PrincipalIdentity,
        reason: str = "",
    ) -> AuthorizationDecision:
        """Resolve a grant whose side effect outcome is unknown.

        REV-006-P0-001: a grant whose claim lease expired while the
        side effect was in flight is ``INDETERMINATE``. The work may
        or may not have been performed, and re-running it automatically
        would risk a duplicate side effect.

        This is the only way out of that state, and it requires an
        out-of-band verification: a provider idempotency confirmation,
        or an independent human check of what actually happened.

        * ``side_effect_happened=True`` -- the side effect **did**
          happen. The grant is consumed and its use count is
          incremented: the work is spent.
        * ``side_effect_happened=False`` -- the side effect did
          **not** happen. The grant returns to ``ISSUED`` and the work
          is legitimately retryable.

        The verifier is a trusted principal, not an approver identity:
        it must be a trusted interactive principal holding the resolver
        role and must not be the requester or the approver
        (REV-007-F06). A free-text label is not an identity; an empty
        or unattributed resolution is refused.

        Args:
            grant_id: the grant to resolve.
            side_effect_happened: what the verification concluded.
            verifier: the trusted principal that verified it.
            reason: the audit detail.

        Returns:
            The decision. ``allowed`` is True only when the grant was
            actually resolved.

        Raises:
            AuthorizationDenied: when the grant is unknown, is not in
                the indeterminate state, or the verification is
                unattributed.
        """
        grant = self._refresh_grant(grant_id)
        if grant is None:
            raise AuthorizationDenied(f"unknown authorization grant: {grant_id}")
        if grant.state is not GrantState.INDETERMINATE:
            raise AuthorizationDenied(
                f"authorization grant {grant_id} is {grant.state.value}; "
                "only an indeterminate grant can be resolved"
            )
        # F06: a free-text verifier label is not an identity. The
        # resolver must be a trusted interactive principal holding the
        # resolver role, and must not be the requester or the approver.
        self._assert_resolver(verifier, grant)
        if self._store is None:
            raise AuthorizationDenied(
                "resolving an indeterminate grant requires a persistent "
                "authorization store"
            )
        resolved = self._store.resolve_indeterminate(
            grant_id,
            side_effect_happened=side_effect_happened,
            verifier=verifier,
            reason=reason,
        )
        if not resolved:
            raise AuthorizationDenied(
                f"authorization grant {grant_id} could not be resolved"
            )
        # Bring the in-memory copy back in step with the store.
        updated = self._store.load_grant(grant_id)
        if updated is not None:
            self._grants[grant_id] = updated
        decision = AuthorizationDecision(
            allowed=True,
            reason=(
                f"the side effect {'had' if side_effect_happened else 'had not'} "
                f"happened, verified by {verifier.principal_id}; the grant is "
                f"now {updated.state.value if updated is not None else 'resolved'}"
            ),
            grant_id=grant_id,
            operation_id=grant.operation_id,
            details={
                "side_effect_happened": bool(side_effect_happened),
                "verified_by": verifier.principal_id,
                "verifier_principal": verifier.audit_record(),
                "reason": reason,
            },
        )
        self._record(
            "authorization_indeterminate_resolved",
            {
                **decision.to_dict(),
                "grant_id": grant_id,
                "verified_by": verifier.principal_id,
                "verifier_principal": verifier.audit_record(),
                "side_effect_happened": bool(side_effect_happened),
                "reason": reason,
            },
        )
        return decision

    def _assert_resolver(
        self, verifier: PrincipalIdentity, grant: AuthorizationGrant
    ) -> None:
        """Enforce that *verifier* may resolve an indeterminate grant.

        A string label is not accepted here; the caller must pass a
        :class:`PrincipalIdentity`. The resolver must be a trusted
        interactive principal holding :attr:`PrincipalRole.RESOLVER`,
        and must not be the requester or the approver of the grant
        (no self-resolution, no approver self-approval of the doubt).
        """
        if verifier is None or not verifier.principal_id:
            raise AuthorizationDenied(
                "an indeterminate grant must be resolved by a trusted "
                "principal, not a free-text label"
            )
        if verifier.trust_level is not TrustLevel.TRUSTED_SESSION:
            raise AuthorizationDenied(
                "the resolver must be a trusted interactive principal"
            )
        if PrincipalRole.RESOLVER not in verifier.roles:
            raise AuthorizationDenied("the principal does not hold the resolver role")
        approver = grant.approver
        if approver is not None and verifier.principal_id == approver.principal_id:
            raise AuthorizationDenied("the approver cannot resolve their own grant")
        requester = None
        if self._store is not None:
            request = self._store.load_request(grant.request_id)
            requester = request.requester if request is not None else None
        else:
            request = self._requests.get(grant.request_id)
            requester = request.requester if request is not None else None
        if requester is not None and verifier.principal_id == requester.principal_id:
            raise AuthorizationDenied("the requester cannot resolve their own grant")

    # ── inspection ──────────────────────────────────────────────────────
    def get_request(self, request_id: str) -> Optional[AuthorizationRequest]:
        """Look up a request."""
        return self._refresh_request(request_id)

    def get_grant(self, grant_id: str) -> Optional[AuthorizationGrant]:
        """Look up a grant."""
        return self._refresh_grant(grant_id)

    def list_grants(self) -> List[AuthorizationGrant]:
        """Every known grant."""
        self._refresh_grants()
        return list(self._grants.values())

    # ── internals ───────────────────────────────────────────────────────
    def _resolve_grant(
        self, grant_id: Optional[str], operation_id: str
    ) -> Optional[AuthorizationGrant]:
        if grant_id:
            return self._refresh_grant(grant_id)
        self._refresh_grants()
        for grant in self._grants.values():
            if grant.operation_id == operation_id and grant.is_valid:
                return grant
        return None

    def _deny(
        self, operation_id: str, reason: str, grant_id: Optional[str] = None
    ) -> AuthorizationDecision:
        decision = AuthorizationDecision(
            allowed=False, reason=reason, grant_id=grant_id, operation_id=operation_id
        )
        self._record("authorization_denied", decision.to_dict())
        return decision

    def _record(self, event: str, payload: Dict[str, Any]) -> None:
        if self._events is None:
            return
        self._events.append({"event": event, "at": _iso(self._clock()), **payload})


# Public construction collaborators (REV-007-F16): the CLI/SDK compose the
# service from these public names. They are part of the public package, not
# private submodules, so callers never reach into core internals.
from limu.core.authorization.approval import (  # noqa: E402
    resolve_approver_principal,
)
from limu.core.authorization.identity import VerificationContext  # noqa: E402
from limu.core.authorization.provider import TrustedIdentityProvider  # noqa: E402
from limu.core.authorization.store import AuthorizationStore  # noqa: E402

__all__ = [
    "AuthorizationService",
    "PrincipalIdentity",
    "PrincipalRole",
    "TrustLevel",
    "IdentityError",
    "assert_separation_of_duties",
    "resolve_agent_principal",
    "resolve_client_principal",
    "resolve_local_principal",
    "untrusted_principal",
    "AuthorizationRequest",
    "AuthorizationGrant",
    "AuthorizationDecision",
    "AuthorizationError",
    "AuthorizationDenied",
    "GrantState",
    "plan_digest",
    "AuthorizationStore",
    "FileApprovalProvider",
    "TrustedIdentityProvider",
    "VerificationContext",
    "resolve_approver_principal",
]
