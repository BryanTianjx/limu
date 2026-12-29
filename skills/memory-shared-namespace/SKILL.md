# Memory Shared Namespace

Manage three-tier logical namespaces (`personal:*`, `project:*`, `agent:*`)
and perform governed shared-memory reads and writes through LIMU.

## When to use

- Before connecting Hermes, Codex, or Cursor to a shared project bank.
- When granting or revoking an agent profile's read or write access.
- When verifying controlled `memory.recall`, `memory.retain`, or `memory.update` flows.

## Preconditions

- `hindsight-app` is running and reachable.
- Agent hosts invoke `limu-mcp --host <host> --profile <profile>` rather than connecting directly to upstream `/mcp/`.

## Steps

1. Inspect or grant namespace policy on the server side:

   ```bash
   limu namespace list --output json
   limu namespace grant project:<project_id> --principal agent:hermes:<profile> --access read --access write --output json
   ```

2. Verify host MCP gateway wiring (`config.yaml`, `config.toml`, `mcp.json`):

   ```bash
   limu agent check --host hermes --output json
   ```

3. For read-only recall:

   ```bash
   limu memory recall --namespace project:<project_id> --query "<topic>" --output json
   ```

4. For side-effecting retain or update, obtain an operator-approved grant
   (`limu auth request` -> `limu auth confirm` -> `limu auth approve`) and
   execute with `--grant-id` and `--operation-id`, or submit via `limu-mcp`.

5. To revoke write access immediately while retaining auditability:

   ```bash
   limu namespace revoke project:<project_id> --principal agent:<host>:<profile> --access write --output json
   ```

## Risks

- `project:*` namespaces fail closed until explicitly granted.
- `synthetic:*` namespaces are reserved for `limu agent validate` (`memory.e2e`) and are refused for business memory operations.
- Client-supplied `agent_id` or raw bank IDs are rejected or ignored in favor of server-bound identities.

## Acceptance

- Unauthorized reads/writes and revoked writes exit with `3` (`refused: true`) without touching Hindsight.
- Audit events (`events/operations.jsonl`) and evidence records match every allowed and refused operation.
