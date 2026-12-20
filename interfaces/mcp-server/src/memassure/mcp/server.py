"""The ``memassure-mcp`` process entry point.

The MCP server over stdio speaks JSON-RPC. This module implements the
handshake and the tool methods on top of the transport-agnostic
:class:`~memassure.mcp.MemAssureMCPServer`, so the tool surface can be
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

import json
import sys
from typing import Any, Dict, List, Optional

from . import MCP_CONTRACT_VERSION, MemAssureMCPServer, ToolError

#: The MCP protocol version this server implements.
PROTOCOL_VERSION = "2024-11-05"


class StdioServer:
    """A JSON-RPC server over stdio."""

    def __init__(self, server: Optional[MemAssureMCPServer] = None) -> None:
        """Create the server.

        Args:
            server: the tool surface. Built by default.
        """
        self.server = server or MemAssureMCPServer()

    # ── the JSON-RPC methods ─────────────────────────────────────────────
    def handle(self, request: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Handle one JSON-RPC request.

        Returns:
            The response, or ``None`` for a notification.
        """
        method = request.get("method", "")
        request_id = request.get("id")

        if method == "initialize":
            result = {
                "protocolVersion": PROTOCOL_VERSION,
                "contractVersion": MCP_CONTRACT_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "memassure", "version": MCP_CONTRACT_VERSION},
                "tools": self.server.list_tools(),
            }
        elif method == "tools/list":
            result = {"tools": self.server.list_tools()}
        elif method == "tools/call":
            params = request.get("params", {}) or {}
            name = params.get("name", "")
            arguments = params.get("arguments", {}) or {}
            try:
                result = self.server.call_tool(name, arguments)
            except ToolError as exc:
                # A tool error is a usage error: it is reported as such,
                # not as a failed operation.
                return _error(request_id, -32602, str(exc))
        elif method in {"notifications/initialized", "initialized"}:
            return None
        elif method == "ping":
            result = {}
        else:
            return _error(request_id, -32601, f"unknown method: {method}")

        return {"jsonrpc": "2.0", "id": request_id, "result": result}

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


def main(argv: Optional[List[str]] = None) -> int:
    """The console-script entry point."""
    StdioServer().serve()
    return 0


if __name__ == "__main__":  # pragma: no cover - process entry point
    raise SystemExit(main(sys.argv[1:]))
