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
from contextlib import contextmanager
from pathlib import Path
import uuid
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from . import (
    AuthorizationGrant,
    AuthorizationRequest,
    GrantState,
)
from .claims import GrantClaim, file_lock
from .identity import PrincipalIdentity, PrincipalRole, TrustLevel

#: The on-disk schema version of the authorization store. Bumped whenever
#: the persisted layout changes; a store whose version does not match is
#: refused rather than silently reset (REV-008-F05).
STORE_SCHEMA_VERSION = "1.1"

#: The version every grant is forced to during the 1.0 -> 1.1 migration.
#:
#: The migration *forces* this value rather than defaulting it: a 1.0
#: store may already carry ``version: 0`` on some grants, and a stale
#: in-memory grant carrying version 0 would then still satisfy the
#: compare-and-swap check and could overwrite the migrated state
#: (REV-008-F01).
MIGRATED_GRANT_VERSION = 1


class AuthorizationStoreError(RuntimeError):
    """The authorization store cannot be safely used.

    Raised for corrupt files, permission errors, schema mismatches and
    other conditions where returning an empty state would hide data loss
    and could resurrect a revoked or consumed grant.
    """


class CorruptStoreError(AuthorizationStoreError):
    """The authorization store file is unreadable or structurally invalid."""


class SchemaMismatchError(AuthorizationStoreError):
    """The authorization store schema version is not the one expected."""


#: Where the authorization store lives by default.
DEFAULT_STORE_PATH = Path.home() / ".config" / "limu" / "authorization.json"

#: The on-disk schema version.
STORE_VERSION = "1.0"

#: The persisted grant state machine. Stricter than
#: limu.core.authorization.claims.GRANT_TRANSITIONS on purpose:
#: EXECUTING -> RESERVED (lease reclaim without verification) is refused,
#: and RESERVED -> CONSUMED/FAILED is only reachable through complete_claim
#: after EXECUTING. Terminal states have no outgoing edges, so a
#: consumed/failed/revoked/expired grant can never be reactivated by a
#: release or a retry (REV-007-F04).
GRANT_TRANSITIONS: Dict[str, FrozenSet[str]] = {
    GrantState.ISSUED.value: frozenset(
        {
            GrantState.RESERVED.value,
            GrantState.REVOKED.value,
            GrantState.EXPIRED.value,
        }
    ),
    GrantState.RESERVED.value: frozenset(
        {
            GrantState.EXECUTING.value,
            # A release is legal only while the claim has provably not
            # reached the side effect: the grant is still RESERVED and no
            # execution marker exists. Once EXECUTING, only an explicit
            # resolution may leave the grant.
            GrantState.ISSUED.value,
        }
    ),
    GrantState.EXECUTING.value: frozenset(
        {
            GrantState.CONSUMED.value,
            GrantState.FAILED.value,
            GrantState.INDETERMINATE.value,
        }
    ),
    GrantState.INDETERMINATE.value: frozenset(
        {
            GrantState.CONSUMED.value,
            GrantState.ISSUED.value,
        }
    ),
    GrantState.CONSUMED.value: frozenset(),
    GrantState.FAILED.value: frozenset(),
    GrantState.REVOKED.value: frozenset(),
    GrantState.EXPIRED.value: frozenset(),
}


def _transition(entry: Dict[str, Any], new_state: GrantState) -> bool:
    """Move one stored grant to *new_state* if the transition is legal.

    Returns False (without touching the entry) when the grant is in a
    terminal state or the move is not in :data:`GRANT_TRANSITIONS`.
    """
    current = entry.get("state", GrantState.ISSUED.value)
    allowed = GRANT_TRANSITIONS.get(current, frozenset())
    if new_state.value not in allowed:
        return False
    entry["state"] = new_state.value
    return True


