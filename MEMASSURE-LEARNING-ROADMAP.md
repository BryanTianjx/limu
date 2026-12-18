# MemAssure Learning Roadmap

- **Document**: MEMASSURE-LEARNING-ROADMAP
- **Version**: R1.0
- **Date**: 2026-12-15
- **Scope**: Learning plan derived from the MemAssure architecture, implementation direction, and `MEMASSURE-AUD-002` engineering audit.
- **Status**: Learning baseline; this document does not represent implementation or audit remediation evidence.

## 1. Purpose

This roadmap turns the engineering knowledge exposed by MemAssure into a structured, project-driven learning programme. The objective is not to study technologies in isolation. Each topic should improve the ability to design, implement, test, review, and operate a reliable Agent Memory Engineering platform.

The learning loop is:

1. Understand a concept and the failure mode it addresses.
2. Locate the corresponding MemAssure design, source code, ADR, or audit finding.
3. Implement a bounded exercise or prototype.
4. Add positive and negative tests.
5. Record evidence, trade-offs, and unresolved questions.
6. Update the relevant design or implementation only when the change is justified.

This roadmap is educational. Passing a learning exercise does **not** close an AUD-002 finding, satisfy a release gate, or prove production readiness. Those require the evidence and closure rules in the audit baseline.

## 2. Learning outcomes

On completion, the learner should be able to:

- Explain and enforce the boundaries between Domain, Application, Contracts/Ports, Adapters, and external providers.
- Model memory operations and authorization as explicit lifecycles and state machines.
- Design trusted identity, approval, capability, and least-privilege boundaries that cannot be established by caller-supplied claims.
- Reason about concurrency, atomic claims, idempotency, crash recovery, and durable execution.
- Design evidence and event records with accurate integrity guarantees, secret redaction, and reproducible provenance.
- Build consistent CLI, SDK, MCP, and provider interfaces around shared application use cases.
- Package and validate independently installable Python distributions.
- Build CI/CD gates that test security properties, architecture constraints, packaging, provider contracts, and recovery procedures.
- Distinguish implemented, declared, tested, unsupported, and not-checked capabilities.
- Translate engineering assurance into a product capability that can be demonstrated with reproducible evidence.

## 3. Learning principles

1. **Project-driven, not syllabus-driven**: every topic must map to a real MemAssure design decision, source path, test, or audit finding.
2. **Security before convenience**: identity, authorization, isolation, and secret handling must fail closed.
3. **Contracts before adapters**: stabilize domain semantics and ports before expanding provider-specific behavior.
4. **Negative tests are first-class**: test how a system must refuse unsafe or invalid operations, not only its happy path.
5. **Evidence over assertions**: distinguish design intent, implementation, local test results, and CI/release evidence.
6. **Small, reviewable increments**: each exercise should have a bounded scope and explicit acceptance criteria.
7. **Python-first implementation**: keep the learning and implementation path aligned with the current Python-first project decision; do not introduce Rust merely as a learning exercise. Revisit Rust only if a measurable requirement and a bounded proof of concept justify it.

## 4. Roadmap overview

| Stage | Focus | Main outcome | Suggested dependency |
|---|---|---|---|
| 1 | Python engineering foundations and architecture | Understand and test the codebase's structural boundaries | Start here |
| 2 | Security engineering and authorization | Model trusted principals, grants, isolation, and fail-closed execution | Stage 1 |
| 3 | Reliability and durable execution | Handle concurrency, idempotency, event persistence, and recovery | Stages 1–2 |
| 4 | Agent Memory Engineering | Understand memory lifecycle, retrieval, evaluation, and provider boundaries | Stages 1–3 |
| 5 | Agent interfaces and platform delivery | Build reliable CLI/SDK/MCP/provider/package contracts | Stages 1–4 |
| 6 | Assurance, operations, and productization | Produce repeatable assurance evidence and accurate capability claims | Stages 1–5 |

Stages are a recommended order, not a rigid calendar. Security and reliability exercises should remain tied to the actual remediation work rather than being postponed until the end.

## 5. Stage 1 — Python engineering foundations and software architecture

### Objectives

Build the ability to understand the repository as a modular system, preserve dependency direction, and verify architecture through automated tests.

### Knowledge areas

