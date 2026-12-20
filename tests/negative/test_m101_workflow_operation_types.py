"""M1-01 -- the workflow operation types are declared read-only.

The three workflow commands have been failing since the trusted
operation registry was introduced. The registry decides what an
operation type is *allowed* to do; an operation type nobody declared
defaults to ``WRITE``, and the mode contract then refuses it in a
read-only mode::

    the operation 'workflow.audit' declares the side effect 'write',
    which the 'read_only' mode does not permit (permitted: pure,
    read); refusing to run the body (REV-009-F001)

That happened because the operation type was a bare string literal at
two places that had to agree -- the call site and the registry -- and
nothing checked that they did. ``workflow.audit``, ``workflow.launch``
and ``workflow.reliability`` were never added to the registry, so
``memassure workflow audit`` has exited 3 since REV-007, and the two
skills whose first step is one of those commands could not run.

The fix has two halves, and the tests below cover both:

* the three workflow operation types are declared read-only, so the
  commands run;
* the operation type is a *named constant* shared by the call site and
  the registry, so the two cannot drift apart again.

The tests follow the usual three-part shape: the malicious case, an
equivalent-but-different encoding of it, and the legitimate case that
must keep working. A fix that refuses everything is not a fix.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from memassure.core.contracts.provider import CheckResult

from memassure.core.application import UseCaseContext
from memassure.core.application.runtime import ApplicationRuntime
from memassure.core.application.workflow import (
    audit_workflow,
    launch_workflow,
    reliability_workflow,
)
from memassure.core.authorization import AuthorizationService, AuthorizationStore
from memassure.core.contracts.event_store import JsonlEventStore
from memassure.core.contracts.provider import ProviderCapabilities
from memassure.core.contracts.operation_types import (
    KNOWN_OPERATION_TYPES,
    WORKFLOW_AUDIT,
    WORKFLOW_LAUNCH,
    WORKFLOW_RELIABILITY,
)
from memassure.core.evidence import EvidenceStore
from memassure.core.execution import Executor
from memassure.core.execution.operations import default_operation_registry

REPO_ROOT = Path(__file__).resolve().parents[2]


# ═══════════════════════════════════════════════════════════════════════
# The malicious case: an undeclared operation type is refused
# ═══════════════════════════════════════════════════════════════════════


def test_m101_an_undeclared_operation_type_is_treated_as_a_write():
    """The registry's safe default must stay: unknown means write.

    This is the behaviour that turned a missing declaration into a
    refusal. It is also what makes the declarations matter, so it must
    not be weakened while fixing them.
    """
    registry = default_operation_registry()

    assert registry.side_effect("workflow.not_declared").value == "write"
    assert registry.side_effect("something.entirely.new").value == "write"


def test_m101_the_workflow_operation_types_are_declared_read_only():
    """The three workflow operation types must be read-only.

    A workflow only calls other use cases and aggregates their results;
    it writes nothing of its own.
    """
    registry = default_operation_registry()

    for operation_type in (WORKFLOW_AUDIT, WORKFLOW_LAUNCH, WORKFLOW_RELIABILITY):
        assert registry.side_effect(operation_type).value == "read", (
            f"{operation_type!r} must be declared read-only; without it the "
            "workflow command is refused by the mode contract"
        )


class _FakeProvider:
    """A provider stub: healthy, but with no backup capability.

    The workflows only need to *report*; a stub that answers health and
    lists no banks keeps the test about the workflow's operation type
    rather than about a live deployment.
    """

    provider_id = "fake"

    class _Capabilities:
        banks = True
        isolated_namespaces = True
        synthetic_e2e = True
        backup = False
        isolated_restore = False
        diagnostics = False

    capabilities = _Capabilities()

    def health(self, *, check_llm: bool = False):
        from memassure.core.contracts.provider import ProviderHealth

        return ProviderHealth(result=CheckResult.PASS, detail="fake")

    def identity(self):
        return {"provider_id": "fake", "status": "healthy"}

    def configuration(self):
        return {}

    def list_banks(self):
        return []

    def isolation_proof(self, resource_id: str):
        from memassure.core.contracts.isolation import IsolationProof

        return IsolationProof.not_verifiable(
            provider_id=self.provider_id,
            resource_id=resource_id,
            detail="the fake provider proves nothing",
        )

    def diagnose(self):
        from memassure.core.contracts.provider import ProviderHealth

        return ProviderHealth(result=CheckResult.PASS, detail="fake")


class _OperationsStub:
    """Provider-operations stub.

    The read-only workflows only inspect; the stub answers the one
    operation that appears on an error path (``diagnose_status``) and
    is otherwise never reached. Keeping it here lets the test exercise
    the real workflow code paths without a live deployment.
    """

    def diagnose_status(self, status_code: int, body_text: str):
        return None

    def create_backup(self, **kwargs):
        raise AssertionError("a read-only workflow must not create a backup")

    def test_restore(self, **kwargs):
        raise AssertionError("a read-only workflow must not test a restore")

    def apply_deployment(self, mode: str):
        raise AssertionError("a read-only workflow must not apply a deployment")

    def plan_deployment(self, mode: str):
        # Read-only planning, so this returns a description rather than
        # changing anything. ``build_deployment_plan`` reads attributes,
        # hence the SimpleNamespace.
        from types import SimpleNamespace

        return SimpleNamespace(
            project_name="memassure-stub",
            compose_file="docker-compose.stub.yml",
            services=[],
            ports={},
            image="memassure-stub:latest",
            mode=mode,
            error=None,
        )


def _context(tmp_path) -> UseCaseContext:
    """A read-only-capable context with a stub provider.

    No grant is issued: the workflows must not need one, because they
    only run read-only operations. If a workflow starts requiring a
    grant, the failure below says so by refusing -- which is what we
    want to see in this test.
    """
    store = EvidenceStore(Path(tmp_path))
    authorization = AuthorizationService()
    runtime = ApplicationRuntime(
        provider_factory=_FakeProvider,
        operations_factory=_OperationsStub,
        authorization=authorization,
        deployment_mode=__import__(
            "memassure.core.execution.deployment_mode",
            fromlist=["DeploymentMode"],
        ).DeploymentMode.BASIC,
    )
    from memassure.core.application.provider import provider_implementations
    from memassure.core.application.backup import backup_implementations
    from memassure.core.application.deployment import deployment_implementations
    from memassure.core.application.workflow import workflow_implementations

    implementations = provider_implementations()
    implementations.update(backup_implementations())
    implementations.update(deployment_implementations())
    implementations.update(workflow_implementations())
    executor = Executor(
        authorization=authorization,
        evidence=store,
        implementation_registry=OperationImplementationRegistry(implementations),
        implementation_runtime=runtime,
    )
    return UseCaseContext(executor=executor, runtime=runtime)


def test_m101_every_workflow_runs_in_a_read_only_mode(tmp_path):
    """The three workflows must not be refused.

    Before M1-01 each of these was refused with exit code 3 and left
    an audit record saying so -- which is the correct behaviour for a
    write operation, and exactly the wrong behaviour for a workflow.
    """
    context = _context(tmp_path)

    for name, call in (
        ("audit", audit_workflow),
        ("launch", launch_workflow),
        ("reliability", reliability_workflow),
    ):
        result = call(context).to_dict()

        assert result["refused"] is False, (
            f"the {name} workflow must not be refused; it was refused with: "
            f"{result['error']}"
        )
        assert "mode contract" not in (result["error"] or ""), (
            f"the {name} workflow must not hit the mode contract; error: "
            f"{result['error']}"
        )


# ═══════════════════════════════════════════════════════════════════════
# The equivalent-but-different encoding
# ═══════════════════════════════════════════════════════════════════════


def test_m101_the_workflow_operation_types_are_named_constants():
    """The call site and the registry must share one name.

    This is the structural half of the fix. The names live in
    ``memassure.core.contracts.operation_types`` because that is the
    one layer both the application layer (which calls ``executor.run``)
    and the execution layer (which holds the registry) may depend on.
    """
    from memassure.core.application import workflow as workflow_module

    assert workflow_module.WORKFLOW_AUDIT == "workflow.audit"
    assert workflow_module.WORKFLOW_LAUNCH == "workflow.launch"
    assert workflow_module.WORKFLOW_RELIABILITY == "workflow.reliability"

    registry = default_operation_registry()
    assert registry.side_effect(WORKFLOW_AUDIT).value == "read"
    assert registry.side_effect(WORKFLOW_LAUNCH).value == "read"
    assert registry.side_effect(WORKFLOW_RELIABILITY).value == "read"


def test_m101_no_call_site_invents_an_operation_type():
    """No call site may spell an operation type as a literal.

    A use case that names an operation type outside the known set is a
    use case the registry will treat as a write -- the M1-01 failure
    mode, waiting to happen again. This is the structural guard: it
    fires at review time rather than when somebody runs the command.
    """
    import ast

    import memassure.core.contracts.operation_types as operation_types

    application = REPO_ROOT / "core/src/memassure/core/application"
    literals = []
    names = set()

    for path in sorted(application.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        # The parameter names in scope, so a *forwarded* argument (the
        # workflow aggregator passes its own ``operation_type`` through)
        # is not mistaken for an invented name.
        parameters = {
            arg.arg
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            for arg in node.args.args + node.args.kwonlyargs
        }
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            # Only the executor's own call names an operation type.
            func = node.func
            is_executor_run = (
                isinstance(func, ast.Attribute) and func.attr == "run"
            ) or (isinstance(func, ast.Name) and func.id == "run")
            if not is_executor_run:
                continue
            for keyword in node.keywords:
                if keyword.arg != "operation_type":
                    continue
                target = keyword.value
                if isinstance(target, ast.Constant) and isinstance(target.value, str):
                    literals.append(f"{path.name}: {target.value!r}")
                elif isinstance(target, ast.Name) and target.id not in parameters:
                    names.add(target.id)

    assert not literals, (
        "the application layer spells operation types as literals; each one "
        "must come from memassure.core.contracts.operation_types so the "
        "call site and the registry cannot drift apart: " + "; ".join(literals)
    )

    for name in sorted(names):
        assert hasattr(operation_types, name), (
            f"the application layer names the operation type {name!r}, which "
            "is not a constant in "
            "memassure.core.contracts.operation_types"
        )
        value = getattr(operation_types, name)
        assert value in KNOWN_OPERATION_TYPES, (
            f"{name!r} resolves to {value!r}, which is not a known operation type"
        )


def test_m101_the_known_operation_types_cover_every_declared_one():
    """The known set and the registry must not drift either."""
    from memassure.core.execution.operations import (
        DEFAULT_PURE_OPERATIONS,
        DEFAULT_READ_ONLY_OPERATIONS,
    )

    declared = DEFAULT_READ_ONLY_OPERATIONS | DEFAULT_PURE_OPERATIONS
    assert declared <= KNOWN_OPERATION_TYPES, (
        "the registry declares operation types that are not in the known set: "
        f"{sorted(declared - KNOWN_OPERATION_TYPES)}"
    )


def test_m101_readonly_operations_are_declared_in_the_registry():
    """The guard that would have caught M1-01: a read-only run must be
    a declared read-only/pure operation.

    M1-01 failure mode: ``workflow.audit/launch/reliability`` ran in
    ``ExecutionMode.READ_ONLY`` but were not declared, so the registry
    classified them as ``WRITE`` and the mode contract refused the
    whole command. Nothing in the test suite declared that invariant,
    so the break shipped.

    Scope note: this intentionally does *not* require every operation
    the application layer runs to be read-only. Use cases like
    ``backup.create`` legitimately run in apply mode. The invariant is
    about *mode*, not about *subject*: anything executed in READ_ONLY
    mode must be trusted to change nothing.
    """
    import ast

    import memassure.core.contracts.operation_types as operation_types
    from memassure.core.execution.operations import (
        DEFAULT_PURE_OPERATIONS,
        DEFAULT_READ_ONLY_OPERATIONS,
    )

    declared = DEFAULT_READ_ONLY_OPERATIONS | DEFAULT_PURE_OPERATIONS

    # Module-level constants in operation_types.py, e.g. WORKFLOW_AUDIT
    # -> "workflow.audit". Lets the AST resolve Name references. Parsed
    # with ast rather than regex so no escaping traps here.
    constants: dict[str, str] = {}
    ot_tree = ast.parse(Path(operation_types.__file__).read_text(encoding="utf-8"))
    for node in ot_tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if (
                isinstance(target, ast.Name)
                and target.id.isupper()
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            ):
                constants[target.id] = node.value.value

    application = REPO_ROOT / "core/src/memassure/core/application"
    offenders: list[str] = []
    scanned = 0
    for path in sorted(application.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

        # Function parameters: bound at the call site, so a static read
        # cannot see the value. ``_aggregate`` takes the workflow id as
        # a parameter and callers pass the module constants. Skipping
        # parameters -- rather than flagging them -- keeps the guard
        # about *undeclared constants*, not about indirection.
        parameters: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                a = node.args
                parameters.update(
                    [x.arg for x in a.args]
                    + [x.arg for x in a.kwonlyargs]
                    + ([a.vararg.arg] if a.vararg else [])
                    + ([a.kwarg.arg] if a.kwarg else [])
                )

        def resolve(
            node: ast.AST, _parameters: frozenset[str] = frozenset(parameters)
        ) -> str | None:
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                return node.value
            if isinstance(node, ast.Name):
                if node.id in constants:
                    return constants[node.id]
                if node.id in _parameters:
                    return None  # bound at a call site
            return None

        def is_read_only_mode(node: ast.AST) -> bool:
            return (isinstance(node, ast.Attribute) and node.attr == "READ_ONLY") or (
                isinstance(node, ast.Constant) and node.value == "read_only"
            )

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not (isinstance(func, ast.Attribute) and func.attr == "run"):
                continue
            kwargs = {kw.arg: kw.value for kw in node.keywords if kw.arg}
            if "operation_type" not in kwargs:
                continue
            if "mode" in kwargs and not is_read_only_mode(kwargs["mode"]):
                continue  # apply mode: writes are expected
            raw = kwargs["operation_type"]
            if isinstance(raw, ast.Name) and raw.id in parameters:
                continue  # bound at a call site; caller passes a constant
            op = resolve(raw)
            if op is None:
                offenders.append(f"{path.name}:{node.lineno} (unresolvable)")
                continue
            scanned += 1
            if op not in declared:
                offenders.append(f"{path.name}:{node.lineno} {op}")

    assert not offenders, (
        "these READ_ONLY runs use operation types the trusted registry "
        "does not declare as read-only/pure; an undeclared type is "
        "treated as WRITE and the mode contract refuses the whole "
        "command (M1-01): " + "; ".join(offenders)
    )

    # The indirection blind spot: ``_aggregate`` takes the workflow id
    # as a *parameter*, so the scan above skips it. A caller can then
    # pass an undeclared id and the guard stays green while the
    # command is refused. Close that by checking the workflow entry
    # points pass a declared id to their aggregator.
    workflow_module = REPO_ROOT / "core/src/memassure/core/application/workflow.py"
    workflow_tree = ast.parse(workflow_module.read_text(encoding="utf-8"))
    entry_points = {"audit_workflow", "launch_workflow", "reliability_workflow"}
    unresolved: list[str] = []
    for node in ast.walk(workflow_tree):
        if not isinstance(node, ast.FunctionDef) or node.name not in entry_points:
            continue
        for call in ast.walk(node):
            if not isinstance(call, ast.Call):
                continue
            callee = call.func.id if isinstance(call.func, ast.Name) else ""
            if "aggregate" not in callee:
                continue
            kwargs = {kw.arg: kw.value for kw in call.keywords if kw.arg}
            raw = kwargs.get("operation_type")
            if raw is None:
                unresolved.append(f"{node.name} (no operation_type)")
                continue
            if isinstance(raw, ast.Name) and raw.id in constants:
                op = constants[raw.id]
            elif isinstance(raw, ast.Constant) and isinstance(raw.value, str):
                op = raw.value
            else:
                unresolved.append(f"{node.name} (unresolvable)")
                continue
            if op not in declared:
                unresolved.append(f"{node.name} -> {op} (not declared)")

    assert not unresolved, (
        "a workflow entry point passes an operation id the registry does "
        "not declare as read-only/pure; the workflow would run in "
        "READ_ONLY mode and be refused as a write (M1-01): " + "; ".join(unresolved)
    )
    assert scanned > 0, "the guard scanned no READ_ONLY runs -- it is vacuous"
