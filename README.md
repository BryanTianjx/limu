# Brand: LIMU (formerly LIMU) — 迁移进行中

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
git clone <repository-url> memassure
cd memassure
uv sync
uv run memassure doctor
```

The repository is a uv workspace with five independently versioned
distributions:

| Distribution | Directory | Provides |
|---|---|---|
| `memassure-core` | `core/` | Domain, contracts, application, execution, authorization, policy, evidence |
| `memassure-cli` | `apps/cli/` | The `memassure` command |
| `memassure-provider-hindsight` | `providers/hindsight/` | The Hindsight provider adapter |
| `memassure` | `interfaces/sdk-python/` | The Python SDK |
| `memassure-mcp` | `interfaces/mcp-server/` | The MCP server |

They share a PEP 420 implicit namespace (`memassure.*`), so they install
side by side without colliding.

Requirements: Python 3.12+, Docker Engine with Compose V2 (for the
deployment and backup operations).

---

## Use

```bash
memassure version
memassure doctor
memassure env audit --output json
memassure provider inspect
memassure provider diagnose --status-code 401
memassure provider banks
memassure workflow audit --output json
memassure report generate --out ./acceptance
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
memassure provider deploy --plan --output json     # read the plan_digest
memassure auth request ... --output json            # request
export MEMASSURE_HUMAN_PRESENT=interactive-operator-confirmed
memassure auth confirm --request-id <id>             # operator: MAC confirmation
memassure auth approve --request-id <id> --confirmation <confirmation>
memassure provider deploy --apply --grant <id>      # apply the approved plan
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
sudo install -d -o root -g memassure -m 0750 /etc/memassure
printf '{"deployment_mode":"production"}\n' | sudo tee /etc/memassure/deployment.json >/dev/null
sudo chown root:memassure /etc/memassure/deployment.json
sudo chmod 0640 /etc/memassure/deployment.json
```

```bash
sudo sh -c 'umask 027; openssl rand -hex 32 > /etc/memassure/evidence-mac.key'
sudo sh -c 'umask 027; openssl rand -hex 32 > /etc/memassure/event-anchor.key'
sudo chown root:memassure /etc/memassure/*.key
sudo chmod 0640 /etc/memassure/*.key
```

Set the following variables in the trusted service environment:

```bash
MEMASSURE_EVIDENCE_MAC_KEY_FILE=/etc/memassure/evidence-mac.key
MEMASSURE_ANCHOR_KEY_FILE=/etc/memassure/event-anchor.key
```

The key files must be outside their respective evidence and event-log
directories. In production, provision them under a host-owned directory
that the service account can read but cannot modify (for example,
root-owned `/etc/memassure`, mode `0750`, with a dedicated read-only
service group; key files root-owned `0640`). The production deployment
trust root at `/etc/memassure/deployment.json` follows the same rule:
it must be owned by a different host principal, and neither it nor any
parent directory may be writable by the service UID. A user-owned
`0600` file is not a production trust root. Run the service as an
unprivileged account, not root.

Back up the key material securely and document rotation/recovery
procedures.

For rotation, use keyring files instead of the single-key variables:

- `MEMASSURE_EVIDENCE_MAC_KEYRING_FILE`
- `MEMASSURE_ANCHOR_KEYRING_FILE`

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

> Host Plugin (`memassure-plugin-<host>`) is **Planned**, not a delivered
> distribution: there is no installable plugin package today. The delivered
> entry points are the CLI, the Python SDK, the MCP Server and the Skills.
> Host integration today goes through Skills and the MCP/CLI surfaces, not a
> native plugin adapter. See `docs/audits/MEMASSURE-AUD-002-...md` (F19).
> The plugin *interface* is defined but still `Proposed`
> (`docs/adr/ADR-014-R1.2-host-plugin-interface-design.md`); no plugin code
> exists yet.

The layering is enforced by
`tests/architecture/test_layer_dependencies.py` and the data-driven matrix
`tests/architecture/dependency_matrix.py`, not by convention. The rules:

* the domain imports nothing from `memassure.*`;
* the contracts depend only on the domain;
* the application layer names no adapter;
* the CLI names a concrete adapter in exactly one file — the composition
  root — and nowhere else;
* the matrix covers every distribution (core, provider, CLI, SDK, MCP) and
  also detects dynamically imported edges (`importlib.import_module`,
  `__import__`); see `tests/architecture/test_dependency_matrix.py`.

### Layout

```
memassure/
├── core/                     memassure-core
│   └── src/memassure/core/
│       ├── domain/            operation, check result, exit code, compatibility
│       ├── contracts/         provider, host, store, registry Ports
│       ├── application/       the shared use cases
│       ├── execution/         preflight → plan → authorize → run → verify → record
│       ├── authorization/     the grant lifecycle
│       ├── policy/            the rules that hold regardless of entry point
│       └── evidence/          redaction and the evidence store
├── apps/cli/                  memassure-cli
├── providers/hindsight/       memassure-provider-hindsight
├── interfaces/sdk-python/     memassure
├── interfaces/mcp-server/     memassure-mcp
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