- Python packaging fundamentals: `pyproject.toml`, build backends, wheels, editable installs, extras, entry points, dependency constraints.
- Python module and namespace package behavior, including PEP 420 and multi-distribution installation.
- Type hints, protocols, dataclasses, exceptions, context management, and testability.
- Clean Architecture / Hexagonal Architecture / Ports and Adapters.
- Domain-Driven Design fundamentals: entities, value objects, aggregates, domain services, application services, invariants.
- Dependency Inversion Principle and composition roots.
- State machines and explicit transition tables.
- Pytest fixtures, parametrization, monkeypatching, temporary directories, and architecture tests.

### MemAssure application

- Trace one operation from CLI/SDK entry point through Application Use Case, Domain model, Port, Adapter, and Provider.
- Identify which dependencies belong in Domain, Application, Contracts, and Adapters.
- Compare actual imports with the dependency rules in ADR-023.
- Inspect the architecture tests and identify whether any broad skip or exception weakens the guarantee.
- Review the independent distribution layout and the PEP 420 assumptions.

### Practical exercises

1. Draw a dependency diagram for one end-to-end use case.
2. Write a dependency matrix for each architectural layer.
3. Add an architecture test that rejects an explicitly forbidden import rather than relying on a broad allow-list.
4. Create clean virtual environments and build/install each distribution independently.
5. Test multiple installation orders and verify public imports and entry points.

### Completion criteria

- Can explain the dependency direction and composition root without relying only on directory names.
- Can identify a forbidden dependency and encode it as an automated test.
- Can reproduce package installation from a clean environment.
- Can explain the difference between a source-tree import that works and a distribution that is independently installable.

### Audit traceability

