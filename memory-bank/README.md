# Memory Bank Manifest and Lifecycle

The memory-bank directory is the desired-state source for project Memory Banks. Each child directory contains one manifest.json and an optional seed file. The manifest.schema.json file defines schema version 1.0 and is validated before any server mutation.

## Commands

The provisioning toolkit is maintained in the private deployment
repository and is **not** part of this product repository. This directory
only holds the desired-state manifests and seed templates.

Validate every manifest against the schema (run in the private deploy
environment, which provides `jsonschema`):

```bash
python - <<'PY'
import json, jsonschema
from pathlib import Path

schema = json.loads(Path("memory-bank/manifest.schema.json").read_text())
for path in Path("memory-bank").rglob("manifest.json"):
    jsonschema.validate(json.loads(path.read_text()), schema)
print("manifests ok")
PY
```

Provisioning, drift reports, seed-status polling and reports are run by
the private toolkit against a deployed Hindsight API; their commands are
documented there, not in this repository.

Use --state-file to select a durable state file. Back it up with the deployment configuration. Do not delete it between runs.

## Idempotency and failure safety

- Seed revisions are keyed by SHA-256 of normalized seed content, scoped by Bank ID.
- The submitting state is persisted before the retain request. If the request outcome is ambiguous, the revision becomes unknown and is not automatically retried.
- Accepted asynchronous operations are recorded as submitted. seed-status polls operation IDs; only terminal successful operations are marked completed.
- A completed revision is skipped on subsequent runs. A changed seed content hash is a new revision.
- State is local to the provisioner host. Use one designated controller if multiple hosts can provision the same Bank; distributed locking is not implemented in this version.

## Drift boundaries

The current REST adapter can create a Bank and reconcile its mission. Ownership, tags, scope, exclusions and recording policy are manifest metadata, not fields this adapter claims to persist on the server. These fields are listed as unmanaged in drift and report output. Tags are passed to retain when submitting seed content.

Hindsight 1.3.0's REST bank object carries no `purpose` and no `tags`: `CreateBankRequest` and `BankListItem` have neither, and `PATCH /banks/{bank_id}/config` rejects them as unknown configuration fields. The adapter still sends them on create/update, so a future server that accepts them keeps working, but nothing today depends on the server persisting them.

## Isolation declaration

Hindsight exposes no server-side bank metadata that says a bank is disposable, so the isolation boundary is **declared in the manifest** and enforced against the live server:

```json
"isolation": {
  "disposable": true,
  "reason": "Dedicated synthetic-validation bank ...",
  "boundary": "dedicated_test_bank"
}
```

`isolation` is optional. A bank without it is **not** disposable: the provider refuses to prove its isolation, and any write to it is refused by the isolation guard. The bank's *name* is never consulted — a production bank called `prod-sandbox` stays production. See `docs/adr/ADR-032-isolation-declaration-and-e2e-grant-binding.md`.

Because the declaration is what authorises a write, adding a disposable bank to this tree is a reviewable change: the manifest is version-controlled, and the bank must not appear in any agent's routing path (`ROUTING.md`).

## Safety

Provisioning never deletes Banks or memories. It creates missing Banks and reconciles the server-supported mission field. Schema errors abort manifest loading before API writes. Do not put secrets or personal data in manifests or seed files.