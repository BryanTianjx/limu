"""Evidence MAC -- make evidence authenticity provable, not just tamper-evident.

REV-009-R5 (F-006): a SHA-256 record hash proves a record was not changed
by someone who does not recompute the hash. It does not prove the record
came from a trusted producer: anyone who can write the store can edit a
record and recompute the hash, and ``verify`` passes.

This module adds an optional HMAC-SHA256 MAC over the canonical record,
under a key that lives *outside* the evidence directory (see
:mod:`memassure.core.contracts.keyring`, which refuses a key co-located
with the data). With a key configured, a record carries ``mac`` and
``mac_key_id``; a verifier with the same key can then tell "edited by
someone who also recomputed the hash" apart from "edited by someone who
does not have the key".

Without a key the store behaves exactly as before (integrity-only) and
says so explicitly: ``authenticity == "integrity-only"``. It does not
claim authenticity it does not have.

The MAC covers every field of the record except ``mac`` and
``mac_key_id`` themselves, over the canonical JSON form, so key order
and whitespace changes do not invalidate it but any content change does.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional, Tuple

from memassure.core.contracts.keyring import (
    key_fingerprint,
    mac,
    verify_mac as _verify_mac,
)

#: Environment variable holding the evidence MAC key (raw/base64/hex).
#: Distinct from the anchor key (MEMASSURE_ANCHOR_KEY(_FILE)): the
#: evidence MAC and the checkpoint anchor are separate trust domains
#: and must not share one key (REV-009-R5/R6).
EVIDENCE_MAC_KEY_ENV = "MEMASSURE_EVIDENCE_MAC_KEY"
EVIDENCE_MAC_KEY_FILE_ENV = "MEMASSURE_EVIDENCE_MAC_KEY_FILE"
EVIDENCE_MAC_KEYRING_FILE_ENV = "MEMASSURE_EVIDENCE_MAC_KEYRING_FILE"

#: Fields added by the MAC itself; never covered by the MAC.
MAC_FIELDS = ("mac", "mac_key_id")

#: The content hash is added after the MAC; it must not be covered by
#: the MAC either (otherwise the MAC and the hash would each depend on
#: the other, which is circular).
HASH_FIELD = "record_hash"


def _canonical(record: Dict[str, Any]) -> bytes:
    """Canonical bytes of the record, excluding MAC and hash fields."""
    payload = {
        k: v
        for k, v in record.items()
        if k not in MAC_FIELDS and k != HASH_FIELD
    }
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")


def compute_mac(key: bytes, record: Dict[str, Any]) -> str:
    """The MAC of *record* under *key*."""
    return mac(key, _canonical(record))


def attach_mac(
    record: Dict[str, Any], key: bytes, *, key_id: Optional[str] = None
) -> Dict[str, Any]:
    """Return a copy of *record* with ``mac`` and ``mac_key_id`` set.

    Args:
        record: the stored record (without MAC fields).
        key: the MAC key.
        key_id: optional key identifier; defaults to the key fingerprint.

    Returns:
        A new dict; the input is not mutated.
    """
    out = dict(record)
    out["mac_key_id"] = key_id or key_fingerprint(key)
    out["mac"] = compute_mac(key, out)
    return out


def verify_mac(
    record: Dict[str, Any], key: bytes
) -> Tuple[bool, str]:
    """Check *record*'s MAC under *key*.

    Returns:
        ``(ok, reason)``. ``ok`` is False when the MAC is missing, the
        key id does not match the key used, or the MAC differs.
    """
    expected_key_id = record.get("mac_key_id")
    actual_key_id = key_fingerprint(key)
    if expected_key_id and expected_key_id != actual_key_id:
        return False, (
            f"the record was signed with a different key "
            f"(mac_key_id {expected_key_id!r}, current key "
            f"{actual_key_id!r}); refusing"
        )
    provided = record.get("mac")
    if not provided:
        return False, "the record has no MAC"
    if not _verify_mac(key, _canonical(record), provided):
        return False, "the MAC does not match; the record was modified"
    return True, ""


__all__ = [
    "MAC_FIELDS",
    "EVIDENCE_MAC_KEY_ENV",
    "EVIDENCE_MAC_KEY_FILE_ENV",
    "EVIDENCE_MAC_KEYRING_FILE_ENV",
    "attach_mac",
    "compute_mac",
    "verify_mac",
]