- AUD-002 findings F09 and F15.
- GitHub Issues: [#7 Architecture dependency rules](https://github.com/BryanTianjx/memassure/issues/7), [#10 Independent packaging and installation](https://github.com/BryanTianjx/memassure/issues/10).

## 6. Stage 2 — Security engineering and authorization

### Objectives

Understand the trust boundaries that protect memory operations and ensure that unsafe or unverifiable conditions cannot lead to side effects.

### Knowledge areas

- Threat modeling: assets, actors, trust boundaries, attack surfaces, abuse cases, and security invariants.
- Authentication versus authorization.
- Principal identity and trusted identity providers.
- RBAC, ABAC, capability-based security, least privilege, and scope restriction.
- Separation of Duties (SoD): requester, approver, and executor.
- Grant lifecycle, revocation, expiry, operation binding, use limits, and replay prevention.
- Target identity and resource isolation proofs.
- Fail-open versus fail-closed behavior.
- Secret management and credential redaction.
- Security testing: negative tests, adversarial inputs, bypass attempts, and side-effect assertions.

### MemAssure application

- Replace caller-asserted approver strings conceptually with a trusted Principal/Approval boundary.
- Model a Grant as a state machine with explicit legal transitions.
- Define the invariant that a caller-provided string or boolean cannot prove identity, approval, or isolation.
- Trace every path that can cause a provider-side write and identify the guard that must run before it.
- Separate mandatory credential redaction from optional, policy-controlled content redaction.
- Define what evidence is safe to retain and what authentication material must never be recorded.

### Practical exercises

1. Create a threat model for a memory write operation, including Agent, operator, MemAssure process, provider, and storage actors.
2. Write a Grant transition table and tests for every illegal transition.
3. Design negative tests for forged approver identity, self-approval, expired/revoked grants, wrong operation IDs, and concurrent use.
4. Build a credential-redaction test corpus covering DSNs, bearer tokens, nested JSON, exception messages, and OFF mode.
5. Instrument a fake Provider and assert its write method is called zero times whenever any required guard rejects or cannot establish a required fact.
6. Write an isolation contract that distinguishes a resource name from verifiable resource identity and isolation evidence.

### Completion criteria

- Can distinguish authentication evidence from caller-supplied identity metadata.
- Can state the authorization invariants and test invalid transitions.
- Can demonstrate that rejected operations produce no provider-side side effects.
- Can explain why a resource name containing `test` or `sandbox` is not an isolation proof.
- Can demonstrate that credentials remain redacted regardless of optional redaction settings.

### Audit traceability

- AUD-002 findings F01–F05, F06, and F07.
- GitHub Issues: [#1 Trusted principal identity](https://github.com/BryanTianjx/memassure/issues/1), [#2 Atomic Grant claim and replay protection](https://github.com/BryanTianjx/memassure/issues/2), [#3 Verifiable E2E isolation](https://github.com/BryanTianjx/memassure/issues/3), [#4 Mandatory credential redaction](https://github.com/BryanTianjx/memassure/issues/4), [#5 Unified execution guard pipeline](https://github.com/BryanTianjx/memassure/issues/5).

## 7. Stage 3 — Reliability engineering and durable execution

### Objectives

Design operations that remain correct under concurrency, retries, partial failure, process termination, and recovery.

### Knowledge areas

- Concurrency primitives and process-level coordination.
- Atomic state transitions, transactions, compare-and-swap concepts, file locks, and database transactions.
- Idempotency keys and duplicate request handling.
- At-least-once delivery, retry semantics, and exactly-once effect limitations.
- Durable execution and crash recovery.
- Event persistence and event lifecycle.
- Operation state machines and terminal-state invariants.
- Atomic file replacement, permissions, fsync, and recovery from partial writes.
- Checksums, hash chains, signatures, and the distinct guarantees each provides.
- Fault injection and recovery testing.

### MemAssure application

- Analyze the interval between Grant validation and consumption as a concurrency race.
- Design an atomic claim that occurs before the provider side effect.
- Define the recovery behavior for a process that crashes after claim but before completion.
- Trace whether important events are actually persisted on the default CLI/SDK execution path.
- Distinguish a single-record SHA-256 checksum from a hash chain and from tamper resistance against a privileged local attacker.
- Define legal OperationContext transitions and immutable terminal states.

### Practical exercises

1. Implement a small multi-process counter or one-time token store and prove that only one process can claim a single-use token.
2. Add idempotency-key tests for repeated requests and retry after timeout.
3. Simulate crashes at each boundary: before claim, after claim, during provider call, after provider success, and before evidence persistence.
4. Design a minimal persistent event log and verify that default execution paths actually write to it.
5. Build a tamper-detection exercise that demonstrates what a hash chain detects and what it cannot protect against.
6. Add fault-injection tests for file permission failures, partial writes, and recovery.

### Completion criteria

- Can explain why validating then consuming a one-time grant is not atomic.
- Can define duplicate, timeout, retry, and crash-recovery semantics.
- Can demonstrate single-winner behavior under multi-process contention.
- Can distinguish event persistence, record integrity, tamper evidence, and immutability.
- Can show that failure to persist required evidence is handled according to an explicit policy.

### Audit traceability

- AUD-002 findings F02, F11, F12, and F13.
- GitHub Issues: [#2 Atomic Grant claim](https://github.com/BryanTianjx/memassure/issues/2), [#6 Evidence integrity and persistent EventStore](https://github.com/BryanTianjx/memassure/issues/6).

## 8. Stage 4 — Agent Memory Engineering

### Objectives

Understand memory as a governed data lifecycle and evaluate memory behavior independently of the underlying storage/provider implementation.

### Knowledge areas

- Agent context versus persistent memory.
- Short-term, working, episodic, semantic, and procedural memory concepts.
- Memory ingestion, normalization, extraction, storage, retrieval, recall, update, consolidation, and deletion.
- Memory lifecycle, retention, provenance, consent, and governance.
- Retrieval strategies: keyword, metadata, vector/semantic, hybrid, and reranking.
- Relevance, freshness, confidence, deduplication, and conflict resolution.
- Memory evaluation: retrieval quality, answer grounding, recall/precision, latency, cost, and regression datasets.
- Provider abstraction and capability negotiation.
- Hindsight and Mem0 OSS architecture concepts; compare responsibilities and integration boundaries rather than assuming feature equivalence.

### MemAssure application

- Define the lifecycle of a memory operation from ingestion through retrieval and deletion.
- Identify which lifecycle guarantees belong to MemAssure and which are delegated to a provider.
- Define a provider-neutral contract for the capabilities the application actually needs.
- Treat provider capability declarations as claims that require contract tests and runtime evidence.
- Build evaluation datasets that test retrieval quality and lifecycle behavior separately from security controls.
- Document the boundary between memory quality assurance and memory-operation security assurance.

### Practical exercises

1. Draw a memory lifecycle model and identify state, provenance, retention, and deletion responsibilities.
2. Create a small evaluation corpus with expected relevant memories and hard negative examples.
3. Compare keyword, semantic, and hybrid retrieval on the same corpus; record precision/recall trade-offs.
4. Define a Provider Contract Test suite for list, retrieve, write, delete, health, and error semantics.
5. Compare Hindsight and Mem0 concepts using a capability matrix with columns for declared, implemented, tested, and not checked.
6. Test behavior when a provider times out, returns malformed data, or reports an unsupported capability.

### Completion criteria

- Can explain the difference between context assembly and persistent memory.
- Can describe the lifecycle and governance of a memory item.
- Can evaluate retrieval with a reproducible dataset rather than anecdotal examples.
- Can separate provider-neutral application behavior from provider-specific capabilities.
- Can identify which claims are measured and which remain unverified.

### Audit traceability

- Primarily supports the product and provider direction; it is not a substitute for AUD-002 security remediation.
- Relevant audit findings: F03, F14, F17, and F20.
- GitHub Issues: [#3 E2E isolation](https://github.com/BryanTianjx/memassure/issues/3), [#9 Hindsight Provider hardening](https://github.com/BryanTianjx/memassure/issues/9), [#12 CI/CD and capability accuracy](https://github.com/BryanTianjx/memassure/issues/12).

## 9. Stage 5 — Agent interfaces and platform delivery

### Objectives

Expose consistent application capabilities through multiple interfaces without duplicating business logic or weakening security boundaries.

### Knowledge areas

- CLI design: command hierarchy, exit codes, machine-readable output, and stable contracts.
- SDK design: public API stability, typed inputs/outputs, exceptions, and lifecycle management.
- Model Context Protocol (MCP): tool schemas, JSON Schema validation, tool errors, and trust boundaries.
- Agent Skills and host integration concepts.
- Plugin/adapter architecture and dependency injection.
- Provider error taxonomies, capability contracts, and compatibility testing.
- Versioning, semantic compatibility, optional dependencies, and distribution boundaries.
- Documentation as an executable interface contract.

### MemAssure application

- Ensure CLI, SDK, and MCP call the same Application Use Cases.
- Validate MCP input types and constraints before application execution.
- Avoid coercion that changes user intent, such as treating a non-empty string `"false"` as boolean true.
- Define which Provider dependencies are required versus optional for each distribution.
- Make provider errors distinguish empty results from authorization, network, server, and schema failures.
- Keep Planned host integrations separate from implemented and tested capabilities.

### Practical exercises

1. Select one use case and document its CLI, SDK, and MCP contract side by side.
2. Create a shared set of contract tests that exercise the same semantic cases through each interface.
3. Define strict MCP schemas and test missing, extra, malformed, and wrong-typed fields.
4. Build each distribution in a clean environment and test its public entry point.
5. Create a Provider error taxonomy and map representative failures to stable error codes.
6. Produce a capability matrix that distinguishes Implemented, Declared, Tested, Unsupported, and NOT_CHECKED.

### Completion criteria

- Equivalent operations have consistent semantics across CLI, SDK, and MCP.
- Invalid inputs are rejected before side effects.
- Each distribution has reproducible build/install/import/smoke evidence.
- Provider errors preserve actionable categories without leaking secrets.
- Documentation does not label a placeholder integration as delivered.

### Audit traceability

- AUD-002 findings F08, F10, F14, F15, and F19.
- GitHub Issues: [#8 CLI/SDK/MCP contracts](https://github.com/BryanTianjx/memassure/issues/8), [#9 Hindsight Provider hardening](https://github.com/BryanTianjx/memassure/issues/9), [#10 Independent packaging](https://github.com/BryanTianjx/memassure/issues/10), [#12 Capability accuracy](https://github.com/BryanTianjx/memassure/issues/12).

## 10. Stage 6 — Assurance, operations, and productization

### Objectives

Turn engineering controls into repeatable verification, operational confidence, and honest product capabilities.

### Knowledge areas

- CI/CD design and required status checks.
- Dependency and static security scanning.
- Type checking, coverage, architecture tests, and contract tests.
- Integration testing, fault injection, and environment matrices.
- Backup/restore, migration, upgrade, rollback, and disaster recovery drills.
- Runtime diagnostics, observability, structured logs, and metrics.
- Compatibility fingerprints and reproducible reports.
- Security assurance cases and evidence traceability.
- Product capability maturity and release governance.
- Product positioning for Agent Memory Engineering / Memory Assurance.

### MemAssure application

- Map each security invariant and audit requirement to an automated gate.
- Require P0 negative tests as release-blocking checks.
- Preserve CI logs and artifacts so failures can be diagnosed and reproduced.
- Test backup and restore as an operational procedure, not merely as the existence of scripts.
- Record version fingerprints and evidence provenance in reports.
- Avoid claims such as tamper-proof, production-safe, fully compatible, or plugin-supported unless the corresponding property is implemented and tested.
- Describe product value in terms of verifiable controls and evidence, not a list of integrations.

### Practical exercises

1. Build a traceability matrix from audit finding → requirement → code → test → CI gate → evidence artifact.
2. Add a release workflow that fails when any required security negative test fails.
3. Run a backup/restore drill in an isolated environment and record recovery objectives and observed results.
4. Produce a compatibility report that marks unmeasured fields NOT_CHECKED.
5. Write a concise assurance case for one memory write operation: claim, argument, evidence, limitations.
6. Draft a capability statement that clearly separates current implementation from planned roadmap items.

### Completion criteria

- Every release-critical security invariant has a required automated test or explicitly documented manual verification.
- CI failures have retrievable logs and actionable diagnostics.
- Backup/restore and upgrade claims are supported by drill evidence.
- Compatibility reports distinguish declared support from tested support.
- Product claims are traceable to implementation and verification evidence.

### Audit traceability

- AUD-002 findings F17, F18, F19, and F20, plus the cross-cutting G0–G3 gates.
- GitHub Issues: [#11 Repository hygiene](https://github.com/BryanTianjx/memassure/issues/11), [#12 CI/CD release gates and capability accuracy](https://github.com/BryanTianjx/memassure/issues/12).

## 11. Recommended execution sequence

Use the following sequence to avoid studying advanced topics without the foundations needed to apply them:

1. **Architecture baseline**: complete the Stage 1 dependency map and package-install exercises.
2. **Security invariants**: complete the Stage 2 threat model, identity model, Grant state machine, and redaction tests.
3. **Atomic execution**: complete the Stage 3 single-use claim, idempotency, and crash-recovery exercises.
4. **Memory semantics**: complete the Stage 4 lifecycle and retrieval evaluation exercises.
5. **Interface consistency**: complete the Stage 5 CLI/SDK/MCP contract and independent packaging exercises.
6. **Assurance evidence**: complete the Stage 6 traceability, CI, recovery, and capability-report exercises.

For practical engineering work, prioritize the P0 remediation concepts (Stages 2–3) immediately after establishing enough Stage 1 architecture context. Memory retrieval optimization must not displace unresolved authorization, isolation, or credential-leakage risks.

## 12. Learning record template

For each study or implementation task, record:

| Field | Description |
|---|---|
| Topic | The concept being studied |
| Problem statement | The concrete engineering failure or requirement |
| Repository reference | Source path, ADR, design document, or audit finding |
| Hypothesis | Expected behavior or design invariant |
| Exercise | Bounded implementation, experiment, or analysis |
| Tests | Positive tests and negative tests |
| Evidence | Commands, results, CI links, reports, or artifacts |
| Limitations | What the exercise does not prove |
| Follow-up | Next question or engineering task |

A task is not complete merely because the topic has been read. Completion requires an explanation, a practical artifact, and evidence appropriate to the task.

## 13. Suggested reference map

Use repository materials as the primary learning source:

- `MEMASSURE-AUD-002`: comprehensive engineering audit and remediation baseline; findings, negative tests, Issues, and G0–G3 gates.
- `docs/adr/`: architecture decisions and the constraints they establish.
- `core/src/memassure/core/domain/`: domain models, invariants, and lifecycle semantics.
- `core/src/memassure/core/application/`: application use cases and orchestration.
- `core/src/memassure/core/contracts/`: ports and interface contracts.
- `core/src/memassure/core/execution/`: execution lifecycle and side-effect boundary.
- `core/src/memassure/core/authorization/`: principal, approval, and Grant lifecycle.
- `core/src/memassure/core/evidence/`: evidence records, redaction, and persistence.
- `providers/hindsight/`: provider adapter and provider-specific behavior.
- `interfaces/sdk/` and `interfaces/mcp-server/`: public integration contracts.
- `tests/architecture/` and other test suites: executable constraints and regression evidence.
- `.github/workflows/`: automated verification and release gates.

Paths are learning entry points, not assertions that every desired capability is already implemented or correct. Confirm the current branch and source before using a path as implementation evidence.

## 14. Out of scope and guardrails

- This roadmap does not authorize broad refactoring, release, merge, or deployment.
- It does not replace the AUD-002 remediation plan or Issue acceptance criteria.
- It does not prescribe Rust adoption; the current implementation learning path remains Python-first.
- It does not assume Hindsight and Mem0 are interchangeable or that both are already supported.
- It does not treat MCP, Skills, or a documented plugin directory as proof of a complete host integration.
- It does not treat a passing unit test as proof of production safety without integration, concurrency, and operational evidence where required.

## 15. Change history

| Version | Date | Changes |
|---|---|---|
| R1.0 | 2026-12-15 | Initial project-driven learning roadmap derived from MemAssure engineering topics and AUD-002 findings. |
