"""The LIMU MCP server.

ADR-013: *the MCP server exposes stable use cases as tools.* It is an
**adapter**, not a business kernel. Every tool here is a thin call into
the same application use cases the CLI and the SDK call, through the
same executor, with the same authorization gate and the same evidence
store.

That is what makes NEG-018 and NEG-020 hold:

* an MCP caller that asks for an unauthorized Apply is refused exactly
  as a CLI caller would be;
* no MCP tool shells out to a container command directly, so there is no
  path around the policy layer.

The tool set follows SAD-001 §6.4. The tool names are the ones the PRD
lists, and each tool's input is a small, explicit schema -- there is no
arbitrary-shell or arbitrary-file tool, by design.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from limu.core.application import UseCaseResult
from limu.core.contracts.version import require_contract_compatibility

#: The contract version this distribution was built against (ADR-022).
#:
#: The MCP server is installed next to the SDK and the core, so it is
#: the distribution most likely to be left behind by an upgrade of one
#: of them. The check in :meth:`LIMUMCPServer.__init__` refuses
#: that combination explicitly.
REQUIRED_CORE_CONTRACT_VERSION = "1.0"

#: The contract version of the tool surface.
MCP_CONTRACT_VERSION = "1.0"


class ToolError(Exception):
    """Raised when a tool is called with an invalid input.

    A tool error is a *usage* error, not an operation result: it is
    reported as such so the caller can tell "you called me wrongly" from
    "the thing you asked about is not fine".
    """


# ── JSON Schema input validation ────────────────────────────────────────
# The MCP server validates every tool call against its declared input
# schema *before* the handler runs (MEMASSURE-AUD-002 F04 / AUD-002-008).
# A schema failure is a usage error: the application and the provider are
# never reached, so NEG-MCP-003 holds. The validator covers the subset of
# JSON Schema the tool surface actually uses: type, enum, required,
# additionalProperties, per-property type/enum, and nested object
# properties/array items. An unknown type name fails closed, and a
# non-object tool input is a ToolError (REV-007-F12).


#: JSON Schema types this validator knows. An unknown type name is a
#: schema bug and must fail closed (REV-007-F12), not pass everything.
_KNOWN_TYPES = frozenset(
    {"string", "boolean", "integer", "number", "object", "array", "null"}
)


def _type_matches(value: Any, type_name: str) -> bool:
    """Whether *value* has JSON Schema type *type_name*.

    An unknown type name returns False: a schema type this validator
    does not understand must not silently accept any value.
    """
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "boolean":
        return isinstance(value, bool)
    if type_name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if type_name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if type_name == "object":
        return isinstance(value, dict)
    if type_name == "array":
        return isinstance(value, list)
    if type_name == "null":
        return value is None
    return False


def _validate_value(value: Any, schema: Dict[str, Any], path: str) -> None:
    """Validate *value* against *schema*, recursing into objects/arrays.

    Nested object ``properties``/``required``/``additionalProperties``
    and array ``items`` are enforced, not just the top-level fields
    (REV-007-F12).
    """
    schema_type = schema.get("type")
    if schema_type is not None:
        if schema_type not in _KNOWN_TYPES:
            raise ToolError(f"schema at {path} has unsupported type {schema_type}")
        if not _type_matches(value, schema_type):
            raise ToolError(
                f"{path} must be a {schema_type}, got {type(value).__name__}"
            )

    enum_values = schema.get("enum")
    if enum_values is not None and value not in enum_values:
        raise ToolError(f"{path} must be one of {enum_values}, got {value!r}")

    is_object = schema_type == "object" or (
        schema_type is None
        and (
            "properties" in schema
            or "required" in schema
            or "additionalProperties" in schema
        )
    )
    if is_object and isinstance(value, dict):
        properties = schema.get("properties") or {}
        required = schema.get("required") or []
        for key in required:
            if key not in value:
                raise ToolError(f"missing required field {path}.{key}")
        additional = schema.get("additionalProperties", True)
        for key, sub_value in value.items():
            if key in properties:
                _validate_value(sub_value, properties[key] or {}, f"{path}.{key}")
            elif additional is False:
                raise ToolError(
                    f"undeclared field {path}.{key}; "
                    "additional properties are not allowed"
                )
    elif (
        schema_type == "array" or (schema_type is None and "items" in schema)
    ) and isinstance(value, list):
        items = schema.get("items")
        if isinstance(items, dict):
            for index, item in enumerate(value):
                _validate_value(item, items, f"{path}[{index}]")


def _validate_input(
    arguments: Any, schema: Dict[str, Any], path: str = "input"
) -> None:
    """Validate *arguments* against *schema*, raising ToolError on failure.

    Tool input is always an object; a non-dict value (including a list)
    is a usage error, not an AttributeError. Nested object/array
    schemas are validated recursively (REV-007-F12).
    """
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ToolError(f"tool input must be an object, got {type(arguments).__name__}")
    _validate_value(arguments, schema, path)


class ToolDefinition:
    """The description of one MCP tool.

    The description is what an agent reads to decide whether to call the
    tool, so it states the side-effect class explicitly. A tool that can
    change something says so.
    """

    def __init__(
        self,
        name: str,
        description: str,
        input_schema: Dict[str, Any],
        handler: Callable[[Dict[str, Any]], UseCaseResult],
        *,
        side_effecting: bool = False,
        requires_grant: bool = False,
    ) -> None:
        """Define a tool.

        Args:
            name: the tool name.
            description: what the tool does and what it returns.
            input_schema: the JSON Schema of the input.
            handler: the callable that runs the use case.
            side_effecting: whether the tool can change the target.
            requires_grant: whether the tool requires an authorization
                grant.
        """
        self.name = name
        self.description = description
        self.input_schema = input_schema
        self.handler = handler
        self.side_effecting = side_effecting
        self.requires_grant = requires_grant

    def to_dict(self) -> Dict[str, Any]:
        """The tool descriptor, as an MCP client sees it."""
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
            "annotations": {
                "sideEffecting": self.side_effecting,
                "requiresGrant": self.requires_grant,
            },
        }


class LIMUMCPServer:
    """The MCP tool surface.

    The server is transport-agnostic on purpose: the tool definitions
    and the dispatch logic are what matter, and they are testable
    without a running MCP transport.
    """

    def __init__(
        self,
        *,
        mode: str = "basic",
        requested_by: str = "mcp-client",
        client: Optional[Any] = None,
    ):
        """Create the server.

        Args:
            mode: the deployment profile.
            requested_by: the principal recorded on the operations this
                server runs.
            client: the SDK client to use. It is a composition seam: the
                default is the SDK's own client, and a caller may
                supply one whose provider is already built. The MCP
                server itself stays an adapter either way -- it calls
                the same use cases through the same executor.
        """
        from limu.sdk import LIMU

        # ADR-022: the MCP server must not be loaded against a
        # contract it was not built for.
        require_contract_compatibility(REQUIRED_CORE_CONTRACT_VERSION)

        self.mode = mode
        self.requested_by = requested_by
        # The MCP channel is its own identity: an MCP client is the agent
        # side, identified but never trusted to approve
        # (MEMASSURE-AUD-002 F01).
        self.client = client or LIMU(
            mode=mode,
            requested_by=requested_by,
            authorization_channel="mcp",
        )
        self._tools: Dict[str, ToolDefinition] = {}
        self._register_tools()

    # ── tool registration ────────────────────────────────────────────────
    def _register_tools(self) -> None:
        """Register the tool surface."""
        string = {"type": "string"}
        boolean = {"type": "boolean"}

        self._add(
            ToolDefinition(
                "inspect_environment",
                "Inspect the memory provider deployment's environment. "
                "Read-only. Returns the check results and the evidence ids.",
                {
                    "type": "object",
                    "properties": {"check_llm": boolean},
                },
                lambda args: self.client.inspect_environment(
                    check_llm=bool(args.get("check_llm", False))
                ),
            )
        )
        self._add(
            ToolDefinition(
                "inspect_provider",
                "Inspect the provider's identity, health and configuration. Read-only.",
                {
                    "type": "object",
                    "properties": {"check_llm": boolean},
                },
                lambda args: self.client.inspect_provider(
                    check_llm=bool(args.get("check_llm", False))
                ),
            )
        )
        self._add(
            ToolDefinition(
                "diagnose_provider",
                "Explain why the provider is unhealthy. Read-only. "
                "Supplying status_code classifies the observed failure.",
                {
                    "type": "object",
                    "properties": {"status_code": {"type": "integer"}},
                },
                lambda args: self.client.diagnose_provider(
                    status_code=args.get("status_code")
                ),
            )
        )
        self._add(
            ToolDefinition(
                "inspect_memory_banks",
                "List the provider's memory banks. Read-only.",
                {"type": "object", "properties": {}},
                lambda args: self.client.inspect_memory_banks(),
            )
        )
        self._add(
            ToolDefinition(
                "validate_agent_connection",
                "Check how an agent host is wired to the provider. Read-only.",
                {
                    "type": "object",
                    "properties": {"host": string},
                    "required": ["host"],
                },
                lambda args: self.client.validate_agent_connection(host=args["host"]),
            )
        )
        self._add(
            ToolDefinition(
                "run_memory_e2e_test",
                "Run an isolated end-to-end memory write/read/cleanup cycle. "
                "SIDE-EFFECTING: it writes to an isolated test bank. "
                "Requires an authorization grant and an isolated target.",
                {
                    "type": "object",
                    "properties": {
                        "bank_id": string,
                        "host": string,
                        "write_probe": boolean,
                        "cleanup": boolean,
                        "grant_id": string,
                        # A grant is bound to the operation that requested
                        # it (ADR-025), so the caller must be able to pass
                        # that operation id -- without it the grant can
                        # never be claimed.
                        "operation_id": string,
                    },
                    # R1-02 / F02 vs NEG-018 adjudication: ``grant_id`` and
                    # ``operation_id`` stay optional in the JSON Schema here
                    # so an unauthorized MCP call without a grant reaches
                    # the shared Executor authorization gate (never the
                    # provider) and returns the same refusal contract
                    # (refused=True, exit_code=3) as CLI and SDK (NEG-018,
                    # NEG-021).
                    "required": ["bank_id"],
                },
                lambda args: self.client.run_memory_e2e_test(
                    bank_id=args["bank_id"],
                    host=args.get("host", "hermes"),
                    write_probe=bool(args.get("write_probe", True)),
                    cleanup=bool(args.get("cleanup", True)),
                    grant_id=args.get("grant_id"),
                    operation_id=args.get("operation_id"),
                ),
                side_effecting=True,
                requires_grant=True,
            )
        )
        self._add(
            ToolDefinition(
                "plan_deployment",
                "Compute a deployment plan. Read-only: nothing is changed.",
                {
                    "type": "object",
                    "properties": {"mode": string},
                },
                lambda args: self.client.plan_deployment(plan_only=True),
            )
        )
        self._add(
            ToolDefinition(
                "apply_deployment",
                "Execute an approved deployment plan. SIDE-EFFECTING: it "
                "starts the Compose project. Requires an authorization grant "
                "whose plan digest matches the plan.",
                {
                    "type": "object",
                    "properties": {"grant_id": string, "operation_id": string},
                    "required": ["grant_id"],
                },
                lambda args: self.client.plan_deployment(
                    plan_only=False,
                    grant_id=args["grant_id"],
                    operation_id=args.get("operation_id"),
                ),
                side_effecting=True,
                requires_grant=True,
            )
        )
        self._add(
            ToolDefinition(
                "create_backup",
                "Create a backup of the deployment. SIDE-EFFECTING: it "
                "writes a backup artifact. Requires an authorization grant.",
                {
                    "type": "object",
                    "properties": {
                        "label": string,
                        "grant_id": string,
                        "operation_id": string,
                    },
                    "required": ["grant_id"],
                },
                lambda args: self.client.create_backup(
                    label=args.get("label"),
                    grant_id=args["grant_id"],
                    operation_id=args.get("operation_id"),
                ),
                side_effecting=True,
                requires_grant=True,
            )
        )
        self._add(
            ToolDefinition(
                "verify_restore",
                "Prove a backup can be restored, in an isolated target. "
                "SIDE-EFFECTING: it restores into a disposable container. "
                "Requires an authorization grant.",
                {
                    "type": "object",
                    "properties": {
                        "target": string,
                        "grant_id": string,
                        "operation_id": string,
                    },
                    "required": ["target", "grant_id"],
                },
                lambda args: self.client.test_restore(
                    target=args["target"],
                    grant_id=args["grant_id"],
                    operation_id=args.get("operation_id"),
                ),
                side_effecting=True,
                requires_grant=True,
            )
        )
        self._add(
            ToolDefinition(
                "memory_recall",
                "Recall memories from an authorized logical namespace "
                "(personal:<slug>, project:<id>, agent:<host>:<profile>). "
                "Read-only. Caller identity is bound by the server process.",
                {
                    "type": "object",
                    "properties": {
                        "namespace": string,
                        "query": string,
                        "budget": {"type": "string", "enum": ["low", "mid", "high"]},
                    },
                    "required": ["namespace", "query"],
                    "additionalProperties": False,
                },
                lambda args: self.client.recall_memory(
                    namespace=args["namespace"],
                    query=args["query"],
                    budget=args.get("budget", "mid"),
                ),
            )
        )
        self._add(
            ToolDefinition(
                "memory_retain",
                "Store a memory item in an authorized logical namespace. "
                "SIDE-EFFECTING: writes to the namespace's backing bank. "
                "Requires namespace write policy and an authorization grant.",
                {
                    "type": "object",
                    "properties": {
                        "namespace": string,
                        "content": string,
                        "context": string,
                        "tags": {"type": "array", "items": string},
                        "async": boolean,
                        "grant_id": string,
                        "operation_id": string,
                    },
                    "required": ["namespace", "content"],
                    "additionalProperties": False,
                },
                lambda args: self.client.retain_memory(
                    namespace=args["namespace"],
                    content=args["content"],
                    context=args.get("context", "general"),
                    tags=args.get("tags"),
                    async_write=bool(args.get("async", False)),
                    grant_id=args.get("grant_id"),
                    operation_id=args.get("operation_id"),
                ),
                side_effecting=True,
                requires_grant=True,
            )
        )
        self._add(
            ToolDefinition(
                "memory_update",
                "Update or invalidate an existing memory unit in an authorized "
                "logical namespace. SIDE-EFFECTING: modifies stored memory. "
                "Requires namespace write policy and an authorization grant.",
                {
                    "type": "object",
                    "properties": {
                        "namespace": string,
                        "memory_id": string,
                        "state": {"type": "string", "enum": ["active", "invalidated"]},
                        "content": string,
                        "payload": {"type": "object"},
                        "grant_id": string,
                        "operation_id": string,
                    },
                    "required": ["namespace", "memory_id"],
                    "additionalProperties": False,
                },
                lambda args: self.client.update_memory(
                    namespace=args["namespace"],
                    memory_id=args["memory_id"],
                    payload=args.get("payload"),
                    state=args.get("state"),
                    content=args.get("content"),
                    grant_id=args.get("grant_id"),
                    operation_id=args.get("operation_id"),
                ),
                side_effecting=True,
                requires_grant=True,
            )
        )
        self._add(
            ToolDefinition(
                "generate_audit_report",
                "Generate a report from the evidence that already exists. "
                "Read-only: it never runs a check of its own.",
                {
                    "type": "object",
                    "properties": {"operation_id": string},
                },
                lambda args: self.client.generate_report(
                    operation_id=args.get("operation_id")
                ),
            )
        )

    def _add(self, definition: ToolDefinition) -> None:
        """Register one tool."""
        self._tools[definition.name] = definition

    # ── the MCP surface ──────────────────────────────────────────────────
    def list_tools(self) -> List[Dict[str, Any]]:
        """The tool descriptors."""
        return [tool.to_dict() for tool in self._tools.values()]

    def call_tool(self, name: str, arguments: Any = None) -> Dict[str, Any]:
        """Call a tool.

        Args:
            name: the tool name.
            arguments: the tool arguments.

        Returns:
            The structured result.

        Raises:
            ToolError: for an unknown tool or invalid arguments.
        """
        tool = self._tools.get(name)
        if tool is None:
            raise ToolError(
                f"unknown tool {name!r}; available: " + ", ".join(sorted(self._tools))
            )

        args = {} if arguments is None else arguments
        # Validate against the declared input schema *before* the handler
        # runs. A schema failure is a usage error: the application and the
        # provider are never reached (NEG-MCP-003).
        _validate_input(args, tool.input_schema)

        missing = [
            key for key in tool.input_schema.get("required", []) if key not in args
        ]
        if missing:
            raise ToolError(
                f"tool {name!r} is missing required argument(s): " + ", ".join(missing)
            )

        try:
            result = tool.handler(args)
        except ImportError as exc:
            # A missing dependency at the boundary is a *usage*
            # error, not a failed operation: the caller is told what
            # is missing, and the traceback stays inside the process.
            # The message is the one the SDK curated -- it names the
            # distribution to install and carries no provider payload.
            raise ToolError(f"the tool could not run: {exc}") from None
        return _result_to_payload(result)

    def capabilities(self) -> Dict[str, Any]:
        """The server's capability advertisement."""
        return {
            "contract_version": MCP_CONTRACT_VERSION,
            "server": "limu",
            "tools": sorted(self._tools),
            "side_effecting_tools": sorted(
                name for name, tool in self._tools.items() if tool.side_effecting
            ),
        }


