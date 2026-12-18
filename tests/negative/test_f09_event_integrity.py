"""F09: the JSONL event log redacts credentials and fsyncs file+dir.

The event store is the audit trail: it must not persist a credential,
and an appended event must be durable (file and directory fsync), not
just visible in the page cache.
"""

from __future__ import annotations

import json
import os

import pytest

import memassure.core.contracts.event_store as event_store_module
from memassure.core.contracts.event_store import JsonlEventStore
from memassure.core.domain.redaction import RedactionLevel

SECRET = "hunter2"
TOKEN = "tok123"
BEARER = "abcdefghijklmnop"


def _event(**extra) -> dict:
    base = {
        "event": "test.event",
        "operation_id": "op_f09",
        "operation_type": "memory.write",
        "mode": "isolated_test",
        "target": "bank",
        "status": "succeeded",
    }
    base.update(extra)
    return base


def _payload(event: dict) -> str:
    # The event record stores the extra keys under "payload".
    return json.dumps(event.get("payload", event), sort_keys=True)


def test_event_payload_is_redacted_and_chain_valid(tmp_path) -> None:
    store = JsonlEventStore(tmp_path / "events.jsonl")
    store.append(
        _event(
            password=SECRET,
            api_token=TOKEN,
            context={
                "headers": {"authorization": f"Bearer {BEARER}"},
                "note": "keep me",
            },
        )
    )

    events = store.read()
    assert len(events) == 1
    serialized = _payload(events[0])

    assert SECRET not in serialized
    assert TOKEN not in serialized
    assert BEARER not in serialized
    assert "keep me" in serialized

    # Redaction happens before the digest, so the chain still verifies.
    assert store.integrity()["valid"] is True


def test_credentials_are_redacted_at_off_level(tmp_path) -> None:
    store = JsonlEventStore(
        tmp_path / "events_off.jsonl", redaction_level=RedactionLevel.OFF
    )
    store.append(_event(password=SECRET, api_token=TOKEN))

    serialized = _payload(store.read()[0])
    assert SECRET not in serialized
    assert TOKEN not in serialized


def test_append_fsyncs_file_and_directory(tmp_path, monkeypatch) -> None:
    file_checks: list[int] = []
    real_fsync = os.fsync

    def counting_fsync(fd):
        file_checks.append(fd)
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", counting_fsync)

    dir_calls = []
    real_fsync_directory = event_store_module.fsync_directory

    def counting_fsync_directory(path):
        dir_calls.append(path)
        return real_fsync_directory(path)

    monkeypatch.setattr(event_store_module, "fsync_directory", counting_fsync_directory)

    store = JsonlEventStore(tmp_path / "events_durable.jsonl")
    store.append(_event(note="ordinary"))

    assert file_checks, "the append did not fsync the file"
    assert dir_calls == [tmp_path], "the append did not fsync the directory"
