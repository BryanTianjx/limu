"""REV-009 R5/R6 -- evidence MAC (F-006) and checkpoint signing (F-004 tail).

Each test follows the three-part shape:

* **malicious** -- the exact attack (tamper + rehash; forge checkpoint),
  asserted to be refused;
* **equivalent encoding** -- a different but semantically identical
  representation (key order / whitespace / re-serialization) that must
  still pass, so the fix is not "reject everything";
* **legitimate** -- the happy path still works.

The key is deliberately placed OUTSIDE the data directory: the
keyring refuses a co-located key, because the data writer could replace
it.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path

import pytest

from memassure.core.contracts.event_checkpoint import CheckpointError, EventCheckpoint
from memassure.core.contracts.event_store import JsonlEventStore
from memassure.core.contracts.keyring import KeyringError
from memassure.core.evidence.mac import attach_mac, verify_mac
from memassure.core.evidence.store import EvidenceStore, record_hash
from memassure.core.domain.check import CheckResult

_KEY = base64.b64encode(b"0" * 32).decode()


def _write_key(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_KEY, encoding="utf-8")
    os.chmod(path, 0o600)
    return path


def _record(operation_id: str = "op1") -> dict:
    return {
        "evidence_id": f"ev_{operation_id}",
        "operation_id": operation_id,
        "evidence_type": "environment",
        "subject": "bank",
        "status": "pass",
        "sanitized_payload": {"a": 1},
        "source": {},
    }


# ═══════════════════════════════════════════════════════════════════════
# R5 -- evidence MAC
# ═══════════════════════════════════════════════════════════════════════


def test_r5_legitimate_record_with_key_is_valid(tmp_path):
    """Legitimate: MAC key configured, write then verify passes."""
    key = _write_key(tmp_path / "keys" / "ev.key")
    store = EvidenceStore(tmp_path / "evidence", mac_key_path=key)
    path = store.write(
        store.build(
            operation_id="op1",
            evidence_type="environment",
            subject="bank",
            status=CheckResult.PASS,
            payload={"a": 1},
        )
    )
    result = store.verify(path)
    assert result["integrity"] == "ok"
    assert result["authenticity"] == "ok"
    assert result["valid"] is True


def test_r5_tampered_and_rehashed_is_refused_by_mac(tmp_path):
    """Malicious: edit payload, recompute the SHA-256, do NOT re-MAC.

    The whole point of F-006: the old hash-only verify passed this.
    Now integrity stays ok but authenticity fails and valid=False.
    """
    key = _write_key(tmp_path / "keys" / "ev.key")
    store = EvidenceStore(tmp_path / "evidence", mac_key_path=key)
    path = store.write(
        store.build(
            operation_id="op1",
            evidence_type="environment",
            subject="bank",
            status=CheckResult.PASS,
            payload={"a": 1},
        )
    )
    record = json.loads(path.read_text())
    record["sanitized_payload"]["a"] = 999  # the attack
    record["record_hash"] = record_hash(record)  # attacker recomputes hash
    path.write_text(json.dumps(record))

    result = store.verify(path)
    assert result["integrity"] == "ok"          # hash still matches
    assert result["authenticity"] == "failed"   # MAC catches it
    assert result["valid"] is False


def test_r5_reencoded_identical_record_still_passes(tmp_path):
    """Equivalent encoding: reorder keys / re-indent, same content.

    The MAC covers the canonical form, so a re-serialization that does
    not change values must still verify -- the fix is not "reject all
    reserializations".
    """
    key = _write_key(tmp_path / "keys" / "ev.key")
    store = EvidenceStore(tmp_path / "evidence", mac_key_path=key)
    path = store.write(
        store.build(
            operation_id="op1",
            evidence_type="environment",
            subject="bank",
            status=CheckResult.PASS,
            payload={"a": 1, "b": 2},
        )
    )
    record = json.loads(path.read_text())
    # Re-serialize with sorted keys and different whitespace; same values.
    path.write_text(json.dumps(record, sort_keys=True, indent=4))
    result = store.verify(path)
    assert result["authenticity"] == "ok"
    assert result["valid"] is True


def test_r5_without_key_is_explicit_integrity_only(tmp_path):
    """No key: verify says integrity-only and does NOT claim authenticity."""
    store = EvidenceStore(tmp_path / "evidence")
    path = store.write(
        store.build(
            operation_id="op1",
            evidence_type="environment",
            subject="bank",
            status=CheckResult.PASS,
            payload={"a": 1},
        )
    )
    result = store.verify(path)
    assert result["integrity"] == "ok"
    assert result["authenticity"] == "integrity-only"
    assert result["valid"] is True


def test_r5_mac_helpers_roundtrip_and_detect(tmp_path):
    """The standalone MAC helpers: attach then verify; tamper fails."""
    from memassure.core.contracts.keyring import load_key

    key = _write_key(tmp_path / "keys" / "k")
    loaded = load_key(key_path=key, data_dir=tmp_path / "data")
    assert loaded is not None
    record = _record()
    signed = attach_mac(record, loaded)
    ok, reason = verify_mac(signed, loaded)
    assert ok is True and reason == ""

    tampered = dict(signed)
    tampered["sanitized_payload"] = {"a": 2}
    ok2, _ = verify_mac(tampered, loaded)
    assert ok2 is False


def test_r5_key_co_located_with_data_is_refused(tmp_path):
    """The key must not live where the data lives."""
    data = tmp_path / "evidence"
    key = _write_key(data / "ev.key")  # inside the evidence dir
    with pytest.raises(KeyringError):
        EvidenceStore(data, mac_key_path=key)


def test_r5_over_permissive_key_is_refused(tmp_path):
    """A group/world-readable key is not a key."""
    key = tmp_path / "keys" / "bad.key"
    _write_key(key)
    os.chmod(key, 0o644)
    with pytest.raises(KeyringError):
        EvidenceStore(tmp_path / "evidence", mac_key_path=key)



def test_r5_dedicated_group_read_key_is_allowed(tmp_path):
    """A root-provisioned 0640 key may be read by its service group."""
    key = _write_key(tmp_path / "keys" / "service.key")
    os.chmod(key, 0o640)
    store = EvidenceStore(tmp_path / "evidence", mac_key_path=key)
    assert store.has_authenticity_key is True


def test_r5_final_symlink_key_path_is_refused(tmp_path):
    """The key loader must not follow a swapped final-component symlink."""
    key = _write_key(tmp_path / "keys" / "real.key")
    alias = tmp_path / "keys" / "alias.key"
    try:
        alias.symlink_to(key)
    except OSError:
        pytest.skip("symlink creation is unavailable on this platform")
    with pytest.raises(KeyringError):
        EvidenceStore(tmp_path / "evidence", mac_key_path=alias)



def test_r5_key_path_given_but_unreadable_is_refused(tmp_path):
    """An explicit key path that yields no key is an error, not silent."""
    missing = tmp_path / "keys" / "nope.key"
    with pytest.raises(KeyringError):
        EvidenceStore(tmp_path / "evidence", mac_key_path=missing)


# ═══════════════════════════════════════════════════════════════════════
# R6 -- checkpoint signing / external anchor
# ═══════════════════════════════════════════════════════════════════════


def _seeded_log(log: Path, anchor_key: Path, n: int = 2) -> JsonlEventStore:
    store = JsonlEventStore(log, anchor_key_path=anchor_key)
    for i in range(n):
        store.append(
            {
                "event": "e",
                "operation_id": f"op{i}",
                "operation_type": "t",
                "mode": "apply",
                "target": "b",
                "status": "ok",
            }
        )
    return store


def test_r6_legitimate_signed_checkpoint_verifies(tmp_path):
    """Legitimate: anchor key configured, appends and verify succeed."""
    key = _write_key(tmp_path / "keys" / "anchor.key")
    log = tmp_path / "data" / "events.jsonl"
    log.parent.mkdir()
    store = _seeded_log(log, key)
    checkpoint = EventCheckpoint(log, anchor_key_path=key)
    digest = store._checkpoint.recorded_digest()
    sequence = store._checkpoint.recorded_sequence()
    assert digest is not None and sequence is not None
    reason, report = checkpoint.verify(tail_digest=digest, sequence=sequence)
    assert reason is None
    assert report["anchored"] == "checkpoint"
    assert report["anchor_mac_valid"] is True


def test_r6_truncated_log_with_signed_checkpoint_is_refused(tmp_path):
    """Malicious: delete the tail, keep the signed checkpoint."""
    key = _write_key(tmp_path / "keys" / "anchor.key")
    log = tmp_path / "data" / "events.jsonl"
    log.parent.mkdir()
    store = _seeded_log(log, key, n=3)
    lines = log.read_text().splitlines()
    log.write_text(lines[0] + "\n")  # truncate to one record
    with pytest.raises(Exception) as excinfo:
        store.append(
            {
                "event": "e",
                "operation_id": "opX",
                "operation_type": "t",
                "mode": "apply",
                "target": "b",
                "status": "ok",
            }
        )
    assert "refusing" in str(excinfo.value).lower() or "truncat" in str(excinfo.value).lower()


def test_r6_forged_checkpoint_without_valid_mac_is_refused(tmp_path):
    """Malicious: rewrite the checkpoint with the right digest but a bogus MAC."""
    key = _write_key(tmp_path / "keys" / "anchor.key")
    log = tmp_path / "data" / "events.jsonl"
    log.parent.mkdir()
    store = _seeded_log(log, key, n=2)
    checkpoint_path = tmp_path / "data" / "events.jsonl.checkpoint"
    document = json.loads(checkpoint_path.read_text())
    document["anchor_mac"] = "0" * 64  # forge: right tail, wrong MAC
    checkpoint_path.write_text(json.dumps(document))

    with pytest.raises(Exception) as excinfo:
        store.append(
            {
                "event": "e",
                "operation_id": "opY",
                "operation_type": "t",
                "mode": "apply",
                "target": "b",
                "status": "ok",
            }
        )
    assert "anchor" in str(excinfo.value).lower() or "refusing" in str(excinfo.value).lower()


def test_r6_unsigned_checkpoint_with_key_configured_is_refused(tmp_path):
    """Fail-closed: a checkpoint with no anchor MAC is not trusted."""
    key = _write_key(tmp_path / "keys" / "anchor.key")
    log = tmp_path / "data" / "events.jsonl"
    log.parent.mkdir()
    store = _seeded_log(log, key, n=2)
    checkpoint_path = tmp_path / "data" / "events.jsonl.checkpoint"
    document = json.loads(checkpoint_path.read_text())
    document.pop("anchor_mac")  # strip the signature
    checkpoint_path.write_text(json.dumps(document))

    with pytest.raises(Exception) as excinfo:
        store.append(
            {
                "event": "e",
                "operation_id": "opZ",
                "operation_type": "t",
                "mode": "apply",
                "target": "b",
                "status": "ok",
            }
        )
    assert "anchor" in str(excinfo.value).lower() or "refusing" in str(excinfo.value).lower()


def test_r6_external_anchor_mismatch_is_refused(tmp_path):
    """Malicious: external anchor disagrees with the checkpoint."""
    key = _write_key(tmp_path / "keys" / "anchor.key")
    log = tmp_path / "data" / "events.jsonl"
    log.parent.mkdir()
    external = tmp_path / "out" / "anchor.json"
    store = JsonlEventStore(
        log, anchor_key_path=key, external_anchor_path=external
    )
    store.append(
        {
            "event": "e",
            "operation_id": "op1",
            "operation_type": "t",
            "mode": "apply",
            "target": "b",
            "status": "ok",
        }
    )
    # Now corrupt the external anchor's recorded tail.
    document = json.loads(external.read_text())
    document["tail_digest"] = "f" * 64
    external.write_text(json.dumps(document))

    with pytest.raises(Exception) as excinfo:
        store.append(
            {
                "event": "e",
                "operation_id": "op2",
                "operation_type": "t",
                "mode": "apply",
                "target": "b",
                "status": "ok",
            }
        )
    assert "external" in str(excinfo.value).lower() or "refusing" in str(excinfo.value).lower()


def test_r6_external_anchor_legitimate_passes(tmp_path):
    """Legitimate: with an external anchor, consistent appends succeed."""
    key = _write_key(tmp_path / "keys" / "anchor.key")
    log = tmp_path / "data" / "events.jsonl"
    log.parent.mkdir()
    external = tmp_path / "out" / "anchor.json"
    store = JsonlEventStore(
        log, anchor_key_path=key, external_anchor_path=external
    )
    for i in range(3):
        store.append(
            {
                "event": "e",
                "operation_id": f"op{i}",
                "operation_type": "t",
                "mode": "apply",
                "target": "b",
                "status": "ok",
            }
        )
    # A further append should work: the anchors agree.
    store.append(
        {
            "event": "e",
            "operation_id": "op3",
            "operation_type": "t",
            "mode": "apply",
            "target": "b",
            "status": "ok",
        }
    )
    assert len(store.read()) == 4


def test_r6_anchor_key_in_log_directory_is_refused(tmp_path):
    """The anchor key must not be in the log's directory."""
    data = tmp_path / "data"
    data.mkdir()
    key = _write_key(data / "anchor.key")  # same dir as the log
    log = data / "events.jsonl"
    with pytest.raises(KeyringError):
        JsonlEventStore(log, anchor_key_path=key)


