# Memory Provider Diagnostics

Explain *why* the memory provider is not working, and what kind of
failure it is.

## When to use

- The environment audit reported a failure.
- The operator sees an error from the provider and needs its category.

## Preconditions

- A reachable deployment, or the HTTP status of the observed failure.

## Steps

1. Classify the failure. When the HTTP status is known, pass it so the
   failure is classified rather than merely described:

   ```bash
   memassure provider diagnose --status-code 401 --output json
   ```

   Without a status, the diagnosis reports the deployment boundary and
   the error taxonomy.

2. Read the category. The categories are:

   `AUTHENTICATION`, `DNS`, `CONNECTION`, `TLS`, `TIMEOUT`,
   `RATE_LIMIT`, `MODEL_NOT_FOUND`, `API_INCOMPATIBLE`,
   `UPSTREAM_ERROR`, `UNKNOWN`.

   Each carries a remediation hint and a retryability flag.

3. Apply the remediation the report gives. Retry only when the report
   says the category is retryable.

## Risks

- Read-only. A diagnosis changes nothing.
- The report is redacted; a key that appears in an error message is
  removed before the report is written.

## Acceptance

- The failure has a category, not just a message.
- The remediation is stated.
- No credential appears in the output.
