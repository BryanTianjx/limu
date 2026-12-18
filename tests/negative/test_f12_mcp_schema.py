"""F12: the MCP input schema validator must fail closed.

- an unknown schema type must not accept any value (it used to return
  True and pass everything);
- a non-dict tool input must be a ToolError, not an AttributeError;
- nested object properties and array items are validated recursively.
"""

from __future__ import annotations

import pytest

from memassure.mcp import MemAssureMCPServer, ToolError, _validate_input


def test_non_dict_input_is_tool_error() -> None:
    with pytest.raises(ToolError):
        _validate_input(["not", "an", "object"], {"type": "object", "properties": {}})


def test_none_input_is_empty_object() -> None:
    # None means "no arguments"; it must still be accepted as an object.
    _validate_input(None, {"type": "object", "properties": {}})


def test_unknown_schema_type_fails_closed() -> None:
    with pytest.raises(ToolError):
        _validate_input(
            {"x": 1},
            {"type": "object", "properties": {"x": {"type": "bogus"}}},
        )


def test_nested_object_properties_validated() -> None:
    schema = {
        "type": "object",
        "properties": {
            "nested": {
                "type": "object",
                "properties": {"count": {"type": "integer"}},
                "required": ["count"],
            }
        },
    }
    _validate_input({"nested": {"count": 2}}, schema)
    with pytest.raises(ToolError):
        _validate_input({"nested": {"count": "2"}}, schema)
    with pytest.raises(ToolError):
        _validate_input({"nested": {}}, schema)


def test_nested_array_items_validated() -> None:
    schema = {
        "type": "object",
        "properties": {
            "items": {"type": "array", "items": {"type": "integer"}},
        },
    }
    _validate_input({"items": [1, 2]}, schema)
    with pytest.raises(ToolError):
        _validate_input({"items": [1, "x"]}, schema)


def test_call_tool_rejects_non_dict_arguments() -> None:
    server = MemAssureMCPServer(mode="basic")
    with pytest.raises(ToolError):
        server.call_tool("inspect_environment", ["not", "an", "object"])


def test_call_tool_rejects_falsy_non_dict_arguments() -> None:
    # `arguments or {}` used to turn an empty list/tuple/string/0/False
    # into an empty object and bypass the non-dict check (REV-007-F12
    # consistency).
    server = MemAssureMCPServer(mode="basic")
    for arguments in ([], (), "", 0, False):
        with pytest.raises(ToolError):
            server.call_tool("inspect_environment", arguments)