def _redacted(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Redact a payload at the MCP boundary.

    The MCP server is an entry point that leaves the process, so it
    shares the one redaction boundary with the CLI and the SDK
    (MEMASSURE-AUD-002 F04: "CLI, SDK, MCP, logs, evidence and reports
    share the same redaction boundary").

    Strict is the default. There is no configuration that lowers it
    below the credential protection, which is unconditional.
    """
    from limu.core.evidence.redaction import (
        RedactionLevel,
        redact_mapping,
    )

    return redact_mapping(payload, level=RedactionLevel.STRICT)


def _result_to_payload(result: UseCaseResult) -> Dict[str, Any]:
    """Convert a use-case result into the tool's structured output."""
    payload = result.to_dict()
    payload["text"] = _render_text(result)
    return _redacted(payload)


def _render_text(result: UseCaseResult) -> str:
    """A short human-readable summary of the result."""
    lines = [
        f"operation {result.operation_id} ({result.operation_type}): {result.status}"
    ]
    for item in result.checks:
        lines.append(
            f"  {item.get('result', '')} {item.get('name', '')}: "
            f"{item.get('detail', '')}"
        )
    if result.error:
        lines.append(f"  error: {result.error}")
    return "\n".join(lines)


__all__ = [
    "LIMUMCPServer",
    "ToolDefinition",
    "ToolError",
    "MCP_CONTRACT_VERSION",
]
