"""The external checkpoint -- an anchor the log cannot rewrite.

REV-009-F004 requirement 6, upgraded by REV-009-R6:
*introduce an external trusted checkpoint, so that deleting a whole tail
of the log does not leave a chain that still looks valid.*

The hash chain inside the log is **self-referential**: each record
covers the record before it. That makes an *edit* detectable -- change
any record and every digest after it breaks. But it does **not** make a
*truncation* detectable:

    log = [A, B, C, D]        # D.digest covers C, C covers B, ...
    log = [A, B]             # A and B are untouched, so the chain
                             # still verifies

So an attacker who can write the log can delete the last N records and
the remaining chain is intact. The chain proves *internal* consistency;
it cannot prove that the history is *complete*.

R6 (this revision) closes the obvious hole in the previous version,
where the checkpoint sat next to the log and was therefore writable by
the same process that wrote the log: an attacker who could rewrite the
log could rewrite the checkpoint too, so truncation only raised the
cost. Now the checkpoint carries an **anchor MAC** under a key that must
live *outside* the log's directory (keyring refuses a co-located key),
and optionally an **external anchor file** (also outside the log
directory) that stores the last anchored tail. Either one lets the next
append notice a truncation or a forged checkpoint.

What this still does not claim, stated plainly:

* If the same principal can read the anchor key *and* rewrite the
  external anchor, it can still recompute a consistent pair. Local
  separation (key and anchor outside the log dir, ideally another
  account or a remote append-only sink) raises the bar; true protection
  needs the anchor to be outside the writer's trust boundary. This is
  a documented limitation, not a claimed guarantee.
* Without an anchor key configured, the checkpoint behaves as before
  (integrity/truncation mismatch only) and reports
  ``anchored="none"``; it does not claim signing.

The checkpoint is *not* a substitute for the chain and is not claimed
to be one:

* the chain proves no record was **edited**;
* the checkpoint proves no record was **removed from the tail**, and
  with an anchor MAC, that the checkpoint itself was not forged;
* authenticity of the log's author is a separate concern (the chain is
  not signed per-record here).
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from memassure.core.contracts.keyring import (
    KEY_ENV,
    KEY_FILE_ENV,
    KeyringError,
    is_host_protected_file,
    key_fingerprint,
    load_keyring,
    mac,
    verify_mac,
)
from memassure.core.contracts.store import atomic_write_text

#: Environment variable pointing at the active/retired anchor keyring.
KEYRING_FILE_ENV = "MEMASSURE_ANCHOR_KEYRING_FILE"

#: The suffix of the checkpoint file.
CHECKPOINT_SUFFIX = ".checkpoint"

#: The schema version of the checkpoint file.
CHECKPOINT_VERSION = "1.1"


def _anchor_payload(log_path: Path, sequence: int, tail_digest: str) -> bytes:
    """Canonical bytes the anchor MAC covers."""
    return json.dumps(
        {
            "log": str(log_path),
            "sequence": sequence,
            "tail_digest": tail_digest,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


class CheckpointError(RuntimeError):
    """The checkpoint could not be read, written, or verified."""


class EventCheckpoint:
    """The external anchor for one event log.

    The checkpoint records the digest of the log's last record and, when
    configured, an anchor MAC under a key outside the log directory.
    """

    def __init__(
        self,
        log_path: Path,
        *,
        anchor_key_path: Optional[Path] = None,
        external_anchor_path: Optional[Path] = None,
    ) -> None:
        """Create the checkpoint for *log_path*.

        Args:
            log_path: the path of the JSONL log it anchors.
            anchor_key_path: optional HMAC key for the anchor MAC. Must
                not be inside the log's directory (the log writer could
                replace it). Loaded through the keyring, which refuses
                over-permissive or co-located keys.
            external_anchor_path: optional separate file, outside the
                log's directory, that stores the last anchored tail and
                MAC. When set, it is written after the checkpoint and
                checked on verify, giving a second, independent anchor.
        """
        self.log_path = Path(log_path)
        self.path = self.log_path.with_name(self.log_path.name + CHECKPOINT_SUFFIX)
        self.external_anchor_path = (
            Path(external_anchor_path) if external_anchor_path else None
        )
        if self.external_anchor_path is not None:
            try:
                resolved_log_dir = self.log_path.parent.resolve()
                resolved_external = self.external_anchor_path.resolve()
            except OSError as exc:
                raise CheckpointError(
                    "the external anchor path could not be resolved "
                    f"against the event log directory: {exc}"
                ) from exc
            if (
                resolved_external == resolved_log_dir
                or resolved_log_dir in resolved_external.parents
            ):
                raise CheckpointError(
                    f"the external anchor at {self.external_anchor_path} is "
                    f"inside the event log directory {self.log_path.parent}; "
                    "it must be stored independently (REV-010-F018)"
                )
        # Load the anchor key once; refuse it if co-located with the log
        # directory (the data directory the log lives in).
        data_dir = self.log_path.parent
        self._anchor_key, self._anchor_keys = load_keyring(
            key_path=anchor_key_path,
            data_dir=data_dir,
            keyring_file_env_name=KEYRING_FILE_ENV,
            key_env_name=KEY_ENV,
            key_file_env_name=KEY_FILE_ENV,
        )
        configured_keyring = os.environ.get(KEYRING_FILE_ENV, "")
        configured_key_file = os.environ.get(KEY_FILE_ENV, "")
        self._anchor_key_source_path = (
            Path(configured_keyring or configured_key_file)
            if configured_keyring or configured_key_file
            else (Path(anchor_key_path) if anchor_key_path is not None else None)
        )
        if anchor_key_path is not None and self._anchor_key is None:
            raise KeyringError(
                f"an anchor key path was given ({anchor_key_path}) but no "
                "key could be loaded from it"
            )
        self._anchor_key_id = (
            key_fingerprint(self._anchor_key) if self._anchor_key else None
        )

    @property
    def has_protected_anchor_key(self) -> bool:
        """Whether the active anchor key file is outside the service UID's write boundary."""
        return self._anchor_key is not None and is_host_protected_file(
            self._anchor_key_source_path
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
        """Record the log's current tail, signed when a key is configured.

        The write is atomic and the file is 0600. When an anchor key is
        configured, an ``anchor_mac`` over ``(log, sequence, tail_digest)``
        is stored; a checkpoint without it is not trusted later.

        Args:
            tail_digest: the digest of the log's last record.
            sequence: that record's sequence number.

        Raises:
            CheckpointError: when the checkpoint could not be written.
        """
        document: Dict[str, Any] = {
            "checkpoint_version": CHECKPOINT_VERSION,
            "log": str(self.log_path),
            "tail_digest": tail_digest,
            "sequence": sequence,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        if self._anchor_key is not None:
            document["anchor_key_id"] = self._anchor_key_id
            document["anchor_mac"] = mac(
                self._anchor_key,
                _anchor_payload(self.log_path, sequence, tail_digest),
            )
        payload = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(self.path, payload, mode=0o600)
        except OSError as exc:
            raise CheckpointError(
                f"the event checkpoint at {self.path} could not be written: {exc}"
            ) from exc

        # Second, independent anchor (R6): an optional external file,
        # outside the log directory, holding the same anchored tail.
        if self.external_anchor_path is not None and self._anchor_key is not None:
            self._write_external_anchor(tail_digest=tail_digest, sequence=sequence)

    def _write_external_anchor(self, *, tail_digest: str, sequence: int) -> None:
        """Write the external anchor file (outside the log directory)."""
        assert self.external_anchor_path is not None
        assert self._anchor_key is not None, "external anchor needs a key"
        document = {
            "anchor_version": CHECKPOINT_VERSION,
            "log": str(self.log_path),
            "tail_digest": tail_digest,
            "sequence": sequence,
            "anchor_key_id": self._anchor_key_id,
            "anchor_mac": mac(
                self._anchor_key,  # type: ignore[arg-type]
                _anchor_payload(self.log_path, sequence, tail_digest),
            ),
        }
        payload = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
        try:
            self.external_anchor_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(self.external_anchor_path, payload, mode=0o600)
        except OSError as exc:
            raise CheckpointError(
                f"the external anchor at {self.external_anchor_path} could "
                f"not be written: {exc}"
            ) from exc

    def clear(self) -> None:
        """Remove the checkpoint and external anchor.

        Used when a log is deliberately truncated or rotated by an
        operator: the operator has decided that the new log starts a
        new history, and the stale anchor must not refuse the first
        append of the new log.
        """
        for path in (self.path, self.external_anchor_path):
            if path is None:
                continue
            try:
                if path.exists():
                    os.chmod(path, 0o600)
                    path.unlink()
            except OSError:
                pass

    # ── verification ───────────────────────────────────────────────────
    def verify(
        self,
        *,
        tail_digest: str,
        sequence: int,
    ) -> Tuple[Optional[str], Dict[str, Any]]:
        """Check the log's tail against the checkpoint and any anchors.

        Returns:
            ``(reason, report)``. ``reason`` is ``None`` when the log
            agrees with every configured anchor (or when there is no
            checkpoint yet), and the reason otherwise. ``report`` carries
            the anchoring status (``none`` / ``checkpoint`` /
            ``checkpoint+external``), the key id, and whether the anchor
            MAC verified.
        """
        report: Dict[str, Any] = {
            "anchored": "none",
            "anchor_key_id": self._anchor_key_id,
            "anchor_mac_valid": None,
        }
        document = self.read()
        if document is None:
            return None, report

        recorded = document.get("tail_digest")
        recorded_sequence = document.get("sequence")
        if not isinstance(recorded, str) or not isinstance(recorded_sequence, int):
            return (
                f"the event checkpoint at {self.path} is malformed "
                "(missing tail_digest/sequence)",
                report,
            )

        reasons: list[str] = []
        if recorded != tail_digest or recorded_sequence != sequence:
            reasons.append(
                f"the event log {self.log_path} no longer matches its "
                f"checkpoint: the log's last record has digest {tail_digest} "
                f"(sequence {sequence}), but the checkpoint recorded "
                f"{recorded} (sequence {recorded_sequence}). The log was "
                "truncated or rewritten outside the store."
            )

        # R6: when an anchor key is configured, the checkpoint must carry
        # a valid anchor MAC; a forged or unsigned checkpoint is refused.
        if self._anchor_key is not None:
            provided = document.get("anchor_mac")
            key_id = document.get("anchor_key_id")
            if not provided:
                reasons.append(
                    "the event checkpoint has no anchor MAC although an "
                    "anchor key is configured; refusing (fail-closed)"
                )
            elif key_id not in self._anchor_keys:
                reasons.append(
                    f"no retained checkpoint anchor key matches "
                    f"anchor_key_id {key_id!r}; refusing"
                )
            elif not verify_mac(
                self._anchor_keys[key_id],
                _anchor_payload(self.log_path, recorded_sequence, recorded),
                provided,
            ):
                reasons.append(
                    "the checkpoint anchor MAC does not verify; the "
                    "checkpoint was forged or the log was rewritten; refusing"
                )
            else:
                report["anchor_mac_valid"] = True
            report["anchored"] = "checkpoint"

        # Optional external anchor: cross-check the independently stored
        # tail. If it disagrees, the log or the checkpoint was altered.
        if self.external_anchor_path is not None:
            report["anchored"] = "checkpoint+external"
            external = self._read_external()
            if external is None:
                reasons.append(
                    f"the external anchor at {self.external_anchor_path} "
                    "is missing; refusing (fail-closed)"
                )
            else:
                if (
                    external.get("tail_digest") != recorded
                    or external.get("sequence") != recorded_sequence
                ):
                    reasons.append(
                        "the external anchor disagrees with the checkpoint; "
                        "the log or checkpoint was altered; refusing"
                    )
                if self._anchor_key is not None:
                    ext_provided = external.get("anchor_mac")
                    external_key_id = external.get("anchor_key_id")
                    external_key = self._anchor_keys.get(external_key_id)
                    if (
                        not ext_provided
                        or external_key is None
                        or not verify_mac(
                            external_key,
                            _anchor_payload(
                                self.log_path,
                                external.get("sequence", -1),
                                external.get("tail_digest", ""),
                            ),
                            ext_provided,
                        )
                    ):
                        reasons.append(
                            "the external anchor MAC does not verify; refusing"
                        )

        if reasons:
            return "\n".join(reasons), report
        return None, report

    def _read_external(self) -> Optional[Dict[str, Any]]:
        if self.external_anchor_path is None:
            return None
        try:
            raw = self.external_anchor_path.read_text(encoding="utf-8")
            document = json.loads(raw)
        except (OSError, ValueError):
            return None
        return document if isinstance(document, dict) else None


__all__ = [
    "CHECKPOINT_SUFFIX",
    "CHECKPOINT_VERSION",
    "CheckpointError",
    "EventCheckpoint",
]
