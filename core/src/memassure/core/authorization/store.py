"""Persistence for authorization requests and grants.

A request is made by one process and approved by another -- that is the
whole point of the separation of duties (ADR-019). So the requests and
the grants have to survive the process that created them.

The store is a JSON file in the user scope, written atomically and kept
at 0600. It holds the *metadata* of a grant, never a credential: the
approval source and the approver's identity are recorded, but no key.

The grant's *use count* is stored too, which is what makes replay
detectable across processes (NEG-008).
"""
from __future__ import annotations

import json
from pathlib import Path
import uuid
from typing import Any, Dict, List, Optional

from . import (
    AuthorizationGrant,
    AuthorizationRequest,
    GrantState,
)
from .claims import GrantClaim, file_lock
from .identity import PrincipalIdentity, PrincipalRole, TrustLevel

#: Where the authorization store lives by default.
DEFAULT_STORE_PATH = Path.home() / ".config" / "memassure" / "authorization.json"

#: The on-disk schema version.
STORE_VERSION = "1.0"


class AuthorizationStore:
    """A file-backed store of authorization requests and grants."""

    def __init__(self, path: Optional[Path] = None) -> None:
        """Create the store.

        Args:
            path: where to keep the file. Defaults to the user scope.
        """
        self.path = Path(path) if path else DEFAULT_STORE_PATH
        #: The lock file that serialises claim operations across
        #: processes. A claim must be atomic, and an in-process lock is
        #: not enough: two CLI invocations are two processes.
        self.lock_path = self.path.with_name(self.path.name + ".lock")

    # ── reading ──────────────────────────────────────────────────────────
    def _load(self) -> Dict[str, Any]:
        """Read the store, tolerating a missing or corrupt file."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"version": STORE_VERSION, "requests": [], "grants": [],
                    "claims": []}
        if not isinstance(data, dict):
            return {"version": STORE_VERSION, "requests": [], "grants": [],
                    "claims": []}
        data.setdefault("version", STORE_VERSION)
        data.setdefault("requests", [])
        data.setdefault("grants", [])
        data.setdefault("claims", [])
        return data

    def _save(self, data: Dict[str, Any]) -> None:
        """Write the store atomically at 0600."""
        from memassure.core.contracts.store import atomic_write_text

        payload = json.dumps(data, indent=2, ensure_ascii=False, default=str) + "\n"
        atomic_write_text(self.path, payload, mode=0o600)

    # ── requests ─────────────────────────────────────────────────────────
    def save_request(self, request: AuthorizationRequest) -> None:
        """Persist a request."""
        data = self._load()
        data["requests"] = [
            r for r in data["requests"] if r.get("request_id") != request.request_id
        ]
        data["requests"].append(request.to_dict())
        self._save(data)

    def load_request(self, request_id: str) -> Optional[AuthorizationRequest]:
        """Load a request by id."""
        for entry in self._load()["requests"]:
            if entry.get("request_id") == request_id:
                return _request_from_dict(entry)
        return None

    def list_requests(self) -> List[AuthorizationRequest]:
        """Every stored request."""
        return [
            _request_from_dict(entry) for entry in self._load()["requests"]
        ]

    # ── grants ───────────────────────────────────────────────────────────
    def save_grant(self, grant: AuthorizationGrant) -> None:
        """Persist a grant."""
        data = self._load()
        data["grants"] = [
            g for g in data["grants"] if g.get("grant_id") != grant.grant_id
        ]
        data["grants"].append(grant.to_dict())
        self._save(data)

    def load_grant(self, grant_id: str) -> Optional[AuthorizationGrant]:
        """Load a grant by id."""
        for entry in self._load()["grants"]:
            if entry.get("grant_id") == grant_id:
                return _grant_from_dict(entry)
        return None

    def list_grants(self) -> List[AuthorizationGrant]:
        """Every stored grant."""
        return [_grant_from_dict(entry) for entry in self._load()["grants"]]

    def update_grant(self, grant: AuthorizationGrant) -> None:
        """Write a grant's current state back (use count, consumed, ...)."""
        self.save_grant(grant)

    # ── claims ──────────────────────────────────────────────────────────
    def claim(
        self,
        grant_id: str,
        *,
        operation_id: str,
        idempotency_key: str,
        claimed_by: str = "",
        lease_seconds: int = 300,
    ) -> Optional[GrantClaim]:
        """Atomically claim a grant for execution.

        The read-modify-write happens under a cross-process file lock, so
        two processes racing for the same single-use grant produce
        exactly one claim. The loser gets ``None``.

        Args:
            grant_id: the grant to claim.
            operation_id: the operation the claim is for.
            idempotency_key: the key that identifies this work.
            claimed_by: who is claiming.
            lease_seconds: how long the claim lease is held.

        Returns:
            The claim, or ``None`` when the grant could not be claimed.
        """
        import time as _time

        with file_lock(self.lock_path):
            data = self._load()
            grants = data.setdefault("grants", [])
            claims = data.setdefault("claims", [])

            for entry in grants:
                if entry.get("grant_id") != grant_id:
                    continue

                state = entry.get("state", GrantState.ISSUED.value)
                if state != GrantState.ISSUED.value:
                    return None

                # A *completed* claim for the same idempotency key means
                # this is a repeat of work that already produced its side
                # effect. It must not run twice.
                #
                # A *released* claim is different: the side effect did NOT
                # happen, so the work is legitimately retryable under the
                # same key (REV-003-P1-001). Blocking it would strand the
                # grant -- the grant is ISSUED again but can never be
                # claimed with the key it was first claimed under.
                #
                # An *expired* claim does not block the retry either, but
                # for a different reason: by the time the claim expired,
                # the grant was moved to INDETERMINATE, and the state
                # whitelist above already refuses it. The retry only
                # becomes possible after an explicit resolution that
                # concluded the side effect did *not* happen
                # (REV-006-P0-001). Without that resolution the grant is
                # unreachable, so the expired claim can never enable a
                # duplicate side effect.
                for claim in claims:
                    if (
                        claim.get("grant_id") == grant_id
                        and claim.get("idempotency_key") == idempotency_key
                        and claim.get("outcome") != "released"
                        and claim.get("outcome") != "expired"
                        and not claim.get("released")
                        and not claim.get("expired")
                    ):
                        return None

                claim = GrantClaim(
                    claim_id=f"claim_{uuid.uuid4().hex}",
                    grant_id=grant_id,
                    operation_id=operation_id,
                    idempotency_key=idempotency_key,
                    claimed_by=claimed_by,
                    claimed_at=_time.strftime(
                        "%Y-%m-%dT%H:%M:%SZ", _time.gmtime()
                    ),
                    lease_expires_at=_time.strftime(
                        "%Y-%m-%dT%H:%M:%SZ",
                        _time.gmtime(_time.time() + lease_seconds),
                    ),
                )
                entry["state"] = GrantState.RESERVED.value
                entry["claimed_at"] = claim.claimed_at
                entry["claim_id"] = claim.claim_id
                entry["idempotency_key"] = idempotency_key
                # ``attempts`` counts how many times the grant was
                # claimed; ``uses`` counts how many times a side effect
                # actually completed. A released claim increments only
                # the former, so a retried grant is not mistaken for a
                # spent one (REV-003-P1-001).
                entry["attempts"] = int(entry.get("attempts", 0) or 0) + 1
                claims.append(claim.to_dict())
                self._save(data)
                return claim
            return None

    def complete_claim(
        self,
        claim_id: str,
        *,
        outcome: str = "succeeded",
        grant_state: str = "consumed",
    ) -> bool:
        """Finish a claim, moving the grant to its terminal state.

        A successful completion increments the grant's ``uses`` -- the
        count of *completed side effects*. A claim that was released
        (the side effect did not happen) does not, and neither does a
        failed completion, because neither produced a side effect that
        must not be repeated (REV-003-P1-001).
        """
        with file_lock(self.lock_path):
            data = self._load()
            found = False
            side_effect_completed = outcome == "succeeded"
            for claim in data.get("claims", []):
                if claim.get("claim_id") == claim_id:
                    claim["completed"] = True
                    claim["outcome"] = outcome
                    found = True
            for entry in data.get("grants", []):
                if entry.get("claim_id") == claim_id:
                    entry["state"] = grant_state
                    entry["completed_at"] = _now_iso()
                    if side_effect_completed:
                        entry["uses"] = int(entry.get("uses", 0) or 0) + 1
                    found = True
            if found:
                self._save(data)
            return found

    def release_claim(self, claim_id: str, *, reason: str = "") -> bool:
        """Release a claim without consuming the grant.

        This is the failure path: the side effect did not happen, so the
        grant goes back to ``ISSUED`` and may be claimed again -- under
        a new claim, and with the same idempotency key, because the work
        it describes was never performed.

        The released claim is marked ``released`` so that it does not
        block the retry (REV-003-P1-001). The grant's ``uses`` count is
        **not** touched: ``uses`` counts completed side effects, and
        there was none.
        """
        with file_lock(self.lock_path):
            data = self._load()
            found = False
            for claim in data.get("claims", []):
                if claim.get("claim_id") == claim_id:
                    claim["completed"] = True
                    claim["outcome"] = "released"
                    claim["released"] = True
                    claim["release_reason"] = reason
                    found = True
            for entry in data.get("grants", []):
                if entry.get("claim_id") == claim_id:
                    entry["state"] = GrantState.ISSUED.value
                    entry.pop("claim_id", None)
                    # The claim is no longer held, so the grant is not
                    # bound to it.
                    entry.pop("idempotency_key", None)
                    found = True
            if found:
                self._save(data)
            return found

    def recover_expired_lease(self, grant_id: str) -> bool:
        """Recover a grant whose claim lease has expired.

        The holder's process died while holding the grant. The lease
        time decides, deterministically: once it has passed, the stale
        claim is recorded as ``expired``.

        REV-006-P0-001: the grant does **not** go back to ``ISSUED``.
        The side effect may have happened before the holder died, and
        silently reclaiming the grant would let the same work run a
        second time -- a duplicate side effect. The grant moves to
        :attr:`GrantState.INDETERMINATE`, which no execution path may
        act on, and it leaves that state only through an explicit
        resolution (see :meth:`resolve_indeterminate`).

        The original claim and its idempotency key are **kept**: they
        are what the operator verifies against, and what proves which
        work is in doubt.

        Args:
            grant_id: the grant to recover.

        Returns:
            True when the grant was recovered, False when it was not
            held by an expired claim.
        """
        with file_lock(self.lock_path):
            data = self._load()
            for entry in data.get("grants", []):
                if entry.get("grant_id") != grant_id:
                    continue
                state = entry.get("state", GrantState.ISSUED.value)
                if state not in (
                    GrantState.RESERVED.value,
                    GrantState.EXECUTING.value,
                ):
                    return False
                held_claim_id = entry.get("claim_id")
                if not _lease_expired(data, held_claim_id):
                    return False
                _mark_claim_expired(data, held_claim_id)
                # The outcome of the side effect is unknown. The grant
                # is not reclaimable, and it keeps its claim binding so
                # the resolution can be made against the exact work
                # that is in doubt.
                entry["state"] = GrantState.INDETERMINATE.value
                entry["indeterminate_at"] = _now_iso()
                entry["indeterminate_reason"] = (
                    "the claim lease expired while the grant was held; "
                    "the side effect may or may not have happened"
                )
                self._save(data)
                return True
            return False

    def resolve_indeterminate(
        self,
        grant_id: str,
        *,
        side_effect_happened: bool,
        verified_by: str,
        reason: str = "",
    ) -> bool:
        """Resolve a grant that is in :attr:`GrantState.INDETERMINATE`.

        This is the *only* way out of the indeterminate state, and it
        is an explicit, recorded act: somebody verified out of band
        what actually happened.

        * ``side_effect_happened=True`` -- the side effect **did**
          happen. The grant is ``CONSUMED`` and its use count is
          incremented: the work is spent and must not run again.
        * ``side_effect_happened=False`` -- the side effect did **not**
          happen. The grant returns to ``ISSUED`` and the work is
          legitimately retryable. Its use count is untouched, because
          no side effect was produced.

        Args:
            grant_id: the grant to resolve.
            side_effect_happened: what the verification concluded.
            verified_by: who verified it. Never empty: an
                unattributed resolution is not a resolution.
            reason: the audit detail.

        Returns:
            True when the grant was resolved, False when it was not in
            the indeterminate state or the verification was unattributed.
        """
        if not verified_by:
            return False
        with file_lock(self.lock_path):
            data = self._load()
            for entry in data.get("grants", []):
                if entry.get("grant_id") != grant_id:
                    continue
                if entry.get("state") != GrantState.INDETERMINATE.value:
                    return False
                # The claim this resolution is about. It is captured
                # before the binding is cleared, so the resolution is
                # attributed to exactly this claim and not to some
                # other expired claim in the store.
                resolved_claim_id = entry.get("claim_id")
                if side_effect_happened:
                    entry["state"] = GrantState.CONSUMED.value
                    entry["uses"] = int(entry.get("uses", 0) or 0) + 1
                else:
                    entry["state"] = GrantState.ISSUED.value
                    entry.pop("claim_id", None)
                    entry.pop("idempotency_key", None)
                entry["completed_at"] = _now_iso()
                entry["resolution"] = {
                    "side_effect_happened": bool(side_effect_happened),
                    "verified_by": verified_by,
                    "reason": reason,
                    "resolved_at": _now_iso(),
                }
                # The claim's own record carries the resolution too, so
                # the audit trail of the claim and the grant agree.
                for claim in data.get("claims", []):
                    if resolved_claim_id and (
                        claim.get("claim_id") == resolved_claim_id
                    ):
                        claim["resolution"] = entry["resolution"]
                self._save(data)
                return True
            return False

    def list_claims(self) -> List[Dict[str, Any]]:
        """Every recorded claim."""
        return list(self._load().get("claims", []))

    def get_claim(self, claim_id: str) -> Optional[Dict[str, Any]]:
        """One claim by id."""
        for claim in self.list_claims():
            if claim.get("claim_id") == claim_id:
                return claim
        return None


