# ADR-027: Guard Pipeline state is immutable at the ordinary API layer (not a process security boundary)

Status: accepted

> Scope note (REV-005-003): this ADR guarantees immutability against
> ordinary API callers -- attribute assignment and container mutation on
> the public object. It does **not** claim a security boundary against
> arbitrary code in the same Python process. `object.__setattr__`,
> monkeypatching the class, or same-process malicious code can still
> reach internal state. For untrusted plugins/extensions, use a separate
> process with OS-level isolation and restricted IPC; keep the
> Executor-side canonical cross-check as defence in depth. See
> `docs/security/threat-model-guard-pipeline.md`.

## Context

The REV-004 hardening added an Executor-side cross-check that verifies
implementation identity, canonical order, and the absence of duplicate or
forged guard results. That cross-check was the backstop: it caught a
pipeline whose private state had been mutated before execution.

REV-004-003 recorded the residual that the cross-check alone was not
enough. The pipeline's `_guards`, `_order` and `_required` were ordinary
Python attributes. A caller could still do, after construction:

    pipeline._guards.clear()
    pipeline._order = ["principal", "grant", ...]
    pipeline._required = frozenset()
    pipeline.run = forged_run

and have those changes take effect. The Executor cross-check would then
refuse execution, but only at run time -- the object was still mutable,
and any future refactor that trusted pipeline.required would reintroduce
the bypass. Python private names are convention-only, not enforcement.

## Decision

Make the pipeline's state language-level immutable, in the class, not
at the Executor:

1. `_guards` is a `types.MappingProxyType`; `_order` is a `tuple`;
   `_required` a `frozenset`; `_guard_identities` a `MappingProxyType`.
   None can be mutated in place -- `.clear()`, `__setitem__`, `.pop`
   and friends raise.

2. The class declares `__slots__` for exactly those state attributes plus
   `_locked`, so a caller cannot add new instance attributes. In
   particular `pipeline.run = forged_run` raises, because `run` is not a
   slot and the class has no `__dict__`.

3. `__setattr__` rejects any rebinding of a slot after construction
   (a `_locked` flag is set last in `__init__`). So
   `pipeline._order = [...]` and `pipeline._required = ...` raise
   instead of taking effect. Construction goes through the same method
   while `_locked` is false, then sets `_locked` with
   `object.__setattr__`.

4. The public `guards`, `order`, `required` and `guard_identities`
   properties return the read-only views themselves, not mutable copies.
   `required` was already a frozenset; the others became proxies/tuples.

5. The Executor-side canonical cross-check is retained as defence in
   depth. It is no longer the only line of defence, and a test that
   mutates state can now assert the mutation is blocked at the source
   rather than relying on the backstop.

## Consequences

- Tampering with the guard registry, order or required set now fails at
  the assignment site with `AttributeError`/`TypeError`, before any
  execution. Tests were reframed around that: a new
  `_expect_tampering_blocked` helper asserts the raise, and the
  result-forgery helpers (which could no longer bind an instance
  `run`) inject via `monkeypatch.setattr` on the class so the
  Executor-side duplicate/forged/dropped checks are still exercised.
- `test_pipeline_properties_are_read_only_views` replaces the old
  "properties return copies" test: it now asserts the exposed objects
  cannot be mutated at all.

### Deviation from the hardening skill

`security-pipeline-hardening` rule 1 says "properties return copies".
This ADR deliberately returns read-only views instead, which is stronger:
a caller cannot mutate the exposed object at all. The risk of the skill
wording ("exposing live references") does not apply here, because the
pipeline itself is locked and the views are proxies/tuples/frozensets.
If a future caller needs a mutable working copy, it must `dict(...)`
explicitly.

## Alternatives considered

- Keep mutable private attributes and rely on the Executor cross-check
  (previous state). Rejected: the object remained mutable and any code
  that trusted its `required` field reintroduced the bypass.
- Use `__slots__` without the lock. Rejected: without `__setattr__`
  rebinding `_order`/`_required` would still work.
- Make the pipeline a frozen dataclass. Rejected: the guards callables
  and the required-set union during construction need mutable
  intermediate state, and a frozen dataclass would not cover
  `__setattr__` on the instance slots uniformly.

## Verification

- 18 tampering tests pass, including the reframed property and
  result-forgery tests.
- Reverse verification: removing the `__setattr__` lock fails 4 tests;
  reverting `_guards`/`_order` to mutable containers fails 8 tests.
- Full local gate: 246 passed, ruff clean (working tree).
- Committed-tree gate via `git worktree` at HEAD: 244 passed, 2 skipped
  (the two skips are the mypy/bandit-backed CI-gate tests, skipped when
  those tools are not installed in that environment).
