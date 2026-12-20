"""Evidence store -- machine-readable proof that something happened.

ADR-006: *validation and delivery rest on structured evidence; a report
is a presentation of evidence.* So the evidence record is the fact and
the report is the rendering. This module owns the fact.

Every evidence record carries (SAD-001 §9.2):

* ``evidence_id``       -- stable identifier.
* ``operation_id``      -- the operation it belongs to.
* ``evidence_type``     -- which of the evidence types it is.
* ``timestamp``         -- when it was produced.
* ``subject``           -- what it is about.
* ``status``            -- the check result it carries.
* ``sanitized_payload`` -- the payload, redacted before it is stored.
* ``source``            -- source/version metadata.
* integrity metadata   -- the content hash, when enabled.

The store keeps its directory at 0700 and every file at 0600, tightens
the mode even when the directory already existed, and writes atomically
so a reader never sees a partial record.

Evidence is written to the *user* scope, never to the scratch directory:
a scratch cleanup must not delete the proof (NEG-036).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from memassure.core.contracts.store import atomic_write_text
from memassure.core.domain.check import CheckResult
from memassure.core.contracts.keyring import (
    KeyringError,
    is_host_protected_file,
    load_keyring,
)
from memassure.core.evidence.mac import verify_mac
from memassure.core.evidence.redaction import (
    RedactionLevel,
    redact_mapping,
)

EVIDENCE_VERSION = "2.0"

#: Evidence ids are single path-safe tokens: no separators, no leading
#: dot, bounded length. This is what keeps a caller-supplied id from
#: turning ``write``/``read`` into a path traversal (REV-007-F07).
_SAFE_EVIDENCE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _is_safe_evidence_id(evidence_id: str) -> bool:
    """Whether *evidence_id* can be used as a single filename component."""
    return bool(_SAFE_EVIDENCE_ID.fullmatch(evidence_id))


#: The evidence types of SAD-001 §9.1.
EVIDENCE_TYPES = (
    "environment",
    "provider",
    "integration",
    "execution",
    "authorization",
    "backup_restore",
    "validation",
)


def timestamp() -> str:
    """Current UTC time in the evidence timestamp format."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _canonical(record: Dict[str, Any]) -> str:
    """Canonical form of a record, used for the content hash."""
    payload = {k: v for k, v in record.items() if k != "record_hash"}
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)


def record_hash(record: Dict[str, Any]) -> str:
    """SHA-256 of a record's canonical form."""
    return hashlib.sha256(_canonical(record).encode("utf-8")).hexdigest()


@dataclass
class EvidenceRecord:
    """One piece of evidence."""

    evidence_id: str
    operation_id: str
    evidence_type: str
    subject: str
    status: CheckResult
    payload: Dict[str, Any] = field(default_factory=dict)
    source: Dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=timestamp)
    record_hash: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        data = {
            "evidence_id": self.evidence_id,
            "evidence_version": EVIDENCE_VERSION,
            "operation_id": self.operation_id,
            "evidence_type": self.evidence_type,
            "timestamp": self.created_at,
            "subject": self.subject,
            "status": self.status.value,
            "sanitized_payload": dict(self.payload),
            "source": dict(self.source),
        }
        if self.record_hash:
            data["record_hash"] = self.record_hash
        return data


