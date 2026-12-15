# Memory Agent Integration

Verify that an agent host (Hermes, Cursor, Codex) is correctly wired to
the memory provider.

## When to use

- After configuring a host's MCP client.
- Before an acceptance report.
- When the agent reports that it cannot reach memory.

## Preconditions

- The provider deployment is running.

## Steps

1. Check the wiring:

   ```bash
   memassure agent check --host hermes --output json
   ```

2. Read the result. A host that is not installed reports `NOT_CHECKED`,
   not `PASS`. An unchecked host is an unknown host, not a healthy one.

3. If the host is misconfigured, compare it against the provider's own
   endpoint. The check reports the provider's URL and the host's
   configuration path.

## Risks

- Read-only. The check inspects configuration; it does not modify it.
- It does not read or print any real memory content.

## Acceptance

- The host was discovered, or is explicitly reported as unknown.
- The provider is reachable.
- Any misconfiguration is named.