def _store_inventory(data: Dict[str, Any]) -> Dict[str, Any]:
    """A comparable summary of what a store holds.

    The migration must not lose or alter anything, so the counts and
    the states of the requests, grants and claims are compared before
    and after it (REV-008-F05). The grant *version* is deliberately
    excluded: the migration is what changes it.
    """
    return {
        "requests": len(data.get("requests", []) or []),
        "grants": len(data.get("grants", []) or []),
        "claims": len(data.get("claims", []) or []),
        "request_states": sorted(
            str(entry.get("state", "")) for entry in data.get("requests", []) or []
        ),
        "grant_states": sorted(
            str(entry.get("state", "")) for entry in data.get("grants", []) or []
        ),
        "claim_outcomes": sorted(
            str(entry.get("outcome", "")) for entry in data.get("claims", []) or []
        ),
    }


class AuthorizationStore:
    """A file-backed store of authorization requests and grants."""

    def __init__(self, path: Optional[Path] = None) -> None:
        """Create the store.

        Args:
            path: where to keep the file. Defaults to the user scope.
        """
        if path is not None:
            self.path = Path(path)
        else:
            from limu.core.contracts.store import default_layout

            self.path = default_layout().authorization_file()
        #: The lock file that serialises claim operations across
        #: processes. A claim must be atomic, and an in-process lock is
        #: not enough: two CLI invocations are two processes.
        self.lock_path = self.path.with_name(self.path.name + ".lock")

    # ── reading ──────────────────────────────────────────────────────────
    def _load_unlocked(self) -> Dict[str, Any]:
        """Read the store *without* taking the store lock.

        REV-009-F005: this is the inner read. It is only safe to call
        while the caller already holds the cross-process lock -- that
        is what makes a read-modify-write atomic. Calling it without
        the lock is a data race: the migration may write the file
        while another process is reading it, and the reader may write
        back a version that predates the migration.

        The public read methods take the lock and call this.

        Returns the stored data when the file exists and parses.

        Raises:
            CorruptStoreError: the file exists but is not valid JSON, or
                is unreadable for permission/OS reasons.
            SchemaMismatchError: the file parses but carries an
                unsupported schema version.
        """
        if not self.path.exists():
            return {
                "version": STORE_SCHEMA_VERSION,
                "requests": [],
                "grants": [],
                "claims": [],
            }
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise CorruptStoreError(
                f"the authorization store at {self.path} is unreadable: {exc}"
            ) from exc
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise CorruptStoreError(
                f"the authorization store at {self.path} is corrupt "
                f"(invalid JSON): {exc}. "
                f"Back the file up and restore a known-good copy before "
                f"resuming authorization operations."
            ) from exc
        if not isinstance(data, dict):
            raise CorruptStoreError(
                f"the authorization store at {self.path} does not contain "
                f"a JSON object; refusing to reset it to an empty state."
            )
        version = data.get("version")
        if version is not None and version != STORE_SCHEMA_VERSION:
            if version == "1.0":
                # In-place 1.0 -> 1.1 migration: preserve every request,
                # grant and claim, force every stored grant to version 1
                # (the first versioned state), and persist under the new
                # schema. The original file is backed up before being
                # overwritten (REV-008-F05).
                #
                # The version is *forced*, not defaulted: a 1.0 store may
                # already carry ``version: 0`` on some grants, and
                # ``setdefault`` would leave that zero in place. A stale
                # in-memory grant carrying version 0 would then still
                # satisfy the CAS check and could overwrite the
                # migrated state (REV-008-F01).
                #
                # The migration preserves every request, grant, claim and
                # their states; the counts are verified before the
                # migrated store is written, so a lossy migration is
                # refused rather than silently accepted (REV-008-F05).
                before = _store_inventory(data)
                self._migrate_10_to_11(data, raw)
                data["version"] = STORE_SCHEMA_VERSION
                for grant_entry in data.get("grants", []):
                    grant_entry["version"] = MIGRATED_GRANT_VERSION
                after = _store_inventory(data)
                if before != after:
                    raise CorruptStoreError(
                        f"the 1.0 -> 1.1 migration of {self.path} would "
                        f"change the store contents ({before} -> {after}); "
                        f"the migration was refused. The original file and "
                        f"its backup are intact."
                    )
                # Persist the migrated store. Without this the file on
                # disk stays at 1.0 and every read would migrate again --
                # the forced version would never be durable, and the
                # store would keep accumulating backups (REV-008-F05).
                self._save(data)
                return data
            raise SchemaMismatchError(
                f"the authorization store at {self.path} declares schema "
                f"version {version!r}, but this code expects "
                f"{STORE_SCHEMA_VERSION!r}. Refusing to reset; migrate "
                f"the store first."
            )
        data.setdefault("version", STORE_SCHEMA_VERSION)
        data.setdefault("requests", [])
        data.setdefault("grants", [])
        data.setdefault("claims", [])
        return data

    def _load(self) -> Dict[str, Any]:
        """Read the store under the cross-process lock.

        REV-009-F005: the migration is a *write*, so it may only happen
        while the store lock is held. The previous implementation
        migrated inside the unlocked read path, so two processes could
        both read the 1.0 store, both migrate it, and one could
        overwrite the other's grants, claims or revocations.

        The public read methods call this, so every read that could
        trigger a migration takes the lock.
        """
        with file_lock(self.lock_path):
            return self._load_unlocked()

    @contextmanager
    def _transaction(self):
        """A cross-process read-modify-write transaction on the store.

        Holds :attr:`lock_path` for the whole block, loads the store once,
        yields the mutable data structure, and saves it atomically on exit.
        Every writer (``save_request``, ``save_grant``, ``update_grant``,
        claim/approve/revoke/resolve) must use this so that two processes
        cannot interleave read-modify-write cycles and resurrect a grant
        that another process has already reserved or consumed.

        The store is only persisted when the block completes normally; if
        the block raises, the in-memory changes are discarded and the
        on-disk file is left untouched.
        """
        with file_lock(self.lock_path):
            data = self._load_unlocked()
            committed = False
            try:
                yield data
                committed = True
            finally:
                if committed:
                    self._save(data)

    def _save(self, data: Dict[str, Any]) -> None:
        """Write the store atomically at 0600."""
        from limu.core.contracts.store import atomic_write_text

        payload = json.dumps(data, indent=2, ensure_ascii=False, default=str) + "\n"
        atomic_write_text(self.path, payload, mode=0o600)

    def _migrate_10_to_11(self, data: Dict[str, Any], raw: str) -> None:
        """Back up a 1.0 store file before it is overwritten by the 1.1 schema.

        The backup keeps the original bytes next to the store so the
        operator can inspect or restore it if the migration ever needs to
        be rolled back.

        The backup is security infrastructure for the authorization
        store, so it is not allowed to degrade into a warning:

        * the file is created with exclusive access (``O_EXCL``) and
          0600 permissions from the start, so a backup can never
          overwrite an existing one or be briefly world-readable;
        * the name carries a nanosecond-resolution component and a
          random suffix, so two migrations in the same second cannot
          collide;
        * the contents are flushed and fsynced, so the backup is durable
          before the store is overwritten;
        * a failure to create the backup aborts the migration, leaving
          the original store untouched.

        Args:
            data: the parsed 1.0 store. It is not modified here.
            raw: the original file bytes, exactly as read.

        Raises:
            OSError: the backup could not be created or written. The
                caller aborts the migration; the original store is not
                overwritten.
        """
        import os as _os
        import time as _time
        import uuid as _uuid

        stamp = _time.strftime("%Y%m%dT%H%M%S", _time.gmtime())
        nanos = _time.time_ns() % 1_000_000_000
        backup_path = self.path.with_name(
            f"{self.path.name}.bak-{stamp}-{nanos:09d}-{_uuid.uuid4().hex[:8]}"
        )

        # O_EXCL so an existing backup is never overwritten; 0600 from
        # the start so the backup is never briefly readable by others.
        fd = _os.open(
            str(backup_path),
            _os.O_CREAT | _os.O_EXCL | _os.O_WRONLY,
            0o600,
        )
        try:
            payload = raw.encode("utf-8")
            written = 0
            while written < len(payload):
                written += _os.write(fd, payload[written:])
            # Durability before the store is overwritten: the backup has
            # to survive a crash that follows the migration.
            _os.fsync(fd)
        finally:
            _os.close(fd)

        # Verify the backup is readable back and byte-identical before
        # the caller overwrites the store.
        try:
            written_back = backup_path.read_bytes()
        except OSError as exc:
            raise OSError(
                f"the authorization store backup at {backup_path} could not "
                f"be read back: {exc}; the migration was aborted and the "
                f"original store is unchanged"
            ) from exc
        if written_back != payload:
            raise OSError(
                f"the authorization store backup at {backup_path} does not "
                f"match the original file; the migration was aborted and "
                f"the original store is unchanged"
            )

    # ── requests ─────────────────────────────────────────────────────────
    def save_request(self, request: AuthorizationRequest) -> None:
        """Persist a request.

        The read-modify-write happens under the store's cross-process
        lock so that a concurrent ``save_grant`` cannot overwrite this
        request's effects (REV-008-F01).
        """
        with self._transaction() as data:
            data["requests"] = [
                r for r in data["requests"] if r.get("request_id") != request.request_id
            ]
            data["requests"].append(request.to_dict())

    def load_request(self, request_id: str) -> Optional[AuthorizationRequest]:
        """Load a request by id."""
        for entry in self._load()["requests"]:
            if entry.get("request_id") == request_id:
                return _request_from_dict(entry)
        return None

    def list_requests(self) -> List[AuthorizationRequest]:
        """Every stored request."""
        return [_request_from_dict(entry) for entry in self._load()["requests"]]

    # ── grants ───────────────────────────────────────────────────────────
    def save_grant(self, grant: AuthorizationGrant) -> None:
        """Persist a grant.

        The write happens under the store's cross-process lock. A grant
        that already exists in the store is only overwritten when the
        in-memory :attr:`AuthorizationGrant.version` matches the stored
        version (compare-and-swap); otherwise the save is refused so that
        a stale in-memory grant cannot resurrect an older state
        (REV-008-F01).

        The version check is unconditional: a stored version of ``0`` is
        still a version that must match. A grant whose in-memory version
        is ``0`` can only overwrite a stored grant whose version is also
        ``0``; once a grant has been saved at least once, its stored
        version is ``>=1`` and a stale in-memory copy can no longer
        resurrect it.
        """
        with self._transaction() as data:
            existing_idx = None
            for i, entry in enumerate(data.get("grants", [])):
                if entry.get("grant_id") == grant.grant_id:
                    existing_idx = i
                    break

            if existing_idx is not None:
                existing = data["grants"][existing_idx]
                stored_version = int(existing.get("version", 0) or 0)
                # Unconditional CAS: version=0 is a real version, not a
                # skip flag. A stale in-memory grant (version=0) cannot
                # overwrite a stored grant whose version has been bumped
                # by a concurrent claim/complete/revoke/etc.
                if grant.version != stored_version:
                    raise AuthorizationStoreError(
                        f"grant {grant.grant_id} is at stored version "
                        f"{stored_version}, but the in-memory grant carries "
                        f"version {grant.version}; refusing to overwrite a "
                        f"newer state (CAS failed)"
                    )
                grant.version = stored_version + 1
            else:
                grant.version = 1

            data["grants"] = [
                g for g in data.get("grants", []) if g.get("grant_id") != grant.grant_id
            ]
            data["grants"].append(grant.to_dict())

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
        """Write a grant's current state back (use count, consumed, ...).

        Delegates to :meth:`save_grant`, so it inherits the same
        cross-process lock and CAS version check (REV-008-F01).
        """
        self.save_grant(grant)

    def approve_request(
        self, request_id: str, grant: AuthorizationGrant
    ) -> Tuple[AuthorizationGrant, bool]:
        """Atomically approve a request and persist its grant.

        The request state check, the grant write and the request write
        happen under one lock and one atomic replace, so two approvers
        cannot both mint a grant for one request (REV-007-F05). A repeat
        approval of an already-approved request returns the stored grant
        and False -- idempotent, not a second authorization.

        Returns:
            ``(grant, created)``. ``created`` is False when the request
            was already approved (the stored grant is returned) or is
            not in a state that can be approved; the caller must then
            deny or return the existing grant.
        """
        with file_lock(self.lock_path):
            data = self._load_unlocked()
            request = next(
                (
                    entry
                    for entry in data.get("requests", [])
                    if entry.get("request_id") == request_id
                ),
                None,
            )
            if request is None:
                raise KeyError(f"unknown authorization request: {request_id}")
            if request.get("state") == GrantState.APPROVED.value:
                existing = next(
                    (
                        entry
                        for entry in data.get("grants", [])
                        if entry.get("request_id") == request_id
                    ),
                    None,
                )
                if existing is None:
                    return grant, False
                return _grant_from_dict(existing), False
            if request.get("state") != GrantState.REQUESTED.value:
                return grant, False

            request["state"] = GrantState.APPROVED.value
            existing_idx = None
            for i, entry in enumerate(data.get("grants", [])):
                if entry.get("grant_id") == grant.grant_id:
                    existing_idx = i
                    break
            if existing_idx is not None:
                existing = data["grants"][existing_idx]
                stored_version = int(existing.get("version", 0) or 0)
                if grant.version != stored_version:
                    raise AuthorizationStoreError(
                        f"grant {grant.grant_id} is at stored version "
                        f"{stored_version}, but the in-memory grant carries "
                        f"version {grant.version}; refusing to overwrite a "
                        f"newer state (CAS failed)"
                    )
                grant.version = stored_version + 1
            else:
                grant.version = 1
            data["grants"] = [
                entry
                for entry in data.get("grants", [])
                if entry.get("grant_id") != grant.grant_id
            ]
            data["grants"].append(grant.to_dict())
            self._save(data)
            return grant, True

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
            data = self._load_unlocked()
            grants = data.setdefault("grants", [])
            claims = data.setdefault("claims", [])

            for entry in grants:
                if entry.get("grant_id") != grant_id:
                    continue

                state = entry.get("state", GrantState.ISSUED.value)
                if state != GrantState.ISSUED.value:
                    return None

                # REV-013-P1-02-FU: separation of duties -- approver
                # must not be the executor who claims the grant.
                entry_approver = entry.get("approver") or {}
                entry_approver_id = entry_approver.get("principal_id", "")
                if claimed_by and entry_approver_id == claimed_by:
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
                    claimed_at=_time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime()),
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
                # Bump the on-disk version so that any concurrent stale
                # in-memory copy of this grant fails CAS when it tries
                # to save (REV-008-F01).
                entry["version"] = int(entry.get("version", 0) or 0) + 1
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

        The grant must be ``EXECUTING``: the claim was started and the
        side effect either completed or is known not to have produced a
        repeatable result. A grant in ``RESERVED`` (never started),
        ``INDETERMINATE`` or any terminal state cannot be completed here;
        those have their own explicit paths. Anything else is a replay
        or a foreign completion and is refused.

        A successful completion increments the grant's ``uses`` -- the
        count of *completed side effects*. A failed completion does not:
        the side effect either did not happen or its outcome is unknown
        and must go through :meth:`mark_indeterminate`, not here.
        """
        target = (
            GrantState.CONSUMED
            if grant_state == GrantState.CONSUMED.value
            else GrantState.FAILED
        )
        if target not in (GrantState.CONSUMED, GrantState.FAILED):
            raise ValueError(f"unsupported completion state {grant_state!r}")
        with file_lock(self.lock_path):
            data = self._load_unlocked()
            claim_exists = any(
                claim.get("claim_id") == claim_id for claim in data.get("claims", [])
            )
            if not claim_exists:
                return False
            changed = False
            for entry in data.get("grants", []):
                if entry.get("claim_id") != claim_id:
                    continue
                # REV-013-P1-04-QA001: INDETERMINATE grants must be
                # resolved explicitly via resolve_indeterminate, not
                # consumed through complete_claim.
                if entry.get("state") == GrantState.INDETERMINATE.value:
                    continue
                if not _transition(entry, target):
                    # Terminal or not-executing: refuse, do not rewrite.
                    continue
                entry["completed_at"] = _now_iso()
                if target is GrantState.CONSUMED:
                    entry["uses"] = int(entry.get("uses", 0) or 0) + 1
                # The terminal grant no longer points at the claim; the
                # claim record remains the audit anchor.
                entry.pop("claim_id", None)
                entry.pop("idempotency_key", None)
                # Bump the on-disk version so that any concurrent stale
                # in-memory copy of this grant fails CAS (REV-008-F01).
                entry["version"] = int(entry.get("version", 0) or 0) + 1
                changed = True
            if not changed:
                return False
            self._save(data)
            return True

    def release_claim(self, claim_id: str, *, reason: str = "") -> bool:
        """Release a claim without consuming the grant.

        This is the *pre-execution* failure path: the claim is still
        ``RESERVED`` and has not reached the side effect, so returning
        the grant to ``ISSUED`` is safe and the work may be retried
        under the same idempotency key.

        Once the grant is ``EXECUTING`` (the side effect may have
        happened) or in any terminal state, a release is refused and
        returns False: re-activating a consumed, failed or indeterminate
        grant would allow a duplicate side effect (REV-007-F04). Those
        states leave only through :meth:`mark_indeterminate` (outcome
        unknown) or :meth:`resolve_indeterminate` (an explicit,
        attested outcome).
        """
        with file_lock(self.lock_path):
            data = self._load_unlocked()
            claim = None
            for candidate in data.get("claims", []):
                if candidate.get("claim_id") == claim_id:
                    claim = candidate
                    break
            if claim is None:
                return False
            # A completed or expired claim is not releasable: its outcome
            # is not a clean "did not happen".
            if claim.get("completed") and claim.get("outcome") not in (
                None,
                "released",
            ):
                return False
            if claim.get("released") or claim.get("expired"):
                return False

            grant = None
            for entry in data.get("grants", []):
                if entry.get("claim_id") == claim_id:
                    grant = entry
                    break
            if grant is None:
                return False
            # Only a claim that never reached execution may be released.
            # The transition table allows INDETERMINATE -> ISSUED for an
            # explicit resolution, so the state check here is what keeps
            # release from being used as a resolution shortcut
            # (REV-007-F04).
            if grant.get("state") != GrantState.RESERVED.value:
                return False
            if not _transition(grant, GrantState.ISSUED):
                return False

            grant["completed_at"] = _now_iso()
            grant.pop("claim_id", None)
            # The claim is no longer held, so the grant is not bound to it.
            grant.pop("idempotency_key", None)
            # Bump the on-disk version so that any concurrent stale
            # in-memory copy of this grant fails CAS (REV-008-F01).
            grant["version"] = int(grant.get("version", 0) or 0) + 1
            claim["completed"] = True
            claim["outcome"] = "released"
            claim["released"] = True
            claim["release_reason"] = reason
            self._save(data)
            return True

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
            data = self._load_unlocked()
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
                # Bump the on-disk version so that any concurrent stale
                # in-memory copy of this grant fails CAS (REV-008-F01).
                entry["version"] = int(entry.get("version", 0) or 0) + 1
                self._save(data)
                return True
            return False

    def revoke_grant(self, grant_id: str, *, by: str = "", reason: str = "") -> bool:
        """Revoke a grant that has not started executing.

        Revocation is a transition from ISSUED or RESERVED to REVOKED.
        An executing, indeterminate, consumed, failed or expired grant
        cannot be revoked through this path: revoking one would hide a
        side effect that may already have happened (REV-007-F04). Those
        states have their own resolution/terminal handling.
        """
        with file_lock(self.lock_path):
            data = self._load_unlocked()
            for entry in data.get("grants", []):
                if entry.get("grant_id") != grant_id:
                    continue
                if entry.get("state") not in (
                    GrantState.ISSUED.value,
                    GrantState.RESERVED.value,
                ):
                    return False
                if not _transition(entry, GrantState.REVOKED):
                    return False
                entry["revoked_at"] = _now_iso()
                entry["revoked_by"] = by
                entry["revoke_reason"] = reason
                # Bump the on-disk version so that any concurrent stale
                # in-memory copy of this grant fails CAS (REV-008-F01).
                entry["version"] = int(entry.get("version", 0) or 0) + 1
                self._save(data)
                return True
            return False

    def begin_execution(self, claim_id: str, *, reason: str = "") -> bool:
        """Mark a reserved claim as executing.

        Called by the executor immediately before the side effect runs.
        The transition ``RESERVED -> EXECUTING`` is the point after which
        a release is no longer legal: the outcome may be unknown. It is
        idempotent when the claim is already executing, and refused for
        any other state (terminal, indeterminate, or an unknown claim).
        """
        with file_lock(self.lock_path):
            data = self._load_unlocked()
            for entry in data.get("grants", []):
                if entry.get("claim_id") != claim_id:
                    continue
                if entry.get("state") == GrantState.EXECUTING.value:
                    return True
                if not _transition(entry, GrantState.EXECUTING):
                    return False
                entry["executing_at"] = _now_iso()
                if reason:
                    entry["execution_reason"] = reason
                # Bump the on-disk version so that any concurrent stale
                # in-memory copy of this grant fails CAS (REV-008-F01).
                entry["version"] = int(entry.get("version", 0) or 0) + 1
                self._save(data)
                return True
            return False

    def mark_indeterminate(self, claim_id: str, *, reason: str) -> bool:
        """Record that a claim's outcome is unknown.

        The grant leaves ``EXECUTING`` for ``INDETERMINATE`` and keeps
        its claim binding so the resolution can be made against the exact
        work in doubt. Only an explicit resolution (:meth:`resolve_indeterminate`
        with a trusted verifier) may leave that state.
        """
        with file_lock(self.lock_path):
            data = self._load_unlocked()
            for entry in data.get("grants", []):
                if entry.get("claim_id") != claim_id:
                    continue
                if entry.get("state") == GrantState.INDETERMINATE.value:
                    return True
                if not _transition(entry, GrantState.INDETERMINATE):
                    return False
                entry["indeterminate_at"] = _now_iso()
                entry["indeterminate_reason"] = reason
                # Bump the on-disk version so that any concurrent stale
                # in-memory copy of this grant fails CAS (REV-008-F01).
                entry["version"] = int(entry.get("version", 0) or 0) + 1
                self._save(data)
                return True
            return False

    def resolve_indeterminate(
        self,
        grant_id: str,
        *,
        side_effect_happened: bool,
        verifier: PrincipalIdentity,
        reason: str = "",
    ) -> bool:
        """Resolve a grant that is in :attr:`GrantState.INDETERMINATE`.

        This is the *only* way out of the indeterminate state, and it
        is an explicit, recorded act: a trusted principal verified out
        of band what actually happened. The verifier is a
        :class:`~limu.core.authorization.identity.PrincipalIdentity`,
        not a free-text label: the service enforces that it is trusted,
        holds the resolver role, and is not the requester or approver.
        The store records the full principal in the resolution so the
        audit trail can be replayed after a restart.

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
            verifier: the trusted principal that verified it.
            reason: the audit detail.

        Returns:
            True when the grant was resolved, False when it was not in
            the indeterminate state or the verifier was unattributed.
        """
        if verifier is None or not verifier.principal_id:
            return False
        with file_lock(self.lock_path):
            data = self._load_unlocked()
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
                # Bump the on-disk version so that any concurrent stale
                # in-memory copy of this grant fails CAS (REV-008-F01).
                entry["version"] = int(entry.get("version", 0) or 0) + 1
                entry["resolution"] = {
                    "side_effect_happened": bool(side_effect_happened),
                    "verified_by": verifier.principal_id,
                    "verifier_principal": verifier.audit_record(),
                    "reason": reason,
                    "resolved_at": _now_iso(),
                }
                # The claim's own record carries the resolution too, so
                # the audit trail of the claim and the grant agree. A
                # resolution to "not executed" must also release the
                # stale claim, otherwise the retry would be refused as
                # "claimed by another execution" (REV-007-F04/F06).
                for claim in data.get("claims", []):
                    if resolved_claim_id and (
                        claim.get("claim_id") == resolved_claim_id
                    ):
                        claim["resolution"] = entry["resolution"]
                        claim["completed"] = True
                        if side_effect_happened:
                            claim["outcome"] = "resolved_consumed"
                        else:
                            claim["outcome"] = "resolved_not_executed"
                            claim["released"] = True
                            claim["release_reason"] = (
                                "resolved: side effect did not happen"
                            )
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
        version=int(data.get("version", 0) or 0),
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
        # Keep the full verifier principal: the audit trail must survive
        # a store reload (REV-007-F06).
        "verifier_principal": value.get("verifier_principal"),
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
        return time.mktime(time.strptime(value, "%Y-%m-%dT%H:%M:%SZ")) - time.timezone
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
