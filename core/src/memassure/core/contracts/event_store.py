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

from memassure.core.contracts.event_checkpoint import (
    CheckpointError,
    EventCheckpoint,
)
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
        anchor_key_path: Optional[Path] = None,
        external_anchor_path: Optional[Path] = None,
    ) -> None:
        """Create the store.

        Args:
            path: where the log lives. Defaults to the user scope's
                ``events/operations.jsonl``.
            redaction_level: how much incidental text is scrubbed in
                the stored payload. Strict by default: a credential
                must never reach the log (REV-007-F09).
            anchor_key_path: optional HMAC key (outside the log
                directory) that signs the checkpoint, so a forged or
                truncated log is refused (REV-009-R6). When None the
                checkpoint is unsigned and truncation is detected only
                by the digest mismatch.
            external_anchor_path: optional separate file, outside the
                log directory, holding the last anchored tail; when set
                it is checked on every append as a second anchor.
        """
        if path is None:
            from memassure.core.contracts.store import default_layout

            path = default_layout().events_file()
        self.path = Path(path)
        self.redaction_level = redaction_level
        # REV-009-F004 / R6: the external checkpoint that anchors the
        # log's tail, so that deleting a whole tail of the log does not
        # leave a chain that still verifies. With an anchor key
        # (outside the log directory) the checkpoint is signed; an
        # optional external anchor file gives a second, independent
        # anchor. See EventCheckpoint.
        self._checkpoint = EventCheckpoint(
            self.path,
            anchor_key_path=anchor_key_path,
            external_anchor_path=external_anchor_path,
        )

    @property
    def has_authenticated_checkpoint(self) -> bool:
        """Whether the event checkpoint is protected by an HMAC anchor key."""
        return self._checkpoint.has_protected_anchor_key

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

        REV-009-F009: the lock comes from
        :mod:`memassure.core.contracts.file_lock`, which has a portable
        fallback for platforms without ``fcntl``.
        """
        from memassure.core.contracts.file_lock import file_lock

        lock_path = self.path.with_name(self.path.name + ".lock")
        return file_lock(lock_path)

    # ── the Port ─────────────────────────────────────────────────────────
    def append(self, event: Dict[str, Any]) -> None:
        """Append one event to the log.

        Args:
            event: the event. It must carry ``event``, ``operation_id``,
                ``operation_type``, ``mode``, ``target`` and ``status``.

        Raises:
            EventStoreError: when the event cannot be persisted. The
                caller must treat this as a failure, not a warning.

        REV-009-F004: the log is verified *before* the append. A log
        that already carries a corrupt line or a broken hash chain is
        refused, because an audit trail that is already broken must not
        keep accepting new entries: the damage has to be found and
        repaired, not extended. Previously the corruption was noted
        and the append continued, so a tampered or truncated log grew
        further and the new events chained onto the last *parseable*
        record rather than onto a verified history.
        """
        self._ensure_ready()

        with self._lock():
            records, corrupt = self._read_raw()
            if corrupt:
                raise EventStoreError(
                    f"the event log {self.path} is corrupt: "
                    + "; ".join(
                        f"line {entry['line']}: {entry['error']}"
                        for entry in corrupt
                    )
                    + ". Refusing to append to a broken audit trail "
                    "(REV-009-F004); repair or restore the log first."
                )

            # Verify the existing chain before extending it. A record
            # whose digest does not match its content was altered; a
            # record that does not follow its predecessor was removed
            # or reordered. Either way the history is not trustworthy
            # and must not be extended.
            broken_at, broken_reason = self._verify_chain(records)
            if broken_at is not None:
                raise EventStoreError(
                    f"the event log {self.path} has a broken hash chain at "
                    f"record {broken_at}: {broken_reason}. Refusing to "
                    "append to a broken audit trail (REV-009-F004); "
                    "repair or restore the log first."
                )

            # REV-009-F004, requirement 6: the chain is self-referential,
            # so it cannot detect the deletion of a whole tail -- the
            # remaining records still verify. The external checkpoint
            # anchors the log's tail, so a truncation behind the store's
            # back is refused too.
            current_tail = records[-1].digest if records else GENESIS_DIGEST
            current_sequence = records[-1].sequence if records else 0
            mismatch, _report = self._checkpoint.verify(
                tail_digest=current_tail,
                sequence=current_sequence,
            )
            if mismatch is not None:
                raise EventStoreError(
                    mismatch + " Refusing to append to a broken audit trail "
                    "(REV-009-F004); repair or restore the log first."
                )

            previous = current_tail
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

            # REV-009-F004: anchor the new tail. The checkpoint is
            # written *after* the append, so a crash between the two
            # leaves the checkpoint pointing at the previous tail -- the
            # next append then sees a mismatch and refuses, which is
            # the correct direction to fail.
            try:
                self._checkpoint.write(
                    tail_digest=record.digest,
                    sequence=record.sequence,
                )
            except CheckpointError as exc:
                raise EventStoreError(
                    f"the event was appended to {self.path} but the "
                    f"checkpoint could not be written: {exc}"
                ) from exc

    def read(self) -> List[Dict[str, Any]]:
        """Every event in the log, as dictionaries.

        REV-009-F008: a line that does not parse used to be skipped
        silently here, so a consumer that read the log could not tell a
        complete history from one with a hole in it. The consumer had
        to remember to call :meth:`integrity` as well -- a discipline
        that is easy to forget and impossible to enforce.

        Now the unreadable lines are *surfaced*: the returned list
        carries them as ``{"corrupt": True, ...}`` entries with the
        line number and the error, so a consumer that walks the events
        sees the damage. :meth:`read_events` is the strict form: it
        raises instead, for a consumer that must not proceed on a
        damaged log.

        A consumer that wants only the intact records can filter on
        ``entry.get("corrupt")``.
        """
        records, corrupt = self._read_raw()
        events = [record.to_dict() for record in records]
        for entry in corrupt:
            events.append(
                {
                    "corrupt": True,
                    "line": entry.get("line", 0),
                    "error": entry.get("error", ""),
                    "event": "",
                    "operation_id": "",
                    "operation_type": "",
                    "mode": "",
                    "target": "",
                    "status": "",
                    "timestamp": "",
                    "payload": {},
                }
            )
        return events

    def read_events(self) -> List[Dict[str, Any]]:
        """Every event in the log, or an error when the log is damaged.

        The strict form of :meth:`read`. It raises
        :class:`EventStoreError` when any line does not parse or the
        chain is broken, so a consumer that must not proceed on a
        damaged log cannot accidentally continue.

        Returns:
            The events, in order.
        """
        report = self.integrity()
        if not report["valid"]:
            corrupt = report.get("corrupt_lines") or []
            if corrupt:
                detail = "; ".join(
                    f"line {entry.get('line', 0)}: {entry.get('error', '')}"
                    for entry in corrupt
                )
                raise EventStoreError(
                    f"the event log {self.path} is corrupt: {detail}"
                )
            raise EventStoreError(
                f"the event log {self.path} has a broken hash chain at "
                f"record {report.get('broken_at')}: {report.get('reason', '')}"
            )
        records, _ = self._read_raw()
        return [record.to_dict() for record in records]

    def read_for_operation(self, operation_id: str) -> List[Dict[str, Any]]:
        """The events of one operation, in order.

        REV-009-O1: uses the strict reader (:meth:`read_events`) so a
        damaged log raises instead of silently returning a partial
        result. The previous implementation filtered the lenient
        :meth:`read` output, which dropped corrupt lines (their
        operation_id is empty) and could look complete while a line was
        missing.
        """
        return [
            event
            for event in self.read_events()
            if event.get("operation_id") == operation_id
        ]

    # ── integrity ────────────────────────────────────────────────────────
    def _verify_chain(
        self, records: List[EventRecord]
    ) -> Tuple[Optional[int], str]:
        """Verify the hash chain of *records*.

        Returns ``(broken_at, reason)``. ``broken_at`` is the sequence
        number of the first record that does not hold, or ``None`` when
        the chain is intact.

        This is the single implementation of the chain check: the
        append path and :meth:`integrity` both use it, so the two can
        never disagree about whether the log is intact.
        """
        previous = GENESIS_DIGEST
        for record in records:
            expected = compute_digest(record.to_dict())
            if record.digest != expected:
                return (
                    record.sequence,
                    f"the digest of record {record.sequence} does not match "
                    "its content: the record was altered",
                )
            if record.previous_digest != previous:
                return (
                    record.sequence,
                    f"record {record.sequence} does not follow the record "
                    "before it: a record was removed or reordered",
                )
            previous = record.digest
        return None, ""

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

        REV-009-F004: the check is the same one the append path runs
        before it extends the log, so the report and the refusal can
        never disagree.
        """
        records, corrupt = self._read_raw()
        broken_at, broken_reason = self._verify_chain(records)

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
