"""F07: evidence source redaction, id traversal, chmod and fsync.

The evidence store must redact the *source* as well as the payload,
refuse ids that are not a single filename component, fail closed when
chmod cannot tighten a path, and fsync before/after the rename.
"""

from __future__ import annotations

import json
import os

import pytest

from memassure.core.domain.check import CheckResult
from memassure.core.evidence.store import EvidenceRecord, EvidenceStore


def _record(**kwargs) -> EvidenceRecord:
    base = dict(
        evidence_id="ev_custom",
        operation_id="op_f07",
        evidence_type="validation",
        subject="subject",
        status=CheckResult.PASS,
    )
    base.update(kwargs)
    return EvidenceRecord(**base)


def test_source_is_redacted_on_build_and_write(tmp_path) -> None:
    store = EvidenceStore(tmp_path / "ev")
    record = store.build(
        operation_id="op_f07",
        evidence_type="validation",
        subject="subject",
        status=CheckResult.PASS,
        payload={"note": "ok"},
        source={"password": "hunter2", "api_token": "tok123", "host": "h1"},
    )

    assert "hunter2" not in json.dumps(record.source)
    assert "tok123" not in json.dumps(record.source)
    assert record.source.get("host") == "h1"

    path = store.write(record)
    raw = path.read_text(encoding="utf-8")
    assert "hunter2" not in raw
    assert "tok123" not in raw

    loaded = store.read(record.evidence_id)
    assert loaded is not None
    assert "hunter2" not in json.dumps(loaded["source"])
    assert loaded["source"].get("host") == "h1"


def test_directly_built_record_source_is_redacted_on_write(tmp_path) -> None:
    store = EvidenceStore(tmp_path / "ev_direct")
    record = _record(
        evidence_id="ev_direct1",
        source={"api_token": "tok123", "password": "hunter2"},
    )

    path = store.write(record)

    assert "tok123" not in path.read_text(encoding="utf-8")
    assert "hunter2" not in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("bad_id", ["../escape", "a/b", "..", ".", "x/y/z", ""])
def test_unsafe_evidence_id_is_refused(tmp_path, bad_id: str) -> None:
    store = EvidenceStore(tmp_path / "ev_traversal")

    with pytest.raises(ValueError):
        store.write(_record(evidence_id=bad_id))

    assert store.read(bad_id) is None


def test_chmod_failure_fails_closed(tmp_path, monkeypatch) -> None:
    store = EvidenceStore(tmp_path / "ev_chmod")
    real_chmod = os.chmod

    def denying_chmod(path, mode):
        if str(path).endswith("ev_chmod"):
            raise OSError("chmod denied by test")
        return real_chmod(path, mode)

    monkeypatch.setattr(os, "chmod", denying_chmod)
    record = store.build(
        operation_id="op_f07",
        evidence_type="validation",
        subject="subject",
        status=CheckResult.PASS,
    )

    with pytest.raises(OSError):
        store.write(record)


def test_write_fsyncs_and_sets_modes(tmp_path, monkeypatch) -> None:
    calls: list[int] = []
    real_fsync = os.fsync

    def counting_fsync(fd):
        calls.append(fd)
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", counting_fsync)
    store = EvidenceStore(tmp_path / "ev_modes")
    record = store.build(
        operation_id="op_f07",
        evidence_type="validation",
        subject="subject",
        status=CheckResult.PASS,
    )

    path = store.write(record)

    assert calls, "the evidence write did not fsync"
    assert (tmp_path / "ev_modes").stat().st_mode & 0o777 == 0o700
    assert path.stat().st_mode & 0o777 == 0o600
