# Brand: LIMU — Production Assurance for Agent Memory

# LIMU

**Production Assurance for Agent Memory.**

LIMU is an engineering platform for agent memory infrastructure: it
deploys, inspects, diagnoses, validates, backs up and delivers against a
memory provider, and it produces evidence for every claim it makes.

> LIMU is **not** an official Hindsight product and does not claim
> endorsement by the upstream project. It is not a general agent
> framework and not a memory database. The memory algorithms belong to
> the provider; LIMU owns the engineering around them.

LIMU（忆验）——让 Agent 长期记忆从跑得通走向可交付、可验证、可恢复。

---

## Product direction

LIMU currently focuses on being **shared memory management infrastructure for
Hermes Agent, OpenAI Codex, Cursor and other AI coding tools**, using Hindsight
as its single supported memory backend in the current delivery scope.

LIMU provides the shared integration, trusted tool identity, namespace
resolution, authorization, operational management, backup/recovery and audit
layer. Hindsight remains responsible for memory storage, extraction, retrieval
and reflection. LIMU does not reimplement Hindsight's memory engine.

The near-term acceptance target is a controlled project memory space that
Hermes, Codex and Cursor can independently access: authorized tools can read
and update shared project memory, changes are visible across tools and
sessions, and unauthorized access is denied.

Current execution order:

1. Engineering baseline and security defect closure.
2. Unified Hindsight connection, bank and operation management.
3. Trusted identity, namespace isolation and authorization.
4. Hermes, Codex and Cursor integration and cross-tool E2E validation.
5. Backup, restore, diagnostics and operational evidence.

Multi-backend support, a native memory engine, broad enterprise tenancy and
advanced memory-quality benchmarking are deferred until real usage justifies
them. See the [current positioning and execution plan](docs/roadmap/LIMU-CURRENT-POSITIONING-AND-EXECUTION-PLAN-2026-12-29.md).

---

## What it does

| Area | Capability |
|---|---|
| Environment | Audit the deployment, the provider and the memory banks |
| Provider | Inspect identity, health and configuration; classify failures |
| Deployment | Plan, obtain an explicit authorization, apply the approved plan |
| Integration | Verify that an agent host is wired to the provider |
| Validation | Prove the agent→memory loop end to end, in an isolated target |
| Reliability | Verify backup integrity; prove restorability with an isolated drill |
| Delivery | Produce a redacted, reproducible report with version fingerprints |

---

## Install

```bash
git clone <repository-url> limu
cd limu
uv sync
uv run limu doctor
```

The repository is a uv workspace with five independently versioned
distributions:

| Distribution | Directory | Provides |
|---|---|---|
| `limu-core` | `core/` | Domain, contracts, application, execution, authorization, policy, evidence |
| `limu-cli` | `apps/cli/` | The `limu` command |
| `limu-provider-hindsight` | `providers/hindsight/` | The Hindsight provider adapter |
| `limu` | `interfaces/sdk-python/` | The Python SDK |
| `limu-mcp` | `interfaces/mcp-server/` | The MCP server |

They share a PEP 420 implicit namespace (`limu.*`), so they install
side by side without colliding.

Requirements: Python 3.12+, Docker Engine with Compose V2 (for the
deployment and backup operations).

---

## Use

```bash
limu version
limu doctor
limu env audit --output json
limu provider inspect
limu provider diagnose --status-code 401
limu provider banks
limu workflow audit --output json
limu report generate --out ./acceptance
```

### Output contract

* `--output json` is the **only** machine-output parameter. There is no
  `--json` alias.
* **stdout** carries the machine result only. **stderr** carries
  progress and diagnostics. A JSON consumer never has to strip progress
  text out of the stream.
* The JSON carries a `schema_version`.
* Strict redaction is the default, and a credential is never emitted at
  any redaction level.

### Exit codes

| Code | Meaning |
|---:|---|
| 0 | all required checks passed |
| 1 | execution raised, or a check failed |
| 2 | no failure, but a warning or an unchecked item |
| 3 | preflight blocked, or authorization was refused |
| 64 | usage error (not an operation result) |

The exit code is **derived** from the result, never asserted by a
command. An operation that succeeded but produced a failing check does
not exit 0.

---

## The two rules that matter most

### 1. A side effect needs an explicit, bound authorization

```
limu provider deploy --plan --output json     # read the plan_digest
limu auth request ... --output json            # request
export LIMU_HUMAN_PRESENT=interactive-operator-confirmed
limu auth confirm --request-id <id>             # operator: MAC confirmation
limu auth approve --request-id <id> --confirmation <confirmation>
limu provider deploy --apply --grant <id>      # apply the approved plan
```

The grant is bound to the operation, the target, the plan digest and the
scope. A plan that changed after the approval invalidates the grant. An
agent may not approve its own request. A grant is single-use by default
and expires.

### 2. `NOT_CHECKED` is never `PASS`

Every check reports one of `PASS`, `WARN`, `FAIL`, `NOT_CHECKED`. A
check that did not run is `NOT_CHECKED`, and a run that skipped a check
cannot aggregate into a pass. The exit code reflects it (code 2).

---

## Production integrity requirements

A production deployment refuses to start unless evidence records and the
event checkpoint are authenticated independently. Configure two distinct
32-byte HMAC keys; do not reuse one key for both purposes:

Provision the production trust root and key directory from an
administrator session (replace the group with the dedicated service
group used by the installation):

```bash
sudo install -d -o root -g limu -m 0750 /etc/limu
printf '{"deployment_mode":"production"}\n' | sudo tee /etc/limu/deployment.json >/dev/null
sudo chown root:limu /etc/limu/deployment.json
sudo chmod 0640 /etc/limu/deployment.json
```

