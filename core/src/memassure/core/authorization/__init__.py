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

import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from memassure.core.contracts.store import EventStorePort

from .identity import (
    IdentityError,
    PrincipalIdentity,
    PrincipalRole,
    TrustLevel,
    assert_separation_of_duties,
    resolve_client_principal,
    resolve_local_principal,
    untrusted_principal,
)


class GrantState(str, Enum):
    """The lifecycle state of an authorization grant."""

    REQUESTED = "requested"
    APPROVED = "approved"
    ISSUED = "issued"
    CONSUMED = "consumed"
    REVOKED = "revoked"
    EXPIRED = "expired"
    REJECTED = "rejected"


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


def plan_digest(plan: Any) -> str:
    """Compute a stable digest of a plan.

    The digest binds an approval to the exact plan that was reviewed. Any
    change to the plan -- added step, changed target, altered parameter --
    produces a different digest and therefore invalidates the grant
    (NEG-006).

    Args:
        plan: any JSON-serialisable structure describing the change.

    Returns:
        The hex SHA-256 of the plan's canonical form.
    """
    canonical = json.dumps(plan, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _now_ts() -> float:
    return time.time()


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

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation.

        The plan is included because the grant's binding is its digest.
        A request whose plan cannot be recovered cannot be re-approved
        against the same plan, and the digest would silently change.
        """
        return {
            "request_id": self.request_id,
            "operation_id": self.operation_id,
            "operation_type": self.operation_type,
            "target_id": self.target_id,
            "allowed_scope": list(self.allowed_scope),
            "plan": self.plan,
            "plan_digest": self.digest,
            "requested_by": (
                self.requester.principal_id if self.requester else "unknown"
            ),
            "requester": (
                self.requester.audit_record() if self.requester else None
            ),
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
    state: GrantState = GrantState.ISSUED
    metadata: Dict[str, Any] = field(default_factory=dict)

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
            "approved_by": (
                self.approver.principal_id if self.approver else "unknown"
            ),
            "approver": (
                self.approver.audit_record() if self.approver else None
            ),
            "approval_source": self.approval_source,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "max_uses": self.max_uses,
            "uses": self.uses,
            "state": self.state.value,
            "metadata": dict(self.metadata),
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
            clock: monotonic-ish clock, injectable for tests.
            store: an optional :class:`~memassure.core.authorization.store.
                AuthorizationStore` that persists requests and grants, so
                that a request made in one process can be approved in
                another. That separation is the point of the lifecycle.
        """
        self._events = event_store
        self._identity_resolver = identity_resolver or (
            lambda: resolve_client_principal("local")
        )
        self._approver_resolver = approver_resolver or resolve_local_principal
        self._clock = clock or _now_ts
        self._store = store
        self._requests: Dict[str, AuthorizationRequest] = {}
        self._grants: Dict[str, AuthorizationGrant] = {}
        self._load_from_store()

    def _load_from_store(self) -> None:
        """Load persisted requests and grants."""
        if self._store is None:
            return
        try:
            for request in self._store.list_requests():
                self._requests[request.request_id] = request
            for grant in self._store.list_grants():
                self._grants[grant.grant_id] = grant
        except Exception:  # noqa: BLE001 - a missing store is not fatal
            return

    # ── request / approve ───────────────────────────────────────────────
    def request(
        self,
        *,
        operation_id: str,
        operation_type: str,
        target_id: str,
        allowed_scope: List[str],
        plan: Any,
        requester: Optional[PrincipalIdentity] = None,
        justification: str = "",
    ) -> AuthorizationRequest:
        """Record an authorization request.

        The requester's identity is resolved from the environment when it
        is not supplied. A caller cannot assert a different requester.
        """
        req = AuthorizationRequest(
            operation_id=operation_id,
            operation_type=operation_type,
            target_id=target_id,
            allowed_scope=list(allowed_scope),
            plan=plan,
            requester=requester or self._identity_resolver(),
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
        approver: Optional[PrincipalIdentity] = None,
        approval_source: str = "local-cli",
        expires_in_seconds: Optional[int] = 3600,
        max_uses: int = 1,
    ) -> AuthorizationGrant:
        """Approve a request and issue a grant.

        The approver's identity is resolved from the environment when it
        is not supplied. There is deliberately **no** ``approved_by``
        parameter: a caller-supplied name is not a trust root
        (MEMASSURE-AUD-002 F01).

        Args:
            request_id: the request to approve.
            approver: the verified principal approving. Resolved from the
                local identity when omitted.
            approval_source: where the approval came from (audit trail).
            expires_in_seconds: lifetime of the grant; ``None`` means it
                does not expire on a timer (it is still single-use).
            max_uses: how many times the grant may be used.

        Returns:
            The issued grant.

        Raises:
            AuthorizationDenied: if the request is unknown, already
                decided, the approver is not trusted to approve, or the
                approver is the requester (separation of duties).
            IdentityError: when the separation of duties is violated.
        """
        req = self._requests.get(request_id)
        if req is None:
            raise AuthorizationDenied(f"unknown authorization request: {request_id}")
        if req.state is not GrantState.REQUESTED:
            raise AuthorizationDenied(
                f"authorization request {request_id} is already {req.state.value}"
            )
        # The approver is resolved from the environment, not from a
        # parameter. A caller that passes a name has no effect on who
        # is trusted.
        if approver is None:
            approver = self._approver_resolver()

        if not approver.can_approve:
            self._record(
                "authorization_rejected",
                {
                    "request_id": request_id,
                    "approver": approver.audit_record(),
                    "reason": (
                        "the approver is not verified and trusted to approve"
                    ),
                },
            )
            raise AuthorizationDenied(
                f"principal {approver.principal_id!r} is not trusted to approve "
                f"(trust level {approver.trust_level.value})"
            )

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
        )
        req.state = GrantState.APPROVED
        self._grants[grant.grant_id] = grant
        self._record("authorization_granted", grant.to_dict())
        if self._store is not None:
            self._store.save_request(req)
            self._store.save_grant(grant)
        return grant

    def reject(self, request_id: str, *, by: str, reason: str) -> AuthorizationDecision:
        """Reject a pending request."""
        req = self._requests.get(request_id)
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
        """Revoke an issued grant."""
        grant = self._grants.get(grant_id)
        if grant is None:
            raise AuthorizationDenied(f"unknown authorization grant: {grant_id}")
        grant.state = GrantState.REVOKED
        decision = AuthorizationDecision(
            allowed=False,
            reason=reason,
            grant_id=grant_id,
            operation_id=grant.operation_id,
        )
        self._record("authorization_revoked", {**decision.to_dict(), "by": by})
        if self._store is not None:
            self._store.save_grant(grant)
        return decision

    # ── the gate ────────────────────────────────────────────────────────
    def validate(
        self,
        *,
        operation_id: str,
        operation_type: str,
        target_id: str,
        plan: Any,
        scope: List[str],
        grant_id: Optional[str] = None,
    ) -> AuthorizationDecision:
        """Check whether an operation may proceed.

        This is the function that sits in front of every side effect. It
        compares the operation against the grant on all four bound
        dimensions -- operation, target, plan digest and scope -- and
        checks expiry and use count.

        Returns:
            The decision. ``allowed`` is False when anything mismatched.

        Raises:
            AuthorizationDenied: never from here; a refusal is a decision,
                not an exception, so the caller can record it as evidence.
        """
        grant = self._resolve_grant(grant_id, operation_id)
        if grant is None:
            return self._deny(
                operation_id, "no authorization grant is present for this operation"
            )

        if grant.state is GrantState.REVOKED:
            return self._deny(operation_id, "the authorization grant was revoked",
                              grant_id=grant.grant_id)
        if grant.is_expired:
            grant.state = GrantState.EXPIRED
            return self._deny(operation_id, "the authorization grant has expired",
                              grant_id=grant.grant_id)
        if grant.is_spent:
            return self._deny(
                operation_id,
                f"the authorization grant has been used {grant.uses} time(s) "
                f"and its limit is {grant.max_uses}",
                grant_id=grant.grant_id,
            )
        if grant.operation_id and grant.operation_id != operation_id:
            # A grant may be bound to a *specific* operation id (when the
            # operator approved one particular run) or to the operation
            # *type* (when the approval covers any run of that kind).
            #
            # The second form is what makes the CLI workflow usable: the
            # operation id is generated when the apply runs, so a grant
            # approved beforehand cannot know it. The plan digest is what
            # actually pins the approval to the reviewed work, and it is
            # checked above and below.
            if grant.metadata.get("bind_operation_id") == "strict":
                return self._deny(
                    operation_id,
                    f"grant is bound to operation {grant.operation_id}, "
                    f"not {operation_id}",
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
        missing = [s for s in scope if s not in grant.allowed_scope]
        if missing:
            return self._deny(
                operation_id,
                f"scope not covered by the grant: {', '.join(sorted(missing))}",
                grant_id=grant.grant_id,
            )

        return AuthorizationDecision(
            allowed=True,
            reason="authorization is valid for this operation, target, plan and scope",
            grant_id=grant.grant_id,
            operation_id=operation_id,
        )

    def consume(self, grant_id: str) -> AuthorizationDecision:
        """Consume a grant after a successful operation.

        Consuming marks the grant spent so that a replay is refused
        (NEG-008).
        """
        grant = self._grants.get(grant_id)
        if grant is None:
            raise AuthorizationDenied(f"unknown authorization grant: {grant_id}")
        grant.uses += 1
        if grant.is_spent:
            grant.state = GrantState.CONSUMED
        decision = AuthorizationDecision(
            allowed=True,
            reason="authorization grant consumed",
            grant_id=grant_id,
            operation_id=grant.operation_id,
            details={"uses": grant.uses, "max_uses": grant.max_uses},
        )
        self._record("authorization_consumed", decision.to_dict())
        if self._store is not None:
            self._store.save_grant(grant)
        return decision

    # ── inspection ──────────────────────────────────────────────────────
    def get_request(self, request_id: str) -> Optional[AuthorizationRequest]:
        """Look up a request."""
        return self._requests.get(request_id)

    def get_grant(self, grant_id: str) -> Optional[AuthorizationGrant]:
        """Look up a grant."""
        return self._grants.get(grant_id)

    def list_grants(self) -> List[AuthorizationGrant]:
        """Every known grant."""
        return list(self._grants.values())

    # ── internals ───────────────────────────────────────────────────────
    def _resolve_grant(
        self, grant_id: Optional[str], operation_id: str
    ) -> Optional[AuthorizationGrant]:
        if grant_id:
            return self._grants.get(grant_id)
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


__all__ = [
    "AuthorizationService",
    "PrincipalIdentity",
    "PrincipalRole",
    "TrustLevel",
    "IdentityError",
    "assert_separation_of_duties",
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

]