class EvidenceStore:
    """Persists evidence records to a controlled directory."""

    def __init__(
        self,
        directory: Optional[Path] = None,
        *,
        redaction_level: RedactionLevel = RedactionLevel.STRICT,
        integrity: bool = True,
        mac_key_path: Optional[Path] = None,
    ) -> None:
        """Create the store.

        Args:
            directory: where to write. Defaults to
                ``~/.config/memassure/evidence``.
            redaction_level: how hard to scrub payloads. Strict by default.
            integrity: whether to stamp and verify a content hash.
            mac_key_path: optional path to the HMAC key that makes record
                authenticity provable (REV-009-R5). When set, written
                records carry a MAC and ``verify`` checks it; the key must
                not live inside *directory* (the writer could replace it).
                When None, verification is integrity-only and says so.
        """
        self.directory = (
            Path(directory)
            if directory
            else (Path.home() / ".config" / "memassure" / "evidence")
        )
        self.redaction_level = redaction_level
        self.integrity = integrity
        # REV-009-R5: load the MAC key now, and refuse it if it is
        # co-located with the evidence directory (the data writer would
        # be able to replace it, voiding the MAC). The key comes from
        # the explicit path when given, else from the evidence-specific
        # env vars -- so every EvidenceStore (including the CLI's) uses
        # the same configuration source, with a key distinct from the
        # checkpoint anchor key.
        from memassure.core.evidence.mac import (
            EVIDENCE_MAC_KEY_ENV,
            EVIDENCE_MAC_KEY_FILE_ENV,
            EVIDENCE_MAC_KEYRING_FILE_ENV,
        )

        try:
            self._mac_key, self._mac_keys = load_keyring(
                key_path=mac_key_path,
                data_dir=self.directory,
                keyring_file_env_name=EVIDENCE_MAC_KEYRING_FILE_ENV,
                key_env_name=EVIDENCE_MAC_KEY_ENV,
                key_file_env_name=EVIDENCE_MAC_KEY_FILE_ENV,
            )
        configured_keyring = os.environ.get(EVIDENCE_MAC_KEYRING_FILE_ENV, "")
        configured_key_file = os.environ.get(EVIDENCE_MAC_KEY_FILE_ENV, "")
        self._mac_key_source_path = (
            Path(configured_keyring or configured_key_file)
            if configured_keyring or configured_key_file
            else (Path(mac_key_path) if mac_key_path is not None else None)
        )
        except KeyringError:
            raise
        if mac_key_path is not None and self._mac_key is None:
            raise KeyringError(
                f"an MAC key path was given ({mac_key_path}) but no key "
                "could be loaded from it"
            )

    @property
    def has_authenticity_key(self) -> bool:
        """Whether evidence records are authenticated with an HMAC key."""
        return self._mac_key is not None and bool(self._mac_keys)

    @property
    def has_protected_authenticity_key(self) -> bool:
        """Whether the active key file is outside the service UID's write boundary."""
        return self.has_authenticity_key and is_host_protected_file(
            self._mac_key_source_path
        )

    # ── building ─────────────────────────────────────────────────────────
    def build(
        self,
        *,
        operation_id: str,
        evidence_type: str,
        subject: str,
        status: CheckResult,
        payload: Optional[Dict[str, Any]] = None,
        source: Optional[Dict[str, Any]] = None,
    ) -> EvidenceRecord:
        """Create an evidence record without writing it."""
        if evidence_type not in EVIDENCE_TYPES:
            raise ValueError(
                f"unknown evidence type {evidence_type!r}; expected one of "
                + ", ".join(EVIDENCE_TYPES)
            )
        sanitized = redact_mapping(payload or {}, level=self.redaction_level)
        # The source is part of the record that leaves the process: it is
        # redacted here too, not only in the payload (REV-007-F07).
        safe_source = redact_mapping(dict(source or {}), level=self.redaction_level)
        return EvidenceRecord(
            evidence_id=f"ev_{uuid.uuid4().hex}",
            operation_id=operation_id,
            evidence_type=evidence_type,
            subject=subject,
            status=status,
            payload=sanitized,
            source=safe_source,
        )

    # ── writing ──────────────────────────────────────────────────────────
    @staticmethod
    def _chmod(path: Path, mode: int) -> None:
        # Fail closed: a directory/file that could not be tightened must
        # not be used (REV-007-F07).
        os.chmod(path, mode)

    def ensure_directory(self) -> Path:
        """Create the evidence directory with 0700.

        The mode is tightened even when the directory already existed.
        """
        self.directory.mkdir(parents=True, exist_ok=True)
        self._chmod(self.directory, 0o700)
        return self.directory

    def write(self, record: EvidenceRecord) -> Path:
        """Persist an evidence record and return its path.

        The payload is sanitized **here**, not only in
        :meth:`build`. A caller that constructs an
        :class:`EvidenceRecord` directly and writes it must not be able
        to put a credential on disk -- the redaction boundary belongs
        at the point of writing, because that is the last point before
        the data leaves the process.
        """
        self.ensure_directory()
        record.payload = redact_mapping(
            record.payload or {}, level=self.redaction_level
        )
        # Redact the source again on the write path: a record built
        # directly by a caller must not carry a credential to disk
        # (REV-007-F07).
        record.source = redact_mapping(
            dict(record.source or {}), level=self.redaction_level
        )
        if not _is_safe_evidence_id(record.evidence_id):
            raise ValueError(f"unsafe evidence id: {record.evidence_id!r}")
        data = record.to_dict()
        # REV-009-R5: when an MAC key is configured, sign the record so
        # authenticity is provable (not just tamper-evident). The MAC
        # covers the content only (not the hash, not the MAC fields), so
        # it is computed first; the content hash is then computed over
        # the content plus the MAC, binding both.
        if self._mac_key is not None:
            from memassure.core.evidence.mac import attach_mac

            data = attach_mac(data, self._mac_key)
        if self.integrity:
            data.pop("record_hash", None)
            data["record_hash"] = record_hash(data)
            record.record_hash = data["record_hash"]

        path = self.directory / f"{record.evidence_id}.json"
        payload = json.dumps(data, indent=2, ensure_ascii=False, default=str) + "\n"

        # Atomic write with fsync (file and, where supported, directory)
        # so a crash cannot leave a record that is neither old nor new
        # (REV-007-F07).
        atomic_write_text(path, payload, mode=0o600)
        return path

    # ── reading ──────────────────────────────────────────────────────────
    def path_for(self, evidence_id: str) -> Optional[Path]:
        """Return the path for *evidence_id*, or None if unsafe/outside.

        The single id-to-path boundary: every caller (including CLI
        verification) gets the same traversal guard (REV-007-F07).
        """
        if not _is_safe_evidence_id(evidence_id):
            return None
        path = self.directory / f"{evidence_id}.json"
        try:
            if path.resolve().parent != self.directory.resolve():
                return None
        except OSError:
            return None
        return path

    def read(self, evidence_id: str) -> Optional[Dict[str, Any]]:
        """Load one evidence record by id.

        An id that is not a single safe filename component, or that
        resolves outside the evidence directory, is refused (returns
        None) instead of reading another path (REV-007-F07).
        """
        path = self.path_for(evidence_id)
        if path is None or not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def list_ids(self) -> List[str]:
        """Every evidence id currently stored."""
        if not self.directory.exists():
            return []
        return sorted(p.stem for p in self.directory.glob("ev_*.json"))

    def list_records(self) -> List[Dict[str, Any]]:
        """Every stored record, loaded."""
        out: List[Dict[str, Any]] = []
        for evidence_id in self.list_ids():
            record = self.read(evidence_id)
            if record is not None:
                out.append(record)
        return out

    # ── verification ─────────────────────────────────────────────────────
    def verify(self, path: Path) -> Dict[str, Any]:
        """Re-check a written record against its content hash and MAC.

        Two independent results are returned, because they answer
        different questions (REV-009-R5 / F-006):

        * ``integrity`` -- the record hash still matches the content
          (catches accidental corruption and naive edits).
        * ``authenticity`` -- with an MAC key configured, the HMAC
          verifies under that key (catches edits by someone who also
          recomputes the hash). Without a key it is
          ``"integrity-only"``: authenticity is not claimed.

        A record edited and re-hashed by an attacker who has the store
        but not the MAC key keeps ``integrity=True`` and
        ``authenticity=False``.
        """
        path = Path(path)
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return {
                "valid": False,
                "path": str(path),
                "reason": f"evidence record unreadable: {exc}",
            }
        if not isinstance(record, dict):
            return {
                "valid": False,
                "path": str(path),
                "reason": "evidence record is not a JSON object",
            }
        stored = record.get("record_hash")
        expected = record_hash(record)
        integrity_ok = stored == expected
        result: Dict[str, Any] = {
            "valid": integrity_ok,
            "path": str(path),
            "recorded_hash": stored,
            "expected_hash": expected,
            "integrity": "ok" if integrity_ok else "mismatch",
            "authenticity": "integrity-only",
            "mac_key_id": record.get("mac_key_id"),
            "reason": ""
            if integrity_ok
            else "record_hash mismatch (record was modified)",
        }
        if self._mac_key is not None:
            key_id = record.get("mac_key_id")
            verification_key = self._mac_keys.get(key_id)
            if verification_key is None:
                ok, reason = False, (
                    f"no retained evidence MAC key matches key id {key_id!r}"
                )
            else:
                ok, reason = verify_mac(record, verification_key)
            result["authenticity"] = "ok" if ok else "failed"
            result["mac_valid"] = ok
            if not ok:
                # An authenticity failure is not necessarily an
                # integrity failure (an attacker can re-hash). Report
                # both, but mark the record not valid for trust.
                result["valid"] = False
                if integrity_ok:
                    result["reason"] = reason
        return result

    def verify_all(self) -> List[Dict[str, Any]]:
        """Verify every stored record.

        REV-009-F006: a single SHA-256 proves a record was not changed
        *by someone who does not recompute the hash*. It is not a
        signature: anyone who can write the store can change a record
        and recompute the hash, and ``verify`` will pass. So the result
        is *tamper-evidence*, not *authenticity*.

        What a record hash does and does not establish:

        * **Record integrity** -- the stored bytes still equal what was
          recorded. Catches accidental corruption and naive edits.
        * **Not authenticity** -- it cannot show the record came from a
          trusted producer. That needs a MAC or signature with a key
          the store does not hold.
        * **Not completeness** -- a deleted record leaves the rest
          untouched. That is the event chain's job, and the external
          checkpoint's job for the tail.
        """
        results = []
        for evidence_id in self.list_ids():
            results.append(self.verify(self.directory / f"{evidence_id}.json"))
        return results


__all__ = [
    "EvidenceStore",
    "EvidenceRecord",
    "EVIDENCE_VERSION",
    "EVIDENCE_TYPES",
    "record_hash",
    "timestamp",
]
