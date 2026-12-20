# Delivery capability status (REV-009 follow-up)

This page separates **what is delivered**, **what is integrated another
way**, and **what is planned but not delivered**, so the README and the
architecture diagrams are not read as claiming more than exists.

## Delivered (installable / runnable)

| Capability | Where | Notes |
|---|---|---|
| CLI | `apps/cli` (`memassure`) | deploy, doctor, backup/restore, workflow, operation/evidence inspection |
| Python SDK | `interfaces/sdk-python` (`memassure.sdk`) | composes the core; provider via factory/registry |
| MCP Server | `interfaces/mcp-server` | tool surface over the use cases |
| Hindsight provider adapter | `providers/hindsight` | the first-party provider adapter |
| 8 task Skills | skills/ | host integration through skills, not a plugin |
| E2E validation, backup/restore, delivery reports | core/application | see the use cases |

## Integrated another way (not a separate distribution)

| Capability | How it is reached | What it is NOT |
|---|---|---|
| Host integration | Skills + MCP/CLI surfaces | not a native plugin adapter |
| Provider implementations | adapter behind the Port | not a second full provider framework |

## Planned / not delivered (do not treat as shipped)

| Capability | Status | What would make it delivered |
|---|---|---|
| `memassure-plugin-<host>` Host Plugin | **Planned** (ADR-014; interface defined in ADR-014-R1.2, still Proposed) | an installable plugin package with a host manifest, permission model, lifecycle and a compatibility matrix |
| Full multi-provider matrix | planned | additional adapters + conformance tests |

## Known defects (not yet fixed)

None. The two defects found on 2026-12-20 were fixed the same day:

| Defect | Status | Where |
|---|---|---|
| `workflow.audit` / `workflow.launch` / `workflow.reliability` were not declared READ in the trusted operation registry, so the three `memassure workflow <name>` commands could not run (exit 3) | **fixed** — the operation types are now named constants shared by the call site and the registry | `core/src/memassure/core/contracts/operation_types.py`, `core/src/memassure/core/execution/operations.py`; M1-01 |
| `MEMASSURE_DEPLOYMENT_CONFIG` could redirect the deployment trust root to another 0600 file, downgrading a production deployment to `basic` | **fixed** — the variable is now a fallback, consulted only when the default trust root does not exist | `core/src/memassure/core/execution/deployment_mode.py`; M1-08 |

## Rules for docs and diagrams

1. A capability is listed as delivered only when there is an installable
   distribution and a verification path. Otherwise it is Planned.
2. An architecture diagram must mark planned entry points (e.g. the README
   now annotates Host Plugin as Planned).
3. "Integration through Skills" is not evidence of a plugin.

See `docs/audits/MEMASSURE-AUD-002-comprehensive-engineering-audit-and-remediation-baseline.md`
(F19) and `docs/architecture/SAD-001-system-architecture.md` for the
decisions this status reflects.
