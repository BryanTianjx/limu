"""NEG-EVENT-001, NEG-EVID-001 and NEG-OP-001 -- the audit trail.

MEMASSURE-AUD-002 findings F11, F12 and F13:

* the event store existed but nothing injected it, so the audit trail
  was empty in every real run;
* the evidence checksum was described as more than it was -- it is a
  *record integrity* checksum, not a chain;
* the operation status could move freely, so a terminal operation could
  go back to running.

These tests assert:

* NEG-EVENT-001 -- the default CLI, SDK and MCP paths all persist
  events that can be queried afterwards;
* an unwritable event store fails loudly rather than silently
  succeeding;
* NEG-EVID-001 -- tampering with a historical event breaks the chain;
* a permission failure is explicit;
* NEG-OP-001 -- an illegal transition out of a terminal state is
  refused.
"""
from __future__ import annotations

import json
import os
import stat
import tempfile
from pathlib import Path

import pytest

from memassure.core.contracts.event_store import (
    EVENT_SCHEMA_VERSION,
    EventStoreError,
    JsonlEventStore,
    compute_digest,
)
from memassure.core.domain.operation import (
    IllegalOperationTransition,
    OperationStatus,
    can_transition,
)


def _event(name: str = "started") -> dict:
    """A minimal event."""
    return {
        "event": name,
        "operation_id": "op_test",
        "operation_type": "test.apply",
        "mode": "apply",
        "target": "target",
        "status": "RUNNING",
    }


# ── NEG-EVENT-001 ───────────────────────────────────────────────────────

