# Memory Environment Audit

Audit the memory provider deployment and report whether it is fit for use.

## When to use

- The operator asks "is the memory backend healthy?"
- Before an acceptance or delivery report.
- After a deployment or an upgrade.

## Preconditions

- The MemAssure CLI is installed (`memassure --help`).
- The deployment's `.env` is present if an LLM inference probe is wanted.

## Steps

1. Run the environment audit, read-only:

   ```bash
   memassure env audit --output json
   ```

   Add `--check-llm` to also run a real inference probe. The container
   healthcheck does not exercise inference, so a stack can report healthy
   while every retain call fails.

2. Read the result. Each check is `PASS`, `WARN`, `FAIL` or `NOT_CHECKED`.

   - `NOT_CHECKED` means the check did not run. It is **not** a pass.
   - The exit code is 0 (all pass), 1 (a failure), 2 (a warning or an
     unchecked item) or 3 (refused).

3. If a check failed, run the diagnosis:

   ```bash
   memassure provider diagnose --output json
   ```

   Supply `--status-code` when the HTTP status was observed, so the
   failure is classified rather than merely reported.

## Risks

- The audit is read-only. It never writes to the deployment and never
  writes to a memory bank.
- `--check-llm` sends one inference request to the configured provider.
  It does not send any customer data.

## Acceptance

- Every service is reported individually.
- The four states are distinguishable.
- The exit code matches the reported state.
