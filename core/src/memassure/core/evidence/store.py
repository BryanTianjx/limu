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
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from memassure.core.domain.check import CheckResult
from memassure.core.evidence.redaction import (
    RedactionLevel,
    redact_mapping,
)

EVIDENCE_VERSION = "2.0"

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
    ) -> None:
        """Create the store.

        Args:
            directory: where to write. Defaults to
                ``~/.config/memassure/evidence``.
            redaction_level: how hard to scrub payloads. Strict by default.
            integrity: whether to stamp and verify a content hash.
        """
        self.directory = Path(directory) if directory else (
            Path.home() / ".config" / "memassure" / "evidence"
        )
        self.redaction_level = redaction_level
        self.integrity = integrity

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
        return EvidenceRecord(
            evidence_id=f"ev_{uuid.uuid4().hex}",
            operation_id=operation_id,
            evidence_type=evidence_type,
            subject=subject,
            status=status,
            payload=sanitized,
            source=dict(source or {}),
        )

    # ── writing ──────────────────────────────────────────────────────────
    @staticmethod
    def _chmod(path: Path, mode: int) -> None:
        try:
            os.chmod(path, mode)
        except OSError:
            pass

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
        data = record.to_dict()
        if self.integrity:
            data.pop("record_hash", None)
            data["record_hash"] = record_hash(data)
            record.record_hash = data["record_hash"]

        name = f"{record.evidence_id}.json"
        path = self.directory / name
        payload = json.dumps(data, indent=2, ensure_ascii=False, default=str) + "\n"

        # Atomic write: a reader never observes a partial record.
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(payload, encoding="utf-8")
            self._chmod(tmp, 0o600)
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
        self._chmod(path, 0o600)
        return path

    # ── reading ──────────────────────────────────────────────────────────
    def read(self, evidence_id: str) -> Optional[Dict[str, Any]]:
        """Load one evidence record by id."""
        path = self.directory / f"{evidence_id}.json"
        if not path.exists():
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
        """Re-check a written record against its content hash."""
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
        return {
            "valid": stored == expected,
            "path": str(path),
            "recorded_hash": stored,
            "expected_hash": expected,
            "reason": "" if stored == expected else "record_hash mismatch (record was modified)",
        }

    def verify_all(self) -> List[Dict[str, Any]]:
        """Verify every stored record."""
        return [self.verify(self.directory / f"{i}.json") for i in self.list_ids()]


__all__ = [
    "EvidenceStore",
    "EvidenceRecord",
    "EVIDENCE_VERSION",
    "EVIDENCE_TYPES",
    "record_hash",
    "timestamp",
]