def _lease_expired(data: Dict[str, Any], claim_id: Optional[str]) -> bool:
    """Whether the claim holding a grant has an expired lease.

    A claim with no lease expiry cannot expire: it is held until it is
    released or completed. An expired lease means the holder is gone
    (the process died), and the grant may be reclaimed.

    Args:
        data: the loaded store.
        claim_id: the claim holding the grant.

    Returns:
        True when the lease has passed.
    """
    if not claim_id:
        return False
    import time as _time

    now = _time.time()
    for claim in data.get("claims", []):
        if claim.get("claim_id") != claim_id:
            continue
        if claim.get("completed") and claim.get("outcome") != "expired":
            # A completed claim is not a live lease.
            return False
        expires = _parse_iso(claim.get("lease_expires_at"))
        if expires is None:
            return False
        return expires < now
    return False


def _mark_claim_expired(data: Dict[str, Any], claim_id: Optional[str]) -> None:
    """Record that a claim's lease expired and the grant was reclaimed.

    The claim is marked ``expired`` rather than ``released``: the
    side effect may or may not have happened before the process died,
    so the work must not be treated as a clean retry under the same
    idempotency key.
    """
    if not claim_id:
        return
    for claim in data.get("claims", []):
        if claim.get("claim_id") == claim_id:
            claim["completed"] = True
            claim["outcome"] = "expired"
            claim["expired"] = True


