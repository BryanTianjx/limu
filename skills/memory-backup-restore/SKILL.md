# Memory Backup and Restore

Check that backups exist, that their integrity is intact, and -- when
asked -- that one of them can actually be restored.

## When to use

- Before a release or an upgrade.
- When the customer asks whether the backups are usable.
- As part of a reliability workflow.

## Preconditions

- The deployment is running.
- A writable backup directory.

## Steps

1. Verify the integrity:

   ```bash
   memassure backup verify --output json
   ```

   This proves the artifacts and their checksums agree. It does **not**
   prove that a backup can be restored. The report says so explicitly:
   `restore_verified` stays false.

2. To prove restorability, run a drill into a disposable container:

   ```bash
   memassure restore test --target <backup-path> --grant <grant_id>
   ```

   The drill restores into a throwaway container. It does not overwrite
   the source backup and it does not modify the production deployment.

3. Report the two results separately. "Backup verified" and "restore
   verified" are different claims, and only the second one means the
   data can come back.

## Risks

- The restore drill creates a temporary container. It does not touch the
  running deployment.
- A drill needs an authorization grant.

## Acceptance

- The integrity check passed.
- The drill, when run, reported `restore_verified: true`.
- The report states both results, and does not merge them.
