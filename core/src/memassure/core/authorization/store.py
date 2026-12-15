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
from typing import Any, Dict, List, Optional

from . import (
    AuthorizationGrant,
    AuthorizationRequest,
    GrantState,
)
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

    # ── reading ──────────────────────────────────────────────────────────
    def _load(self) -> Dict[str, Any]:
        """Read the store, tolerating a missing or corrupt file."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"version": STORE_VERSION, "requests": [], "grants": []}
        if not isinstance(data, dict):
            return {"version": STORE_VERSION, "requests": [], "grants": []}
        data.setdefault("version", STORE_VERSION)
        data.setdefault("requests", [])
        data.setdefault("grants", [])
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
    """Rebuild a grant from its stored form."""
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
    )
    grant.state = _state(data.get("state", "issued"))
    return grant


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