def test_r6_no_key_legacy_behaviour_preserved(tmp_path):
    """Without a key, truncation is still caught by the digest mismatch."""
    log = tmp_path / "data" / "events.jsonl"
    log.parent.mkdir()
    store = JsonlEventStore(log)
    for i in range(2):
        store.append(
            {
                "event": "e",
                "operation_id": f"op{i}",
                "operation_type": "t",
                "mode": "apply",
                "target": "b",
                "status": "ok",
            }
        )
    lines = log.read_text().splitlines()
    log.write_text(lines[0] + "\n")  # truncate from 2 to 1
    with pytest.raises(Exception) as excinfo:
        store.append(
            {
                "event": "e",
                "operation_id": "op2",
                "operation_type": "t",
                "mode": "apply",
                "target": "b",
                "status": "ok",
            }
        )
    assert "refusing" in str(excinfo.value).lower() or "checkpoint" in str(excinfo.value).lower()


def test_rev010_f012_nested_key_inside_data_directory_is_refused(tmp_path):
    """A nested key is still writable by the data-directory owner."""
    from memassure.core.contracts.keyring import load_key

    data_dir = tmp_path / "evidence"
    nested_key = data_dir / "keys" / "mac.key"
    _write_key(nested_key)

    with pytest.raises(KeyringError, match="inside the data directory"):
        load_key(key_path=nested_key, data_dir=data_dir)


