"""The ``limu-mcp`` process entry point.

The MCP server over stdio speaks JSON-RPC. This module implements the
handshake and the tool methods on top of the transport-agnostic
:class:`~limu.mcp.LIMUMCPServer`, so the tool surface can be
tested without a transport.

The wire protocol is deliberately minimal and versioned:

* ``initialize`` -- returns the protocol version and the server's
  capabilities, including the tool descriptors.
* ``tools/list`` -- the tool descriptors.
* ``tools/call`` -- runs a tool and returns its structured result.

Every response carries the same result shape as the CLI's JSON output,
because they come from the same use cases (NEG-021).
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List, Optional

from . import MCP_CONTRACT_VERSION, LIMUMCPServer, ToolError

#: The MCP protocol version this server implements.
PROTOCOL_VERSION = "2024-11-05"


class StdioServer:
    """A JSON-RPC server over stdio."""

    def __init__(self, server: Optional[LIMUMCPServer] = None) -> None:
        """Create the server.

        Args:
            server: the tool surface. Built by default.
        """
        self.server = server or LIMUMCPServer()

    # ── the JSON-RPC methods ─────────────────────────────────────────────
    def handle(self, request: Any) -> Optional[Dict[str, Any]]:
        """Handle one JSON-RPC request.

        The envelope is validated before any field is read. A value that is
        not an object, or that violates the JSON-RPC 2.0 envelope, yields a
        protocol error instead of an exception that would terminate the
        process (AUD-003-001).

        Returns:
            The response, or ``None`` for a notification.
        """
        if not isinstance(request, dict):
            return _error(
                None,
                -32600,
                "invalid request: JSON-RPC request must be an object",
            )

        request_id = request.get("id")
        is_notification = "id" not in request

        if not is_notification and (
            isinstance(request_id, bool) or not isinstance(request_id, (str, int))
        ):
            return _error(
                None,
                -32600,
                "invalid request: id must be a string or number",
            )

        if request.get("jsonrpc") != "2.0":
            return _error(
                request_id if not is_notification else None,
                -32600,
                'invalid request: jsonrpc must be "2.0"',
            )

        method = request.get("method")
        if not isinstance(method, str) or not method:
            return _error(
                request_id if not is_notification else None,
                -32600,
                "invalid request: method must be a non-empty string",
            )

        if (
            "params" in request
            and request["params"] is not None
            and not isinstance(request["params"], (dict, list))
        ):
            return _error(
                request_id if not is_notification else None,
                -32602,
                "invalid params: params must be an object or an array",
            )

        outcome = self._dispatch(request)
        if is_notification:
            return None
        # Only JSON-RPC error envelopes built by _error() pass through
        # unwrapped; UseCaseResult payloads carry a string "error" field and
        # must be wrapped in the JSON-RPC "result" envelope.
        if (
            isinstance(outcome, dict)
            and outcome.get("jsonrpc") == "2.0"
            and isinstance(outcome.get("error"), dict)
        ):
            return outcome
        return {"jsonrpc": "2.0", "id": request_id, "result": outcome}

    def _dispatch(self, request: Dict[str, Any]) -> Any:
        """Dispatch an already-validated request."""
        method = request["method"]
        request_id = request.get("id")
        result: Dict[str, Any]

        if method == "initialize":
            result = {
                "protocolVersion": PROTOCOL_VERSION,
                "contractVersion": MCP_CONTRACT_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "limu", "version": MCP_CONTRACT_VERSION},
                "tools": self.server.list_tools(),
            }
        elif method == "tools/list":
            result = {"tools": self.server.list_tools()}
        elif method == "tools/call":
            params = request.get("params") or {}
            if not isinstance(params, dict):
                return _error(
                    request_id,
                    -32602,
                    "invalid params: tools/call requires an object",
                )
            name = params.get("name", "")
            arguments = params.get("arguments", {}) or {}
            if not isinstance(arguments, dict):
                return _error(
                    request_id,
                    -32602,
                    "invalid params: tools/call arguments must be an object",
                )
            try:
                raw_result = self.server.call_tool(name, arguments)
            except ToolError as exc:
                # A tool error is a usage error: it is reported as such,
                # not as a failed operation.
                return _error(request_id, -32602, str(exc))
            structured = dict(raw_result)
            text_body = str(
                structured.get("text") or json.dumps(structured, default=str)
            )
            result = {
                **structured,
                "content": [{"type": "text", "text": text_body}],
                "structuredContent": structured,
                "isError": bool(
                    structured.get("refused") or structured.get("status") == "FAILED"
                ),
            }
        elif method in {"notifications/initialized", "initialized"}:
            return None
        elif method == "ping":
            result = {}
        else:
            return _error(request_id, -32601, f"unknown method: {method}")

        return result

    def serve(self, stdin=None, stdout=None) -> None:
        """Serve requests until stdin closes."""
        source = stdin if stdin is not None else sys.stdin
        sink = stdout if stdout is not None else sys.stdout

        for line in source:
            line = line.strip()
            if not line:
                continue
            try:
                request = json.loads(line)
            except json.JSONDecodeError as exc:
                sink.write(
                    json.dumps(_error(None, -32700, f"parse error: {exc}")) + "\n"
                )
                sink.flush()
                continue

            response = self.handle(request)
            if response is not None:
                sink.write(json.dumps(response, default=str) + "\n")
                sink.flush()


def _error(request_id: Any, code: int, message: str) -> Dict[str, Any]:
    """Build a JSON-RPC error response."""
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def build_stdio_server(argv: Optional[List[str]] = None) -> StdioServer:
    """Build the stdio MCP server with optional host/profile identity binding."""
    parser = argparse.ArgumentParser(prog="limu-mcp", add_help=True)
    parser.add_argument(
        "--host",
        default=None,
        help="Verified host identifier (e.g. hermes, codex, cursor).",
    )
    parser.add_argument(
        "--profile",
        default="default",
        help="Verified profile identifier bound to the host process.",
    )
    parser.add_argument(
        "--mode",
        default="basic",
        help="Deployment profile: basic | production.",
    )
    parsed = parser.parse_args(argv)
    if parsed.host is None and parsed.profile == "default" and parsed.mode == "basic":
        return StdioServer()

    from limu.sdk import LIMU

    requested_by = (
        f"agent:{parsed.host}:{parsed.profile}" if parsed.host else "mcp-client"
    )
    client = LIMU(
        mode=parsed.mode,
        requested_by=requested_by,
        authorization_channel="mcp",
        host_id=parsed.host,
        profile_id=parsed.profile,
    )
    return StdioServer(server=LIMUMCPServer(client=client))


def main(argv: Optional[List[str]] = None) -> int:
    """The console-script entry point."""
    build_stdio_server(argv).serve()
    return 0


if __name__ == "__main__":  # pragma: no cover - process entry point
    raise SystemExit(main(sys.argv[1:]))
