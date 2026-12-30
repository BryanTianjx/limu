"""M1-03 & M1-05: Core composition factory & OperationRegistry single source of truth."""

from __future__ import annotations

import ast
from pathlib import Path

from limu.apps.cli.composition import build_context as cli_build_context
from limu.core.application.implementations import application_implementations
from limu.core.composition import build_core_context
from limu.core.contracts.mode_contract import SideEffect
from limu.core.contracts.operation_types import KNOWN_OPERATION_TYPES
from limu.core.execution.operations import (
    DEFAULT_IMPLEMENTATION_IDS,
    DEFAULT_PURE_OPERATIONS,
    DEFAULT_READ_ONLY_OPERATIONS,
    default_operation_registry,
)
from limu.sdk import LIMU


def test_m1_03_core_composition_has_no_provider_or_entry_imports() -> None:
    path = (
        Path(__file__).resolve().parents[2]
        / "core"
        / "src"
        / "limu"
        / "core"
        / "composition.py"
    )
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    forbidden = ("limu.providers", "limu.apps", "limu.sdk", "limu.mcp")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(forbidden), alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith(forbidden), node.module


def test_m1_03_cli_sdk_and_core_factory_share_guards_and_deployment_mode(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    cli_ctx = cli_build_context(mode="basic")
    sdk_client = LIMU(mode="basic")
    core_ctx = build_core_context(
        provider_factory=lambda: object(),
        operations_factory=lambda: object(),
    )

    assert list(cli_ctx.executor.guards._order) == list(
        sdk_client.executor.guards._order
    )
    assert list(core_ctx.executor.guards._order) == list(
        sdk_client.executor.guards._order
    )
    assert cli_ctx.executor._deployment_mode is sdk_client.executor._deployment_mode
    assert core_ctx.executor._deployment_mode is sdk_client.executor._deployment_mode


def test_m1_05_operation_registry_completeness_and_single_source_of_truth() -> None:
    registry = default_operation_registry()
    handlers = application_implementations()

    # Pure and read-only sets must be disjoint.
    assert not (DEFAULT_READ_ONLY_OPERATIONS & DEFAULT_PURE_OPERATIONS)

    # Every known operation has an implementation ID and trusted handler, and
    # registry helper methods strictly agree with side_effect().
    for op in KNOWN_OPERATION_TYPES:
        impl_id = registry.implementation_id(op)
        assert impl_id == DEFAULT_IMPLEMENTATION_IDS[op]
        assert impl_id in handlers, f"missing handler for {impl_id!r}"

        expected = (
            SideEffect.PURE
            if op in DEFAULT_PURE_OPERATIONS
            else SideEffect.READ
            if op in DEFAULT_READ_ONLY_OPERATIONS
            else SideEffect.WRITE
        )
        assert registry.side_effect(op) is expected
        assert registry.is_pure(op) is (expected is SideEffect.PURE)
        assert registry.is_read_only(op) is (expected is SideEffect.READ)
        assert registry.spec(op).side_effect is expected

    # Undeclared operations fail closed as WRITE.
    assert registry.side_effect("unregistered.op") is SideEffect.WRITE
    assert registry.is_read_only("unregistered.op") is False
    assert registry.is_pure("unregistered.op") is False