def test_rev010_f012_key_path_equal_to_data_directory_is_refused(tmp_path):
    """A directory itself must never be accepted as the key file."""
    from memassure.core.contracts.keyring import load_key

    data_dir = tmp_path / "evidence"
    data_dir.mkdir()
    with pytest.raises(KeyringError):
        load_key(key_path=data_dir, data_dir=data_dir)


def test_rev010_f018_external_anchor_inside_log_directory_is_refused(tmp_path):
    """The independent anchor must not share the log writer's directory."""
    log_dir = tmp_path / "events"
    log_dir.mkdir()
    log = log_dir / "events.jsonl"
    key = _write_key(tmp_path / "keys" / "anchor.key")
    external = log_dir / "anchors" / "external.json"

    with pytest.raises(CheckpointError, match="inside the event log directory"):
        EventCheckpoint(
            log,
            anchor_key_path=key,
            external_anchor_path=external,
        )


def test_rev010_f018_external_anchor_outside_log_directory_is_allowed(tmp_path):
    """A genuinely separate path remains supported."""
    log_dir = tmp_path / "events"
    log_dir.mkdir()
    log = log_dir / "events.jsonl"
    key = _write_key(tmp_path / "keys" / "anchor.key")
    external = tmp_path / "external-anchor" / "anchor.json"

    checkpoint = EventCheckpoint(
        log,
        anchor_key_path=key,
        external_anchor_path=external,
    )
    assert checkpoint.external_anchor_path == external