def test_neg_event_001_the_default_cli_path_persists_events() -> None:
    """NEG-EVENT-001: a CLI run leaves queryable events behind."""
    import subprocess
    import sys

    repo_root = Path(__file__).resolve().parents[2]
    home = tempfile.mkdtemp()

    env = dict(os.environ)
    env["XDG_CONFIG_HOME"] = home
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)

    result = subprocess.run(
        [sys.executable, "-m", "memassure.apps.cli", "doctor", "--output", "json"],
        capture_output=True,
        text=True,
        cwd=repo_root,
        env=env,
    )
    assert result.returncode in (0, 1, 2), result.stderr

    log = Path(home) / "memassure" / "events" / "operations.jsonl"
    assert log.exists(), f"the event log was not created at {log}"

    events = [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
    assert events, "the event log is empty"

    # The events are correlated to the operation.
    operation_ids = {e["operation_id"] for e in events}
    assert len(operation_ids) == 1, (
        f"the events do not share one operation id: {operation_ids}"
    )
    assert next(iter(operation_ids)).startswith("op_")

    # And the chain is intact.
    store = JsonlEventStore(log)
    assert store.verify_chain() is True


def test_neg_event_001_the_default_sdk_path_persists_events() -> None:
    """NEG-EVENT-001: the SDK path persists events too."""
    home = tempfile.mkdtemp()
    previous = os.environ.get("XDG_CONFIG_HOME")
    os.environ["XDG_CONFIG_HOME"] = home
    try:
        from memassure.sdk import MemAssure

        client = MemAssure()
        client.doctor()

        log = Path(home) / "memassure" / "events" / "operations.jsonl"
        assert log.exists(), f"the SDK did not create the event log at {log}"
        events = [
            json.loads(line)
            for line in log.read_text().splitlines()
            if line.strip()
        ]
        assert events, "the SDK's event log is empty"
        assert JsonlEventStore(log).verify_chain() is True
    finally:
        if previous is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = previous


def test_neg_event_001_the_default_mcp_path_persists_events() -> None:
    """NEG-EVENT-001: the MCP path persists events too."""
    home = tempfile.mkdtemp()
    previous = os.environ.get("XDG_CONFIG_HOME")
    os.environ["XDG_CONFIG_HOME"] = home
    try:
        from memassure.mcp import MemAssureMCPServer

        server = MemAssureMCPServer()
        assert server.client.events is not None, (
            "the MCP server has no event store on the default path"
        )
        server.client.doctor()

        log = Path(home) / "memassure" / "events" / "operations.jsonl"
        assert log.exists(), f"the MCP server did not create {log}"
        assert JsonlEventStore(log).verify_chain() is True
    finally:
        if previous is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = previous


def test_the_events_can_be_queried_for_one_operation() -> None:
    """The events are correlated: they can be read back per operation."""
    store = JsonlEventStore(Path(tempfile.mkdtemp()) / "events.jsonl")
    store.append({**_event("started"), "operation_id": "op_a"})
    store.append({**_event("completed"), "operation_id": "op_a"})
    store.append({**_event("started"), "operation_id": "op_b"})

    assert len(store.read()) == 3
    assert len(store.read_for_operation("op_a")) == 2
    assert len(store.read_for_operation("op_b")) == 1
    assert store.read_for_operation("op_missing") == []


# ── the event store must fail loudly ───────────────────────────────────

def test_an_unwritable_event_store_raises_rather_than_pretending() -> None:
    """A store that cannot be written must not report success."""
    directory = Path(tempfile.mkdtemp())
    # A directory where the log file should be: the file cannot be
    # created.
    blocked = directory / "operations.jsonl"
    blocked.mkdir()

    store = JsonlEventStore(blocked)
    with pytest.raises(EventStoreError):
        store.append(_event())


def test_a_file_where_the_directory_should_be_raises() -> None:
    """The event log needs a real directory to live in."""
    blocker = Path(tempfile.mkdtemp()) / "a_file"
    blocker.write_text("i am a file, not a directory")

    store = JsonlEventStore(blocker / "events.jsonl")
    with pytest.raises(EventStoreError):
        store.append(_event())


def test_the_file_permissions_are_set_at_creation() -> None:
    """The log must never be readable by others, even briefly."""
    directory = Path(tempfile.mkdtemp())
    log = directory / "events.jsonl"
    store = JsonlEventStore(log)
    store.append(_event())

    assert stat.S_IMODE(log.stat().st_mode) == 0o600
    assert stat.S_IMODE(log.parent.stat().st_mode) == 0o700


def test_a_corrupt_line_is_reported_rather_than_hidden() -> None:
    """A truncated line is reported by the integrity check."""
    directory = Path(tempfile.mkdtemp())
    log = directory / "events.jsonl"
    store = JsonlEventStore(log)
    store.append(_event("started"))
    store.append(_event("completed"))

    with open(log, "a", encoding="utf-8") as handle:
        handle.write("{this is not json\n")

    report = store.integrity()
    assert report["corrupt_lines"], "the corrupt line was not reported"
    assert report["chain_valid"] is True, (
        "the valid records before the corruption should still verify"
    )


# ── NEG-EVID-001: the chain ─────────────────────────────────────────────

def test_neg_evidence_001_tampering_with_a_historical_event_breaks_the_chain() -> None:
    """NEG-EVID-001: editing an old event is detected.

    The chain is what makes the log *evidence* rather than a log: each
    event carries the digest of the one before it, so changing one
    record breaks every digest after it.
    """
    directory = Path(tempfile.mkdtemp())
    log = directory / "events.jsonl"
    store = JsonlEventStore(log)
    store.append({**_event("started"), "operation_id": "op_a"})
    store.append({**_event("completed"), "operation_id": "op_a"})
    store.append({**_event("started"), "operation_id": "op_b"})

    assert store.verify_chain() is True

    # Tamper with the first event: change its target.
    lines = log.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[0])
    first["target"] = "somewhere-else"
    lines[0] = json.dumps(first, ensure_ascii=False, default=str)
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")

    report = store.integrity()
    assert report["chain_valid"] is False, (
        "the tampering was not detected"
    )
    assert report["broken_at"] == 1
    assert "altered" in report["reason"]


def test_neg_evidence_001_removing_an_event_breaks_the_chain() -> None:
    """NEG-EVID-001: removing a record is detected too."""
    directory = Path(tempfile.mkdtemp())
    log = directory / "events.jsonl"
    store = JsonlEventStore(log)
    for index in range(3):
        store.append({**_event("started"), "operation_id": f"op_{index}"})

    lines = log.read_text(encoding="utf-8").splitlines()
    del lines[1]
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")

    report = store.integrity()
    assert report["chain_valid"] is False
    assert "removed or reordered" in report["reason"]


