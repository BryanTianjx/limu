"""The persistent event log -- a JSONL file with a hash chain.

MEMASSURE-AUD-002 findings F11, F12 and F13:

* the :class:`EventStorePort` existed but nothing was injected on the
  default path, so the audit trail was empty in every real run;
* the evidence record's SHA-256 was described as more than it was -- it
  is a *record integrity* checksum, not a chain: it proves the record
  was not altered, but it says nothing about the record before it;
* the operation status could move freely, so a terminal operation could
  go back to running.

This module implements the log:

* **JSONL**, one event per line, so a crash truncates at most one
  event and the rest stay readable.
* **Atomic append** under an exclusive lock, so two processes cannot
  interleave a line.
* **A hash chain.** Every event carries the digest of the previous
  event, so the log is tamper-evident: editing an old record breaks
  every digest after it. The chain is what makes the audit trail
  *evidence* rather than a log.
* **Safe permissions from the first write.** The directory is 0700 and
  the file is 0600, and a failure to set them is fatal -- an audit
  trail nobody may read is not an audit trail, and one everybody may
  read is worse.
* **Explicit corruption handling.** A line that does not parse is
  reported, not silently skipped.
* **A schema version**, so a future format change is detectable.

The chain covers *events*. The evidence records keep their own
integrity checksum, and the event that references an evidence record
binds the two: the event's digest covers the evidence id.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from memassure.core.contracts.store import fsync_directory
from memassure.core.domain.redaction import RedactionLevel, redact_mapping

#: The schema version of the event log.
EVENT_SCHEMA_VERSION = "1.0"

#: The digest that precedes the first event.
GENESIS_DIGEST = "0" * 64


class EventStoreError(RuntimeError):
    """Raised when the event log cannot be written.

    The executor treats this as fatal for a side effect: a critical
    audit event that cannot be persisted must not be silently dropped
    (MEMASSURE-AUD-002 F11).
    """


@dataclass
class EventRecord:
    """One event in the log."""

    sequence: int
    event: str
    operation_id: str
    operation_type: str
    mode: str
    target: str
    status: str
    timestamp: str
    payload: Dict[str, Any] = field(default_factory=dict)
    previous_digest: str = GENESIS_DIGEST
    digest: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "schema_version": EVENT_SCHEMA_VERSION,
            "sequence": self.sequence,
            "event": self.event,
            "operation_id": self.operation_id,
            "operation_type": self.operation_type,
            "mode": self.mode,
            "target": self.target,
            "status": self.status,
            "timestamp": self.timestamp,
            "payload": dict(self.payload),
            "previous_digest": self.previous_digest,
            "digest": self.digest,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "EventRecord":
        """Rebuild a record from its JSON form."""
        return cls(
            sequence=int(data.get("sequence", 0)),
            event=str(data.get("event", "")),
            operation_id=str(data.get("operation_id", "")),
            operation_type=str(data.get("operation_type", "")),
            mode=str(data.get("mode", "")),
            target=str(data.get("target", "")),
            status=str(data.get("status", "")),
            timestamp=str(data.get("timestamp", "")),
            payload=dict(data.get("payload", {}) or {}),
            previous_digest=str(data.get("previous_digest", GENESIS_DIGEST)),
            digest=str(data.get("digest", "")),
        )


def compute_digest(record: Dict[str, Any]) -> str:
    """The digest of an event, as it is written.

    The digest covers everything except the digest field itself, so
    changing any field changes the digest.
    """
    payload = {k: v for k, v in record.items() if k != "digest"}
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _now() -> str:
    """The current UTC time in the audit timestamp format."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class JsonlEventStore:
    """An append-only JSONL event log with a hash chain.

    The store is the default implementation of
    :class:`~memassure.core.contracts.store.EventStorePort`.
    """

    def __init__(
        self,
        path: Optional[Path] = None,
        *,
        redaction_level: RedactionLevel = RedactionLevel.STRICT,
    ) -> None:
        """Create the store.

        Args:
            path: where the log lives. Defaults to the user scope's
                ``events/operations.jsonl``.
            redaction_level: how much incidental text is scrubbed in
                the stored payload. Strict by default: a credential
                must never reach the log (REV-007-F09).
        """
        if path is None:
            from memassure.core.contracts.store import default_layout

            path = default_layout().events_file()
        self.path = Path(path)
        self.redaction_level = redaction_level

    # ── file handling ────────────────────────────────────────────────────
    def _ensure_ready(self) -> None:
        """Create the directory and file with safe permissions.

        The permissions are applied at creation, not afterwards: a file
        that exists briefly with a wider mode is a file that was
        readable by others.

        Raises:
            EventStoreError: when the directory or file cannot be
                created, or when the permissions cannot be set. A
                failure to make the log private is fatal, because an
                audit trail everybody may read is worse than none.
        """
        directory = self.path.parent
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise EventStoreError(
                f"the event log directory {directory} could not be created: {exc}"
            ) from exc

        try:
            os.chmod(directory, 0o700)
        except OSError as exc:
            raise EventStoreError(
                f"the event log directory {directory} could not be made "
                f"private (0700): {exc}"
            ) from exc

        if not self.path.exists():
            try:
                # Create with the final mode, so it is never briefly
                # readable by others.
                descriptor = os.open(
                    str(self.path), os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600
                )
                os.close(descriptor)
            except OSError as exc:
                raise EventStoreError(
                    f"the event log {self.path} could not be created: {exc}"
                ) from exc

        try:
            os.chmod(self.path, 0o600)
        except OSError as exc:
            raise EventStoreError(
                f"the event log {self.path} could not be made private (0600): {exc}"
            ) from exc

    def _lock(self):
        """An exclusive lock on the log.

        Returns:
            A context manager holding the lock.
        """
        import fcntl

        lock_path = self.path.with_name(self.path.name + ".lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)

        class _Lock:
            """The lock's context manager."""

            def __enter__(self):
                fcntl.flock(descriptor, fcntl.LOCK_EX)
                return self

            def __exit__(self, *_: Any) -> None:
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
                finally:
                    os.close(descriptor)

        return _Lock()

    # ── the Port ─────────────────────────────────────────────────────────
    def append(self, event: Dict[str, Any]) -> None:
        """Append one event to the log.

        Args:
            event: the event. It must carry ``event``, ``operation_id``,
                ``operation_type``, ``mode``, ``target`` and ``status``.

        Raises:
            EventStoreError: when the event cannot be persisted. The
                caller must treat this as a failure, not a warning.
        """
        self._ensure_ready()

        with self._lock():
            records, corrupt = self._read_raw()
            if corrupt:
                # The chain continues from the last *valid* record. The
                # corruption is reported by read(), not hidden here.
                pass

            previous = records[-1].digest if records else GENESIS_DIGEST
            sequence = (records[-1].sequence + 1) if records else 1

            record = EventRecord(
                sequence=sequence,
                event=str(event.get("event", "")),
                operation_id=str(event.get("operation_id", "")),
                operation_type=str(event.get("operation_type", "")),
                mode=str(event.get("mode", "")),
                target=str(event.get("target", "")),
                status=str(event.get("status", "")),
                timestamp=str(event.get("timestamp") or _now()),
                payload=redact_mapping(
                    {
                        k: v
                        for k, v in event.items()
                        if k
                        not in (
                            "event",
                            "operation_id",
                            "operation_type",
                            "mode",
                            "target",
                            "status",
                            "timestamp",
                        )
                    },
                    level=self.redaction_level,
                ),
                previous_digest=previous,
            )
            record.digest = compute_digest(record.to_dict())

            line = json.dumps(record.to_dict(), ensure_ascii=False, default=str)
            try:
                with open(self.path, "a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                # Directory fsync so the append (and the creation of the
                # log) is durable, not only the bytes in the page cache.
                fsync_directory(self.path.parent)
            except OSError as exc:
                raise EventStoreError(
                    f"the event could not be appended to {self.path}: {exc}"
                ) from exc

    def read(self) -> List[Dict[str, Any]]:
        """Every event in the log, as dictionaries.

        A line that does not parse is skipped here; the corruption is
        reported by :meth:`integrity`.
        """
        records, _ = self._read_raw()
        return [record.to_dict() for record in records]

    def read_for_operation(self, operation_id: str) -> List[Dict[str, Any]]:
        """The events of one operation, in order."""
        return [
            event for event in self.read() if event.get("operation_id") == operation_id
        ]

    # ── integrity ────────────────────────────────────────────────────────
    def _read_raw(self) -> Tuple[List[EventRecord], List[Dict[str, Any]]]:
        """Read the log, reporting the corrupt lines."""
        if not self.path.exists():
            return [], []

        records: List[EventRecord] = []
        corrupt: List[Dict[str, Any]] = []

        try:
            text = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise EventStoreError(
                f"the event log {self.path} could not be read: {exc}"
            ) from exc

        for number, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError as exc:
                corrupt.append({"line": number, "error": str(exc)})
                continue
            if not isinstance(data, dict):
                corrupt.append({"line": number, "error": "the line is not an object"})
                continue
            records.append(EventRecord.from_dict(data))

        return records, corrupt

    def integrity(self) -> Dict[str, Any]:
        """Check the chain.

        Returns:
            A report: ``valid`` is True when every record's digest
            matches its content and every record's ``previous_digest``
            matches the record before it; ``broken_at`` is the sequence
            number of the first record that does not; ``corrupt_lines``
            lists the lines that did not parse.
        """
        records, corrupt = self._read_raw()

        broken_at: Optional[int] = None
        broken_reason = ""
        previous = GENESIS_DIGEST

        for record in records:
            expected = compute_digest(record.to_dict())
            if record.digest != expected:
                broken_at = record.sequence
                broken_reason = (
                    f"the digest of record {record.sequence} does not match "
                    "its content: the record was altered"
                )
                break
            if record.previous_digest != previous:
                broken_at = record.sequence
                broken_reason = (
                    f"record {record.sequence} does not follow the record "
                    "before it: a record was removed or reordered"
                )
                break
            previous = record.digest

        return {
            "valid": broken_at is None and not corrupt,
            "chain_valid": broken_at is None,
            "broken_at": broken_at,
            "reason": broken_reason,
            "records": len(records),
            "corrupt_lines": corrupt,
            "path": str(self.path),
        }

    def verify_chain(self) -> bool:
        """Whether the chain is intact."""
        return bool(self.integrity()["chain_valid"])

    def tail_digest(self) -> str:
        """The digest of the last record, or the genesis digest."""
        records, _ = self._read_raw()
        return records[-1].digest if records else GENESIS_DIGEST


__all__ = [
    "EVENT_SCHEMA_VERSION",
    "EventRecord",
    "EventStoreError",
    "JsonlEventStore",
    "compute_digest",
]