def _keyring_document(active_key: bytes, retired_keys: tuple[bytes, ...] = ()) -> dict:
    from memassure.core.contracts.keyring import key_fingerprint

    keys = (active_key, *retired_keys)
    return {
        "active_key_id": key_fingerprint(active_key),
        "keys": {key_fingerprint(key): key.hex() for key in keys},
    }


def test_rev010_f019_evidence_verifies_records_signed_by_retired_key(
    tmp_path, monkeypatch
):
    """Rotation retains historical verification while signing with the new key."""
    from memassure.core.contracts.keyring import key_fingerprint

    old_key = b"o" * 32
    new_key = b"n" * 32
    keyring_path = tmp_path / "evidence-keyring.json"
    evidence_dir = tmp_path / "evidence"
    keyring_path.write_text(
        json.dumps(_keyring_document(old_key)), encoding="utf-8"
    )
    os.chmod(keyring_path, 0o600)
    monkeypatch.setenv("MEMASSURE_EVIDENCE_MAC_KEYRING_FILE", str(keyring_path))

    old_store = EvidenceStore(evidence_dir)
    old_record_path = old_store.write(
        old_store.build(
            operation_id="before-rotation",
            evidence_type="environment",
            subject="provider",
            status=CheckResult.PASS,
        )
    )

    keyring_path.write_text(
        json.dumps(_keyring_document(new_key, (old_key,))), encoding="utf-8"
    )
    os.chmod(keyring_path, 0o600)
    rotated_store = EvidenceStore(evidence_dir)
    assert rotated_store.verify(old_record_path)["authenticity"] == "ok"

    new_record_path = rotated_store.write(
        rotated_store.build(
            operation_id="after-rotation",
            evidence_type="environment",
            subject="provider",
            status=CheckResult.PASS,
        )
    )
    new_record = json.loads(new_record_path.read_text(encoding="utf-8"))
    assert new_record["mac_key_id"] == key_fingerprint(new_key)
    assert rotated_store.verify(new_record_path)["authenticity"] == "ok"


