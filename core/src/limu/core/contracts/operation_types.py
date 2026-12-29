"""The operation types the core knows, as named constants.

M1-01: the operation type of a use case used to be a bare string
literal at two places that had to agree: the call site
(``executor.run(operation_type=...)``) and the trusted operation
registry (``DEFAULT_READ_ONLY_OPERATIONS`` / ``DEFAULT_PURE_OPERATIONS``
in :mod:`limu.core.execution.operations`).

Nothing checked that they agreed. When they did not, the use case was
silently treated as a *write* -- the registry's restrictive default --
and refused by the mode contract. That is exactly what happened to the
three workflow operation types: ``workflow.audit``, ``workflow.launch``
and ``workflow.reliability`` were never declared read-only, so every
``limu workflow <name>`` command has been failing since the
registry was introduced, with no test to notice.

The constants live here, in the contracts layer, because that is the
one layer both the application layer (which calls ``executor.run``) and
the execution layer (which holds the registry) may depend on. Putting
them in either of those layers would invert an arrow.

Every operation type the core runs is named here. The registry in
:mod:`limu.core.execution.operations` derives its read-only and
pure sets from these names, and the call sites import them, so a
call site and the registry can no longer drift apart.

This module is **not a Port**: it declares no protocol and nothing
implements it. It is a *shared vocabulary* -- the names both sides of
the execution boundary must agree on. That is why it lives in the
contracts layer: the application layer (which calls ``executor.run``)
and the execution layer (which holds the registry) both need it, and
neither may depend on the other.

Not to be confused with :mod:`limu.core.contracts.operation`,
which holds the plan digest -- a pure function the authorization layer
and the execution layer also share.
"""

from __future__ import annotations

# ── the inspection and verification operations (read-only) ──────────────

PROVIDER_INSPECT = "provider.inspect"
PROVIDER_DIAGNOSE = "provider.diagnose"
PROVIDER_BANKS_INSPECT = "provider.banks.inspect"
ENVIRONMENT_INSPECT = "environment.inspect"
ENVIRONMENT_DOCTOR = "environment.doctor"
BACKUP_VERIFY = "backup.verify"
AGENT_VALIDATE_CONNECTION = "agent.validate_connection"
MEMORY_RECALL = "memory.recall"
TEST_READ = "test.read"

# ── the workflows (read-only: they compose read-only use cases) ─────────
#
# M1-01: these three were missing from the registry. A workflow only
# aggregates the results of the use cases it calls and writes nothing
# of its own, so it is read-only -- but the registry could not know
# that, because the operation type was a bare string.

WORKFLOW_AUDIT = "workflow.audit"
WORKFLOW_LAUNCH = "workflow.launch"
WORKFLOW_RELIABILITY = "workflow.reliability"

# ── the plan operations (pure: they compute a description) ──────────────

PROVIDER_DEPLOY_PLAN = "provider.deploy.plan"

# ── the side-effecting operations ───────────────────────────────────────

PROVIDER_DEPLOY = "provider.deploy"
BACKUP_CREATE = "backup.create"
RESTORE_DRILL = "restore.drill"
MEMORY_E2E = "memory.e2e"
MEMORY_RETAIN = "memory.retain"
MEMORY_UPDATE = "memory.update"


#: Every operation type the core names, in one place.
#:
#: A use case that runs an operation whose type is not in this set is
#: a bug: the registry treats an unknown type as a write, and the
#: mode contract will refuse it in a read-only mode.
KNOWN_OPERATION_TYPES = frozenset(
    {
        PROVIDER_INSPECT,
        PROVIDER_DIAGNOSE,
        PROVIDER_BANKS_INSPECT,
        ENVIRONMENT_INSPECT,
        ENVIRONMENT_DOCTOR,
        BACKUP_VERIFY,
        AGENT_VALIDATE_CONNECTION,
        MEMORY_RECALL,
        TEST_READ,
        WORKFLOW_AUDIT,
        WORKFLOW_LAUNCH,
        WORKFLOW_RELIABILITY,
        PROVIDER_DEPLOY_PLAN,
        PROVIDER_DEPLOY,
        BACKUP_CREATE,
        RESTORE_DRILL,
        MEMORY_E2E,
        MEMORY_RETAIN,
        MEMORY_UPDATE,
    }
)


__all__ = [
    "AGENT_VALIDATE_CONNECTION",
    "BACKUP_CREATE",
    "BACKUP_VERIFY",
    "ENVIRONMENT_DOCTOR",
    "ENVIRONMENT_INSPECT",
    "KNOWN_OPERATION_TYPES",
    "MEMORY_E2E",
    "MEMORY_RECALL",
    "MEMORY_RETAIN",
    "MEMORY_UPDATE",
    "PROVIDER_BANKS_INSPECT",
    "PROVIDER_DEPLOY",
    "PROVIDER_DEPLOY_PLAN",
    "PROVIDER_DIAGNOSE",
    "PROVIDER_INSPECT",
    "RESTORE_DRILL",
    "TEST_READ",
    "WORKFLOW_AUDIT",
    "WORKFLOW_LAUNCH",
    "WORKFLOW_RELIABILITY",
]
