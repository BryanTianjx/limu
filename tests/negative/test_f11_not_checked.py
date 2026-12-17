"""F11: a step that did not run must never be reported as PASS.

The provider marks read-only/write-not-requested/cleanup-not-requested
stages with ``not_checked``; the application layer maps them to
``NOT_CHECKED`` (and a skipped cleanup likewise), not PASS.
"""

from __future__ import annotations

from typing import Any, cast

from memassure.core.application.integration import (
    CheckResult,
    _e2e_cleanup_check,
    _e2e_stage_check,
)
from memassure.core.contracts.operations import E2EResult
from memassure.providers.hindsight.e2e import MemoryLoopResult, render_report


def test_not_checked_stage_is_not_pass() -> None:
    name, severity, detail = _e2e_stage_check(
        "retain",
        {
            "name": "retain",
            "ok": True,
            "detail": "not checked (read-only)",
            "not_checked": True,
        },
        write_probe=False,
    )
    assert name == "retain"
    assert severity is CheckResult.NOT_CHECKED
    assert "not checked" in detail


def test_skipped_write_is_not_pass() -> None:
    name, severity, _ = _e2e_stage_check(
        "write",
        {"name": "write", "ok": True, "detail": "", "not_checked": False},
        write_probe=False,
    )
    assert name == "write"
    assert severity is CheckResult.NOT_CHECKED


def test_failed_critical_stage_still_fails() -> None:
    _, severity, _ = _e2e_stage_check(
        "recall",
        {"name": "recall", "ok": False, "detail": "boom", "not_checked": False},
        write_probe=True,
    )
    assert severity is CheckResult.FAIL


def test_cleanup_not_requested_is_not_pass() -> None:
    name, severity, detail = _e2e_cleanup_check(
        {"ok": False, "detail": "unused"}, cleanup_requested=False
    )
    assert name == "e2e.cleanup"
    assert severity is CheckResult.NOT_CHECKED
    assert "not requested" in detail


def test_cleanup_requested_but_failed_fails() -> None:
    _, severity, _ = _e2e_cleanup_check(
        {"ok": False, "detail": "leftover marker memory"},
        cleanup_requested=True,
    )
    assert severity is CheckResult.FAIL


def test_cleanup_ok_passes() -> None:
    _, severity, _ = _e2e_cleanup_check(
        {"ok": True, "detail": "retired and verified"}, cleanup_requested=True
    )
    assert severity is CheckResult.PASS


def test_read_only_loop_marks_not_checked(monkeypatch) -> None:
    import memassure.providers.hindsight.e2e as e2e

    monkeypatch.setattr(e2e, "mcp_handshake", lambda url: "sess-1234567890")
    monkeypatch.setattr(e2e, "mcp_tools", lambda url, sid: ["retain", "recall"])

    class FakeAPI:
        def health(self):
            return {"status": "healthy"}

        def version(self):
            return {"api_version": "v1"}

        def bank_ids(self):
            return ["bank"]

    result = e2e.run_memory_loop(
        "http://localhost:9999",
        "bank",
        write_probe=False,
        api=cast(Any, FakeAPI()),
    )
    stages = {stage.name: stage for stage in result.stages}

    assert stages["retain"].not_checked is True
    assert stages["recall"].not_checked is True
    # A read-only run stops before the cleanup stage; the synthetic
    # e2e.cleanup NOT_CHECKED is covered by _e2e_cleanup_check.
    assert "cleanup" not in stages
    assert result.cleaned is False


def test_write_flow_cleanup_not_requested_is_not_checked(monkeypatch) -> None:
    import uuid as uuid_mod

    import memassure.providers.hindsight.e2e as e2e

    monkeypatch.setattr(
        e2e.uuid, "uuid4", lambda: uuid_mod.UUID("12345678123456781234567812345678")
    )
    marker = f"{e2e.PROBE_MARKER_PREFIX} 123456781234"
    monkeypatch.setattr(e2e, "mcp_handshake", lambda url: "sess-1234567890")
    monkeypatch.setattr(e2e, "mcp_tools", lambda url, sid: ["retain", "recall"])
    monkeypatch.setattr(e2e, "mcp_call", lambda *a, **k: object())
    monkeypatch.setattr(e2e, "mcp_text", lambda response: "")
    monkeypatch.setattr(e2e, "mcp_json", lambda response: {"status": "completed"})
    monkeypatch.setattr(e2e, "_mcp_call_text", lambda *a, **k: marker)

    class FakeAPI:
        def health(self):
            return {"status": "healthy"}

        def version(self):
            return {"api_version": "v1"}

        def bank_ids(self):
            return ["bank"]

        def list_memories(self, bank_id, limit=50, offset=0):
            return {"items": [{"id": "m1", "text": marker}]}

        def update_memory(self, *a, **k):
            raise AssertionError("cleanup must not run when not requested")

    result = e2e.run_memory_loop(
        "http://localhost:9999",
        "bank",
        write_probe=True,
        cleanup=False,
        api=cast(Any, FakeAPI()),
    )
    stages = {stage.name: stage for stage in result.stages}

    assert stages["retain"].ok is True
    assert stages["recall"].ok is True
    assert stages["cleanup"].not_checked is True
    assert result.cleaned is False


def test_e2e_result_ok_is_false_with_not_checked() -> None:
    result = E2EResult(
        stages=[
            {"name": "retain", "ok": True, "not_checked": True},
            {"name": "recall", "ok": True, "not_checked": False},
        ]
    )
    assert result.ok is False


def test_render_report_ok_is_false_when_not_checked() -> None:
    result = MemoryLoopResult(client="test", bank_id="bank")
    result.add("retain", True, "not checked", not_checked=True)
    report = render_report(result)
    assert report["ok"] is False
    assert report["not_checked"] == ["retain"]