def test_rev010_f019_checkpoint_verifies_retired_anchor_and_writes_active_key(
    tmp_path, monkeypatch
):
    """A rotated anchor key verifies old checkpoints and signs new tails."""
    from memassure.core.contracts.keyring import key_fingerprint

    old_key = b"a" * 32
    new_key = b"b" * 32
    keyring_path = tmp_path / "anchor-keyring.json"
    log_path = tmp_path / "logs" / "events.jsonl"
    keyring_path.write_text(
        json.dumps(_keyring_document(old_key)), encoding="utf-8"
    )
    os.chmod(keyring_path, 0o600)
    monkeypatch.setenv("MEMASSURE_ANCHOR_KEYRING_FILE", str(keyring_path))

    original = EventCheckpoint(log_path)
    original.write(tail_digest="1" * 64, sequence=1)

    keyring_path.write_text(
        json.dumps(_keyring_document(new_key, (old_key,))), encoding="utf-8"
    )
    os.chmod(keyring_path, 0o600)
    rotated = EventCheckpoint(log_path)
    mismatch, report = rotated.verify(tail_digest="1" * 64, sequence=1)
    assert mismatch is None
    assert report["anchor_mac_valid"] is True

    rotated.write(tail_digest="2" * 64, sequence=2)
    document = rotated.read()
    assert document is not None
    assert document["anchor_key_id"] == key_fingerprint(new_key)
    mismatch, report = rotated.verify(tail_digest="2" * 64, sequence=2)
    assert mismatch is None
    assert report["anchor_mac_valid"] is True



def test_rev010_f019_removed_retired_key_fails_closed(tmp_path, monkeypatch):
    """Removing a compromised retired key revokes historical verification."""
    old_key = b"x" * 32
    new_key = b"y" * 32
    keyring_path = tmp_path / "evidence-keyring.json"
    evidence_dir = tmp_path / "evidence"
    keyring_path.write_text(
        json.dumps(_keyring_document(old_key)), encoding="utf-8"
    )
    os.chmod(keyring_path, 0o600)
    monkeypatch.setenv("MEMASSURE_EVIDENCE_MAC_KEYRING_FILE", str(keyring_path))

    original = EvidenceStore(evidence_dir)
    record_path = original.write(
        original.build(
            operation_id="revoked-key-record",
            evidence_type="environment",
            subject="provider",
            status=CheckResult.PASS,
        )
    )

    # The old key is deliberately omitted from the new keyring.
    keyring_path.write_text(
        json.dumps(_keyring_document(new_key)), encoding="utf-8"
    )
    os.chmod(keyring_path, 0o600)
    rotated = EvidenceStore(evidence_dir)
    result = rotated.verify(record_path)
    assert result["authenticity"] == "failed"
    assert result["valid"] is False
    assert "no retained evidence MAC key" in result["reason"]



def test_rev010_f017_key_file_must_be_outside_service_uid_write_boundary(
    tmp_path, monkeypatch
):
    """A key file owned by the Agent UID is not a protected production key."""
    from memassure.core.contracts import keyring as keyring_module

    key = _write_key(tmp_path / "keys" / "service.key")
    st = key.stat()
    monkeypatch.setattr(
        keyring_module.os, "geteuid", lambda: st.st_uid
    )
    monkeypatch.setattr(
        keyring_module.os, "access", lambda *_args: False
    )
    assert keyring_module.is_host_protected_file(key) is False

    monkeypatch.setattr(
        keyring_module.os, "geteuid", lambda: st.st_uid + 1000
    )
    assert keyring_module.is_host_protected_file(key) is True