def test_the_digest_covers_every_field_except_itself() -> None:
    """The digest is computed over the canonical content."""
    record = {
        "schema_version": EVENT_SCHEMA_VERSION,
        "sequence": 1,
        "event": "started",
        "operation_id": "op_x",
        "payload": {"a": 1},
    }
    digest = compute_digest(record)
    assert digest == compute_digest(record)

    # Changing any field changes the digest.
    changed = dict(record, operation_id="op_y")
    assert compute_digest(changed) != digest

    # The digest field itself is excluded, so it can be set afterwards.
    assert compute_digest(dict(record, digest=digest)) == digest


def test_the_evidence_record_declares_what_its_hash_is() -> None:
    """The evidence checksum is a record integrity check, not a chain.

    The capability must be described as what it is: a checksum that
    proves *this* record was not altered. The chain is the event log's
    job, and the two must not be conflated.
    """
    from memassure.core.evidence.store import EvidenceStore

    store = EvidenceStore(Path(tempfile.mkdtemp()))
    record = store.build(
        operation_id="op_x",
        evidence_type="execution",
        subject="s",
        status=None or __import__(
            "memassure.core.domain.check", fromlist=["CheckResult"]
        ).CheckResult.PASS,
    )
    store.write(record)
    assert record.record_hash, "the evidence record has no hash"

    # The evidence record does not claim to be a chain.
    source = (
        Path(__file__).resolve().parents[2]
        / "core"
        / "src"
        / "memassure"
        / "core"
        / "evidence"
        / "store.py"
    ).read_text(encoding="utf-8")
    assert "record_hash" in source
    # The word "chain" must not be used to describe the evidence
    # record's hash.
    for line in source.splitlines():
        if "chain" in line.lower():
            assert "event" in line.lower(), (
                f"the evidence store mentions a chain without the event log: {line}"
            )


# ── NEG-OP-001: the operation state machine ─────────────────────────────

def test_neg_op_001_a_terminal_operation_cannot_move_again() -> None:
    """NEG-OP-001: a terminal state is terminal."""
    from memassure.core.domain.operation import (
        OperationContext,
        OperationStatus,
    )
    from memassure.core.domain.operation import ExecutionMode

    context = OperationContext(
        operation_type="test", mode=ExecutionMode.READ_ONLY
    )
    context.mark_running()
    context.mark_succeeded()

    for method in ("mark_running", "mark_failed", "mark_planned"):
        with pytest.raises(IllegalOperationTransition):
            getattr(context, method)()

    # A cancelled operation is terminal too.
    context2 = OperationContext(
        operation_type="test", mode=ExecutionMode.READ_ONLY
    )
    context2.mark_cancelled()
    with pytest.raises(IllegalOperationTransition):
        context2.mark_succeeded()


def test_neg_op_001_the_transition_matrix_is_the_only_source_of_truth() -> None:
    """NEG-OP-001: every state has a declared transition set."""
    from memassure.core.domain.operation import OPERATION_TRANSITIONS

    for status in OperationStatus:
        assert status in OPERATION_TRANSITIONS, (
            f"{status} has no declared transitions"
        )

    # The terminal states have no outgoing transition.
    for terminal in (
        OperationStatus.SUCCEEDED,
        OperationStatus.FAILED,
        OperationStatus.CANCELLED,
    ):
        assert OPERATION_TRANSITIONS[terminal] == (), (
            f"{terminal} must be terminal"
        )
        assert not can_transition(terminal, OperationStatus.RUNNING)


def test_the_legal_transitions_are_accepted() -> None:
    """The matrix does not block the real lifecycle."""
    assert can_transition(OperationStatus.PENDING, OperationStatus.RUNNING)
    assert can_transition(OperationStatus.RUNNING, OperationStatus.SUCCEEDED)
    assert can_transition(OperationStatus.RUNNING, OperationStatus.FAILED)
    assert can_transition(
        OperationStatus.PENDING, OperationStatus.AWAITING_AUTHORIZATION
    )
    assert not can_transition(
        OperationStatus.PENDING, OperationStatus.SUCCEEDED
    )
