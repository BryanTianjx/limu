"""The external checkpoint -- an anchor the log cannot rewrite.

REV-009-F004, requirement 6: *introduce an external trusted
checkpoint, so that deleting a whole tail of the log does not leave a
chain that still looks valid.*

The hash chain inside the log is **self-referential**: each record
covers the record before it. That makes an *edit* detectable -- change
any record and every digest after it breaks. But it does **not** make
a *truncation* detectable:

    log = [A, B, C, D]        # D.digest covers C, C covers B, ...
    log = [A, B]             # A and B are untouched, so the chain
                             # still verifies

So an attacker who can write the log can delete the last N records
and the remaining chain is intact. The chain proves *internal*
consistency; it cannot prove that the history is *complete*.

The fix is an anchor outside the log. After each append the store
records the new tail digest in a separate checkpoint file, kept at
0600 and written atomically. On the next append the store compares:

* the log's current tail digest, and
* the checkpoint's recorded digest.

If they differ, the log was truncated or rewritten behind the store's
back, and the append is refused. The checkpoint is what makes the
chain's completeness checkable.

The checkpoint is *not* a substitute for the chain and is not claimed
to be one:

* the chain proves no record was **edited**;
* the checkpoint proves no record was **removed from the tail**;
* neither proves the log was written by a particular author -- that
  would need an external signature, which this does not claim.

The checkpoint file lives next to the log. An attacker who can write
the log can usually write the checkpoint too, so this raises the cost
of a silent truncation rather than making it impossible; that
limitation is stated rather than hidden.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

from memassure.core.contracts.store import atomic_write_text

#: The suffix of the checkpoint file.
CHECKPOINT_SUFFIX = ".checkpoint"

#: The schema version of the checkpoint file.
CHECKPOINT_VERSION = "1.0"


class CheckpointError(RuntimeError):
    """The checkpoint could not be read or written."""


class EventCheckpoint:
    """The external anchor for one event log.

    The checkpoint records the digest of the log's last record. It is
    written after every append and verified before every append.
    """

    def __init__(self, log_path: Path) -> None:
        """Create the checkpoint for *log_path*.

        Args:
            log_path: the path of the JSONL log it anchors.
        """
        self.log_path = Path(log_path)
        self.path = self.log_path.with_name(
            self.log_path.name + CHECKPOINT_SUFFIX
        )

    # ── reading ────────────────────────────────────────────────────────
    def read(self) -> Optional[Dict[str, Any]]:
        """The recorded checkpoint, or ``None`` when there is none.

        A checkpoint file that exists but cannot be parsed is an
        error: it is not silently ignored, because ignoring it would
        disable the very protection it provides.
        """
        if not self.path.exists():
            return None
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise CheckpointError(
                f"the event checkpoint at {self.path} could not be read: {exc}"
            ) from exc
        try:
            document = json.loads(raw)
        except ValueError as exc:
            raise CheckpointError(
                f"the event checkpoint at {self.path} is corrupt: {exc}"
            ) from exc
        if not isinstance(document, dict):
            raise CheckpointError(
                f"the event checkpoint at {self.path} is not a JSON object"
            )
        return document

    def recorded_digest(self) -> Optional[str]:
        """The digest the checkpoint recorded, or ``None``."""
        document = self.read()
        if document is None:
            return None
        digest = document.get("tail_digest")
        if isinstance(digest, str) and digest:
            return digest
        return None

    def recorded_sequence(self) -> Optional[int]:
        """The sequence number the checkpoint recorded, or ``None``."""
        document = self.read()
        if document is None:
            return None
        sequence = document.get("sequence")
        if isinstance(sequence, int):
            return sequence
        return None

    # ── writing ────────────────────────────────────────────────────────
    def write(self, *, tail_digest: str, sequence: int) -> None:
        """Record the log's current tail.

        The write is atomic and the file is 0600, so a crash cannot
        leave a half-written checkpoint that would look like a
        mismatch on the next run.

        Args:
            tail_digest: the digest of the log's last record.
            sequence: that record's sequence number.

        Raises:
            CheckpointError: when the checkpoint could not be written.
        """
        document = {
            "checkpoint_version": CHECKPOINT_VERSION,
            "log": str(self.log_path),
            "tail_digest": tail_digest,
            "sequence": sequence,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        payload = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(self.path, payload, mode=0o600)
        except OSError as exc:
            raise CheckpointError(
                f"the event checkpoint at {self.path} could not be written: {exc}"
            ) from exc

    def clear(self) -> None:
        """Remove the checkpoint.

        Used when a log is deliberately truncated or rotated by an
        operator: the operator has decided that the new log starts a
        new history, and the stale anchor must not refuse the first
        append of the new log.
        """
        try:
            if self.path.exists():
                os.chmod(self.path, 0o600)
                self.path.unlink()
        except OSError:
            pass

    # ── verification ───────────────────────────────────────────────────
    def verify(self, *, tail_digest: str, sequence: int) -> Optional[str]:
        """Check the log's tail against the checkpoint.

        Args:
            tail_digest: the digest of the log's current last record.
            sequence: that record's sequence number.

        Returns:
            ``None`` when the log agrees with the checkpoint (or when
            there is no checkpoint yet), and the reason for the
            mismatch otherwise.
        """
        recorded = self.recorded_digest()
        if recorded is None:
            return None
        if recorded == tail_digest:
            return None
        recorded_sequence = self.recorded_sequence()
        detail = (
            f"the event log {self.log_path} no longer matches its "
            f"checkpoint: the log's last record has digest {tail_digest} "
            f"(sequence {sequence}), but the checkpoint recorded "
            f"{recorded} (sequence {recorded_sequence}). The log was "
            "truncated or rewritten outside the store."
        )
        return detail


__all__ = [
    "CHECKPOINT_SUFFIX",
    "CHECKPOINT_VERSION",
    "CheckpointError",
    "EventCheckpoint",
]