```bash
sudo sh -c 'umask 027; openssl rand -hex 32 > /etc/limu/evidence-mac.key'
sudo sh -c 'umask 027; openssl rand -hex 32 > /etc/limu/event-anchor.key'
sudo chown root:limu /etc/limu/*.key
sudo chmod 0640 /etc/limu/*.key
```

Set the following variables in the trusted service environment:

```bash
LIMU_EVIDENCE_MAC_KEY_FILE=/etc/limu/evidence-mac.key
LIMU_ANCHOR_KEY_FILE=/etc/limu/event-anchor.key
```

The key files must be outside their respective evidence and event-log
directories. In production, provision them under a host-owned directory
that the service account can read but cannot modify (for example,
root-owned `/etc/limu`, mode `0750`, with a dedicated read-only
service group; key files root-owned `0640`). The production deployment
trust root at `/etc/limu/deployment.json` follows the same rule:
it must be owned by a different host principal, and neither it nor any
parent directory may be writable by the service UID. A user-owned
`0600` file is not a production trust root. Run the service as an
unprivileged account, not root.

Back up the key material securely and document rotation/recovery
procedures.

For rotation, use keyring files instead of the single-key variables:

- `LIMU_EVIDENCE_MAC_KEYRING_FILE`
- `LIMU_ANCHOR_KEYRING_FILE`

Each JSON file has an `active_key_id` and a `keys` object mapping
key fingerprints (the first 16 hex characters of SHA-256) to 32-byte
hex keys. For example:

```json
{
  "active_key_id": "0123456789abcdef",
  "keys": {
    "0123456789abcdef": "<64-hex-character-key>",
    "fedcba9876543210": "<retired-64-hex-character-key>"
  }
}
```

The example identifiers are placeholders; each must match the fingerprint
of its corresponding key. Keep the new key active and retain old keys
until every record/checkpoint signed with them has passed the retention
and verification window. A new active key signs new records; retained
keys verify historical records. Removing a retired key revokes the
ability to verify records signed by it. Never reuse the evidence MAC key
as the checkpoint anchor key.

## Architecture

```
CLI ─────────┐
Python SDK ──┤
MCP Server ──┼──> Application Use Cases ──> Policy + Authorization
Host Plugin ─┘                                   │
                                       Operation Orchestrator
                                                │
                              ┌─────────────────┴─────────────────┐
                        Provider Adapters                  Evidence Store
```

> Host Plugin (`limu-plugin-<host>`) is **Planned**, not a delivered
> distribution: there is no installable plugin package today. The delivered
> entry points are the CLI, the Python SDK, the MCP Server and the Skills.
> Host integration today goes through Skills and the MCP/CLI surfaces, not a
> native plugin adapter. See `docs/audits/LIMU-AUD-002-...md` (F19).
> The plugin *interface* is defined but still `Proposed`
> (`docs/adr/ADR-014-R1.2-host-plugin-interface-design.md`); no plugin code
> exists yet.

The layering is enforced by
`tests/architecture/test_layer_dependencies.py` and the data-driven matrix
`tests/architecture/dependency_matrix.py`, not by convention. The rules:

* the domain imports nothing from `limu.*`;
* the contracts depend only on the domain;
* the application layer names no adapter;
* the CLI names a concrete adapter in exactly one file — the composition
  root — and nowhere else;
* the matrix covers every distribution (core, provider, CLI, SDK, MCP) and
  also detects dynamically imported edges (`importlib.import_module`,
  `__import__`); see `tests/architecture/test_dependency_matrix.py`.

### Layout

```
limu/
├── core/                     limu-core
│   └── src/limu/core/
│       ├── domain/            operation, check result, exit code, compatibility
│       ├── contracts/         provider, host, store, registry Ports
│       ├── application/       the shared use cases
│       ├── execution/         preflight → plan → authorize → run → verify → record
│       ├── authorization/     the grant lifecycle
│       ├── policy/            the rules that hold regardless of entry point
│       └── evidence/          redaction and the evidence store
├── apps/cli/                  limu-cli
├── providers/hindsight/       limu-provider-hindsight
├── interfaces/sdk-python/     limu
├── interfaces/mcp-server/     limu-mcp
├── skills/                    eight task skills in the host-native format
├── deploy/                    Compose profiles and deployment scripts
├── memory-bank/               declarative bank manifests
├── tests/                     architecture, negative and consistency tests
└── docs/                      PRD, SAD, ADRs, audits, roadmap
```

---

## Development

```bash
uv sync
uv run pytest -q
uv run ruff check .
```

The test suite has three parts:

* `tests/architecture/` — the dependency rules of the architecture.
* `tests/negative/` — the negative acceptance tests `NEG-001..047` from
  the design audit.
* `tests/test_entrypoint_consistency.py` — the same use case through
  different entry points produces the same contract.

---

## Provenance

This repository is the successor of
[HindsightDeploy](https://github.com/BryanTianjx/HindsightDeploy), a
community deployment and operations toolkit for Hindsight. The
deployment assets, the backup and restore machinery, the provider error
taxonomy and the host adapters are carried forward; the architecture was
rebuilt on the design baseline in `docs/`.

The design baseline (`docs/PRD-001`, `docs/SAD-001`, `docs/adr/`) is a
*Proposed* baseline. The ADRs have not been marked Accepted, and the
compatibility claims in this README are declarations unless a report
says otherwise.

## License

MIT. See `LICENSE`.
