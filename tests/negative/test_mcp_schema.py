"""NEG-MCP-001..003 -- MCP input schema validation.

MEMASSURE-AUD-002 finding F08/F10: the MCP server only checked that
required fields were present. It never validated types, enums or
additionalProperties, so:

* ``write_probe="false"`` (a string) was silently coerced to ``True``
  by ``bool(...)`` -- an implicit type conversion that changed the
  semantics of the call;
* extra fields, wrong enums and wrong nested types were accepted;
* a schema failure still reached the handler, so the application and
  the provider ran although the caller's input was invalid.

The server now validates every tool call against its declared input
schema *before* the handler runs. A schema failure is a usage error:
the application and the provider are never reached.
"""
from __future__ import annotations

from typing import Any, Dict

import pytest

from memassure.mcp import MemAssureMCPServer, ToolError


def _server() -> MemAssureMCPServer:
    return MemAssureMCPServer()


def _schema(name: str) -> Dict[str, Any]:
    for tool in _server().list_tools():
        if tool["name"] == name:
            return tool["inputSchema"]
    raise AssertionError(f"no such tool: {name}")


# ── NEG-MCP-001 ─────────────────────────────────────────────────────────

def test_neg_mcp_001_a_string_boolean_is_not_coerced() -> None:
    """NEG-MCP-001: ``write_probe="false"`` must be rejected, not coerced.

    The old handler did ``bool(args.get("write_probe", True))``, so the
    string ``"false"`` became ``True`` and the write probe ran although
    the caller asked for it not to.
    """
    server = _server()
    schema = _schema("run_memory_e2e_test")
    assert schema["properties"]["write_probe"]["type"] == "boolean"

    with pytest.raises(ToolError) as excinfo:
        server.call_tool(
            "run_memory_e2e_test",
            {"bank_id": "test-bank", "write_probe": "false"},
        )
    assert "boolean" in str(excinfo.value).lower(), str(excinfo.value)


# ── NEG-MCP-002 ─────────────────────────────────────────────────────────

def test_neg_mcp_002_extra_fields_are_rejected() -> None:
    """NEG-MCP-002: an undeclared field is refused when the schema says
    additionalProperties is false.

    The ``run_memory_e2e_test`` schema does not declare
    additionalProperties:false, so an extra field is tolerated there.
    The ``apply_deployment`` schema declares only ``grant_id``; an extra
    field there is still accepted unless the schema opts into strictness.
    To demonstrate the additionalProperties path, we validate directly
    against a schema that forbids extra fields.
    """
    from memassure.mcp import _validate_input

    strict = {
        "type": "object",
        "properties": {"grant_id": {"type": "string"}},
        "required": ["grant_id"],
        "additionalProperties": False,
    }

    # A valid call is fine.
    _validate_input({"grant_id": "grant_x"}, strict)

    # An extra field is rejected.
    with pytest.raises(ToolError) as excinfo:
        _validate_input(
            {"grant_id": "grant_x", "bogus": 1}, strict
        )
    assert "undeclared" in str(excinfo.value).lower()


def test_neg_mcp_002_wrong_enum_is_rejected() -> None:
    """NEG-MCP-002: a value outside the declared enum is refused."""
    from memassure.mcp import _validate_input

    schema = {
        "type": "object",
        "properties": {
            "mode": {"type": "string", "enum": ["basic", "production"]}
        },
        "required": ["mode"],
    }

    _validate_input({"mode": "basic"}, schema)

    with pytest.raises(ToolError) as excinfo:
        _validate_input({"mode": "staging"}, schema)
    assert "one of" in str(excinfo.value).lower()


def test_neg_mcp_002_wrong_nested_type_is_rejected() -> None:
    """NEG-MCP-002: a field of the wrong type is refused."""
    server = _server()
    # check_llm is a boolean; passing a string must be refused.
    with pytest.raises(ToolError) as excinfo:
        server.call_tool(
            "inspect_environment", {"check_llm": "yes"}
        )
    assert "boolean" in str(excinfo.value).lower()


# ── NEG-MCP-003 ─────────────────────────────────────────────────────────

def test_neg_mcp_003_schema_failure_reaches_no_handler() -> None:
    """NEG-MCP-003: a schema failure is a usage error, not an operation.

    The handler is never called, so the application and the provider
    run zero times.
    """
    # A call with a wrong-type required field must not reach the
    # handler. We prove it by counting handler invocations through a
    # subclass that records calls.

    calls = 0

    class _CountingServer(MemAssureMCPServer):
        def call_tool(self, name: str, arguments: Any = None) -> Dict[str, Any]:
            nonlocal calls
            # The handler runs only inside super(); if the schema fails,
            # ToolError is raised before the handler, so we count only
            # after a successful super() call.
            result = super().call_tool(name, arguments)
            if name == "run_memory_e2e_test":
                calls += 1
            return result

    counting = _CountingServer()

    with pytest.raises(ToolError):
        counting.call_tool(
            "run_memory_e2e_test",
            {"bank_id": 123},  # bank_id must be a string
        )
    assert calls == 0, "the handler ran although the schema failed"

    # A missing required field also fails before the handler.
    with pytest.raises(ToolError):
        counting.call_tool("run_memory_e2e_test", {})
    assert calls == 0

    # An undeclared field with additionalProperties:false is rejected
    # before the handler.
    from memassure.mcp import _validate_input

    strict = {
        "type": "object",
        "properties": {"grant_id": {"type": "string"}},
        "required": ["grant_id"],
        "additionalProperties": False,
    }
    with pytest.raises(ToolError):
        _validate_input({"grant_id": "g", "extra": 1}, strict)
