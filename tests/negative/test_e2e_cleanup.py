"""F10: a cleanup that partially fails, retires nothing, or leaves a
marker memory behind must not report ``cleaned=True`` / a clean PASS."""

from __future__ import annotations

import pytest

from memassure.providers.hindsight.client import HindsightAPIError
from memassure.providers.hindsight.e2e import (
    LoopStatus,
    MemoryLoopResult,
    _perform_cleanup,
)

MARKER = "probe-f010"


class FakeAPI:
    def __init__(
        self,
        items,
        *,
        fail_update=(),
        extra_on_verify=False,
        list_error=None,
    ) -> None:
        self.items = list(items)
        self.fail_update = set(fail_update)
        self.extra_on_verify = extra_on_verify
        self.list_error = list_error
        self.updated: list[str] = []
        self.list_calls = 0

    def list_memories(self, bank_id, limit=200, offset=0, **kwargs):
        self.list_calls += 1
        if self.list_error:
            raise HindsightAPIError(self.list_error)
        items = list(self.items)
        if self.extra_on_verify and self.list_calls > 1:
            # A marker memory appeared after the cleanup pass (concurrent
            # write / API reintroduction).
            items.append({"id": "extra-marker", "text": f"{MARKER}-extra"})
        return {"items": items[offset : offset + limit]}

    def update_memory(self, bank_id, memory_id, payload):
        if memory_id in self.fail_update:
            raise HindsightAPIError("update denied")
        self.updated.append(memory_id)
        return {}


def _result() -> MemoryLoopResult:
    return MemoryLoopResult(client="test", bank_id="bank-f010")


def _cleanup_stage(result: MemoryLoopResult):
    return [stage for stage in result.stages if stage.name == "cleanup"][0]


def test_cleanup_retires_and_verifies() -> None:
    api = FakeAPI(
        [
            {"id": "m1", "text": f"{MARKER}-a"},
            {"id": "m2", "text": f"{MARKER}-b"},
            {"id": "customer", "text": "customer memory"},
        ]
    )
    result = _result()

    _perform_cleanup(result, api, "bank-f010", MARKER)

    assert result.cleaned is True
    # REV-008-F06: `ok` is the boolean form of "the whole loop was
    # verified" (status is PASS). This result holds only the cleanup
    # stage, so it is NOT ok -- it is partial evidence. The cleanup
    # stage itself passed, which is what this test is about.
    assert result.ok is False
    assert result.status is LoopStatus.PARTIAL
    stage = _cleanup_stage(result)
    assert stage.ok is True
    assert stage.evidence["removed"] == 2
    assert sorted(api.updated) == ["m1", "m2"]
    assert "customer" not in api.updated


def test_cleanup_partial_failure_is_not_clean() -> None:
    api = FakeAPI(
        [
            {"id": "m1", "text": f"{MARKER}-a"},
            {"id": "m2", "text": f"{MARKER}-b"},
        ],
        fail_update={"m2"},
    )
    result = _result()

    _perform_cleanup(result, api, "bank-f010", MARKER)

    assert result.cleaned is False
    assert result.ok is False
    stage = _cleanup_stage(result)
    assert stage.ok is False
    assert any(entry.get("id") == "m2" for entry in stage.evidence["failed"])
    assert "m1" in api.updated


def test_cleanup_leftover_is_not_clean() -> None:
    api = FakeAPI([{"id": "m1", "text": f"{MARKER}-a"}], extra_on_verify=True)
    result = _result()

    _perform_cleanup(result, api, "bank-f010", MARKER)

    assert result.cleaned is False
    assert result.ok is False
    stage = _cleanup_stage(result)
    assert stage.ok is False
    assert any(
        entry.get("id") == "extra-marker" for entry in stage.evidence["leftovers"]
    )


def test_cleanup_retiring_nothing_is_not_clean() -> None:
    api = FakeAPI([{"id": "customer", "text": "customer memory"}])
    result = _result()

    _perform_cleanup(result, api, "bank-f010", MARKER)

    assert result.cleaned is False
    assert result.ok is False
    stage = _cleanup_stage(result)
    assert stage.ok is False
    assert stage.evidence["removed"] == 0
    assert "no probe memory retired" in stage.detail


def test_cleanup_list_failure_is_not_clean() -> None:
    api = FakeAPI([{"id": "m1", "text": f"{MARKER}-a"}], list_error="list down")
    result = _result()

    _perform_cleanup(result, api, "bank-f010", MARKER)

    assert result.cleaned is False
    assert result.ok is False
    stage = _cleanup_stage(result)
    assert stage.ok is False
    assert stage.evidence["failed"]
