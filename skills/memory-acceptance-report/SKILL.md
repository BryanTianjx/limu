# Memory Acceptance Report

Produce the delivery artefact: a report that states what was tested, on
which versions, with what residual risks.

## When to use

- At the end of an implementation engagement.
- When the customer asks for evidence.

## Preconditions

- The audit and the reliability workflows have been run, so that
  evidence exists.

## Steps

1. Run the audit:

   ```bash
   memassure workflow audit --output json
   ```

2. Run the reliability workflow.

3. Generate the report:

   ```bash
   memassure report generate --out ./acceptance
   ```

   The report contains:

   - the overall result,
   - every check with its result and its evidence id,
   - the version fingerprint (CLI, contract, provider adapter, provider
     server, host, OS, Docker, topology, test time),
   - the compatibility matrix, which distinguishes `declared`,
     `tested`, `unsupported` and `not_checked`,
   - the residual risks and every unchecked item.

4. Check the residual risks before delivering. An unverified component
   must be stated as unverified.

## Risks

- Read-only.
- Strict redaction is on. Keys, tokens and passwords never reach the
  report, at any redaction level.

## Acceptance

- `acceptance/report.json` and `acceptance/report.md` exist.
- The report separates what passed from what was not checked.
- The version fingerprint is present, and unknown fields say
  `NOT_CHECKED` rather than carrying a guess.
