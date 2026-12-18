# Memory Deployment

Plan a deployment, obtain an explicit authorization, then apply the
approved plan.

## When to use

- A new deployment is needed.
- An existing deployment moves to another profile.

## Preconditions

- Docker Engine and Compose V2 are available.
- The deployment's `.env` exists and holds a real provider key.
- An operator is present to approve the plan.

## Steps

1. Compute the plan. This changes nothing:

   ```bash
   memassure provider deploy --plan --output json
   ```

   Read `summary.plan_digest` from the result. It identifies the exact
   plan.

2. Request the authorization. The plan digest must be the one from step 1:

   ```bash
   memassure auth request \
     --operation-type provider.deploy \
     --target basic \
     --scope deployment.apply \
     --output json
   ```

   Note the `request_id`.

3. Have a **trusted approver** approve it. An agent may not approve its
   own request. The approver must be a ``TRUSTED_SESSION`` principal
   (interactive TTY with
   ``MEMASSURE_HUMAN_PRESENT=interactive-operator-confirmed``) and must
   use the confirmation produced by ``auth confirm`` (not the challenge):

   ```bash
   export MEMASSURE_HUMAN_PRESENT=interactive-operator-confirmed
   memassure auth confirm --request-id <request_id>
   memassure auth approve --request-id <request_id> --confirmation <confirmation>
   ```

   Note the `grant_id`.

4. Apply the approved plan:

   ```bash
   memassure provider deploy --apply --grant <grant_id> --output json
   ```

   If the plan changed between steps 1 and 4, the grant no longer
   matches and the apply is refused. That is the intended behaviour.

## Risks

- `--apply` starts the Compose project. It is never applied implicitly:
  one of `--plan` or `--apply` must be given.
- A grant is single-use by default and expires.

## Acceptance

- The plan was computed and shown before anything changed.
- The approval came from a trusted principal.
- The apply succeeded with exit code 0.
