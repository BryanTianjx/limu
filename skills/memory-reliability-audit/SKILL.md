# Memory Reliability Audit

Assess whether the memory deployment is reliable enough to be delivered,
and state plainly what was not checked.

## When to use

- As part of an acceptance report.
- Before promising an SLA or a recovery objective.

## Preconditions

- The deployment is running.
- A backup exists.

## Steps

1. Run the reliability workflow:

   ```bash
   memassure workflow reliability --output json
   ```

2. Generate the report from the evidence that already exists:

   ```bash
   memassure report generate --output json
   ```

   The report never runs a check of its own. It reads the evidence the
   previous operations wrote. This is why the report is reproducible.

3. Read the residual risks. The report lists every `NOT_CHECKED` item
   and every component that is not backed by a test record. An
   unverified component is reported as `not_checked`, never as `pass`.

4. If the report is needed as a file:

   ```bash
   memassure report generate --out ./report
   ```

   This writes `report.json` and `report.md`.

## Risks

- Read-only. The workflow only inspects.
- The report is redacted before it is written.

## Acceptance

- The report distinguishes `PASS`, `WARN`, `FAIL` and `NOT_CHECKED`.
- The residual risks are listed.
- The version fingerprint records what was actually tested.
