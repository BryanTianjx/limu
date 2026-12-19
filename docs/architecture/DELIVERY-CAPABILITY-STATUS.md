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
| `memassure-plugin-<host>` Host Plugin | **Planned** (ADR-014, AUD-002-F19) | an installable plugin package with a host manifest, permission model, lifecycle and a compatibility matrix |
| Full multi-provider matrix | planned | additional adapters + conformance tests |

## Rules for docs and diagrams

1. A capability is listed as delivered only when there is an installable
   distribution and a verification path. Otherwise it is Planned.
2. An architecture diagram must mark planned entry points (e.g. the README
   now annotates Host Plugin as Planned).
3. "Integration through Skills" is not evidence of a plugin.

See `docs/audits/MEMASSURE-AUD-002-comprehensive-engineering-audit-and-remediation-baseline.md`
(F19) and `docs/architecture/SAD-001-system-architecture.md` for the
decisions this status reflects.
