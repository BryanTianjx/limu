"""NEG-MCP-101..108 -- JSON-RPC envelope validation (AUD-003-001).

The stdio handler used to read ``request.get("method")`` immediately. A
syntactically valid JSON value that is not an object (an array, a string,
a number, ``null``) or a request with a bad envelope then raised an
uncaught exception and terminated the server process.

These tests feed the raw stdio stream and assert that every malformed
envelope becomes a JSON-RPC error while the server keeps serving.
"""

from __future__ import annotations

import io
import json

from limu.mcp.server import StdioServer


def _serve(requests: list[dict]) -> list[dict]:
    """Run requests through the stdio loop and parse the responses."""
    stdin = io.StringIO("".join(json.dumps(r) + "\n" for r in requests))
    stdout = io.StringIO()
    StdioServer().serve(stdin=stdin, stdout=stdout)
    return [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]


def _codes(responses: list[dict]) -> list[int]:
    return [r["error"]["code"] for r in responses if "error" in r]


# ── NEG-MCP-101: a non-object top-level value is an invalid request ────


def test_array_is_invalid_request_and_server_survives() -> None:
    responses = _serve(
        [
            [1, 2, 3],
            {"jsonrpc": "2.0", "id": "ok", "method": "ping"},
        ]
    )
    assert len(responses) == 2
    assert responses[0]["error"]["code"] == -32600
    assert responses[0]["id"] is None
    # The server did not terminate: the next request is answered.
    assert responses[1]["result"] == {}


def test_scalar_and_null_are_invalid_requests() -> None:
    responses = _serve(
        [
            "just a string",
            42,
            None,
            True,
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        ]
    )
    assert _codes(responses[:4]) == [-32600, -32600, -32600, -32600]
    assert responses[4]["result"] == {}


# ── NEG-MCP-102: envelope fields are type-checked ───────────────────────


def test_bad_jsonrpc_version_is_invalid_request() -> None:
    responses = _serve(
        [
            {"jsonrpc": "1.0", "id": 1, "method": "ping"},
            {"id": 2, "method": "ping"},
            {"jsonrpc": 2.0, "id": 3, "method": "ping"},
        ]
    )
    assert _codes(responses) == [-32600, -32600, -32600]


def test_bad_method_is_invalid_request() -> None:
    responses = _serve(
        [
            {"jsonrpc": "2.0", "id": 1, "method": 5},
            {"jsonrpc": "2.0", "id": 2, "method": ""},
            {"jsonrpc": "2.0", "id": 3},
        ]
    )
    assert _codes(responses) == [-32600, -32600, -32600]


def test_bad_id_is_invalid_request() -> None:
    responses = _serve(
        [
            {"jsonrpc": "2.0", "id": True, "method": "ping"},
            {"jsonrpc": "2.0", "id": {}, "method": "ping"},
            {"jsonrpc": "2.0", "id": [], "method": "ping"},
            {"jsonrpc": "2.0", "id": None, "method": "ping"},
        ]
    )
    # bool, object, array and null are all invalid ids per JSON-RPC 2.0.
    assert _codes(responses) == [-32600, -32600, -32600, -32600]


# ── NEG-MCP-103: invalid params shapes are rejected, not crashed on ─────


def test_bad_params_shape_is_invalid_params() -> None:
    responses = _serve(
        [
            {"jsonrpc": "2.0", "id": 1, "method": "ping", "params": "x"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping", "params": 5},
            {"jsonrpc": "2.0", "id": 3, "method": "ping", "params": True},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": []},
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "ping", "arguments": [1, 2]},
            },
        ]
    )
    assert _codes(responses) == [-32602, -32602, -32602, -32602, -32602]


# ── NEG-MCP-104: notifications produce no response ──────────────────────


def test_notification_produces_no_response() -> None:
    responses = _serve(
        [
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "method": "ping"},
        ]
    )
    assert responses == []


# ── NEG-MCP-105: valid traffic is unaffected ────────────────────────────


def test_valid_requests_still_work() -> None:
    responses = _serve(
        [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "no/such/method"},
        ]
    )
    assert "result" in responses[0]
    assert "result" in responses[1]
    assert responses[2]["error"]["code"] == -32601