def _request_from_dict(data: Dict[str, Any]) -> AuthorizationRequest:
    """Rebuild a request from its stored form.

    The plan is restored so that the request's digest is the digest that
    was approved. Without it the digest would be computed over an empty
    plan and every re-approval would bind to a different plan.
    """
    request = AuthorizationRequest(
        operation_id=data.get("operation_id", ""),
        operation_type=data.get("operation_type", ""),
        target_id=data.get("target_id", ""),
        allowed_scope=list(data.get("allowed_scope", []) or []),
        plan=data.get("plan", {}) or {},
        requester=_principal_from_dict(data.get("requester")),
        justification=data.get("justification", ""),
        request_id=data.get("request_id", ""),
        created_at=data.get("created_at", ""),
    )
    request.state = _state(data.get("state", "requested"))
    return request


def _grant_from_dict(data: Dict[str, Any]) -> AuthorizationGrant:
    """Rebuild a grant from its stored form.

    The claim binding is restored too: ``claim_id``,
    ``idempotency_key`` and ``bind_operation_id`` are what tie a grant
    to the work it was claimed for. Dropping them on reload would make
    a reloaded grant look unclaimed, which is how an expired lease
    could look like a fresh grant (REV-006-P0-001).
    """
    grant = AuthorizationGrant(
        grant_id=data.get("grant_id", ""),
        request_id=data.get("request_id", ""),
        operation_id=data.get("operation_id", ""),
        operation_type=data.get("operation_type", ""),
        target_id=data.get("target_id", ""),
        allowed_scope=list(data.get("allowed_scope", []) or []),
        plan_digest=data.get("plan_digest", ""),
        approver=_principal_from_dict(data.get("approver")),
        approval_source=data.get("approval_source", ""),
        issued_at=data.get("issued_at", ""),
        expires_at=data.get("expires_at"),
        max_uses=int(data.get("max_uses", 1) or 1),
        uses=int(data.get("uses", 0) or 0),
        attempts=int(data.get("attempts", 0) or 0),
        claim_id=data.get("claim_id"),
        claimed_at=data.get("claimed_at"),
        idempotency_key=data.get("idempotency_key"),
        bind_operation_id=bool(data.get("bind_operation_id", True)),
        indeterminate_at=data.get("indeterminate_at"),
        indeterminate_reason=str(data.get("indeterminate_reason", "") or ""),
        resolution=_resolution_from_dict(data.get("resolution")),
    )
    grant.state = _state(data.get("state", "issued"))
    return grant


