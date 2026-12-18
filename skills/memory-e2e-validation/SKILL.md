# Memory E2E Validation

Prove that an agent can write to and read back from memory, using
synthetic data in an isolated target, and clean up afterwards.

## When to use

- Before an acceptance report.
- After changing the provider or the host configuration.

## Preconditions

- A **dedicated test bank** exists. It must be identifiable as a test
  target; a production bank is refused. The identification is a
  declaration, not a name: the provider's manifest must declare
  `isolation.disposable = true` for it, and the bank must exist on the
  server (ADR-032). A bank that is not declared is refused.
- An authorization grant covering `memory.write`, `memory.read` and
  `memory.cleanup`, bound to the operation id of the request.

## Steps

1. Request the authorization, naming the isolated bank. Note **both** the
   `request_id` and the `operation_id`: a grant is bound to the operation
   that requested it (ADR-025), and the run must use that same id.

   ```bash
   memassure auth request \
     --operation-type memory.e2e \
     --target memassure-e2e-test \
     --scope memory.write --scope memory.read --scope memory.cleanup
   ```

2. Have a trusted approver approve it. The approver must be TRUSTED_SESSION
   (interactive TTY with MEMASSURE_HUMAN_PRESENT=interactive-operator-confirmed)
   and use the confirmation from `memassure auth confirm` (not the challenge):
   export the marker, run `auth confirm`, then `auth approve --confirmation <confirmation>`.
   Note the `grant_id`.

3. Run the validation, passing the grant **and** the operation id from step 1:

   ```bash
   memassure agent validate \
     --bank memassure-e2e-test \
     --host hermes \
     --grant <grant_id> \
     --operation-id <operation_id> \
     --output json
   ```

   A grant is single-use: re-running with the same grant is refused by the
   grant guard, which is correct — request a new grant for a new run.

4. Read the result. Each stage has its own check, and the cleanup has
   its own check:

   - A failed cleanup is at least a `WARN`. It is never a clean pass.
   - A skipped write is `NOT_CHECKED`, never `PASS`.
   - A refusal to write to a non-isolated target is a `FAIL`.

## Risks

- **This writes memory.** Only ever point it at a dedicated test bank.
  The tool refuses a production-looking target unless it has a separate
  approval.
- The data is synthetic and carries a unique marker, so cleanup can find
  it. The cleanup outcome is reported as separate evidence.

## Acceptance

- The write, the recall and the cleanup each have their own check.
- The cleanup check is `PASS`.
- The overall result is `PASS`.