def _resolution_from_dict(value: Any) -> Optional[Dict[str, Any]]:
    """Rebuild a resolution record from its stored form."""
    if not isinstance(value, dict):
        return None
    return {
        "side_effect_happened": bool(value.get("side_effect_happened", False)),
        "verified_by": str(value.get("verified_by", "") or ""),
        "reason": str(value.get("reason", "") or ""),
        "resolved_at": str(value.get("resolved_at", "") or ""),
    }


def _now_iso() -> str:
    """The current UTC time in the audit timestamp format."""
    import time

    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _parse_iso(value: Optional[str]) -> Optional[float]:
    """Parse an ISO-8601 UTC timestamp into a POSIX timestamp.

    Returns None when the value is absent or unparsable. An
    unparsable timestamp is treated as "no expiry" by the caller: an
    unparsable lease must not silently free a held grant.
    """
    if not value:
        return None
    import time

    try:
        return (
            time.mktime(time.strptime(value, "%Y-%m-%dT%H:%M:%SZ"))
            - time.timezone
        )
    except (ValueError, TypeError):
        return None


def _principal_from_dict(data: Any) -> Optional[PrincipalIdentity]:
    """Rebuild a principal from its audit record.

    The audit record is enough to restore the principal's *identity* and
    its *trust level*, which is what the store needs to keep the
    separation-of-duties check working across processes. The
    verification context is restored as well, so a restored principal is
    not silently downgraded to untrusted.
    """
    if not isinstance(data, dict):
        return None

    verification = None
    raw_verification = data.get("verification")
    if isinstance(raw_verification, dict):
        from .identity import VerificationContext

        verification = VerificationContext(
            mechanism=str(raw_verification.get("mechanism", "none")),
            verified_at=str(raw_verification.get("verified_at", "")),
            context_digest=str(raw_verification.get("context_digest", "")),
            details=dict(raw_verification.get("details", {}) or {}),
        )

    roles = []
    for role in data.get("roles", []) or []:
        try:
            roles.append(PrincipalRole(role))
        except ValueError:
            continue

    try:
        trust_level = TrustLevel(data.get("trust_level", "untrusted"))
    except ValueError:
        trust_level = TrustLevel.UNTRUSTED

    return PrincipalIdentity(
        principal_id=str(data.get("principal_id", "unknown")),
        display_name=str(data.get("display_name", "")),
        roles=tuple(roles),
        trust_level=trust_level,
        verification=verification,
    )


def _state(value: str) -> GrantState:
    """Parse a stored state name, defaulting to the safe value."""
    try:
        return GrantState(value)
    except ValueError:
        return GrantState.REQUESTED


__all__ = ["AuthorizationStore", "DEFAULT_STORE_PATH", "STORE_VERSION"]
