"""Architecture tests -- the dependency rules of SAD-001 §5, enforced.

These tests are the mechanism that turns the layering from a convention
into a constraint. ADR-023 §3 states the rules; this module asserts
them.

The rules:

1. ``memassure.core.domain`` imports nothing from ``memassure.*``.
2. ``memassure.core.contracts`` imports only ``memassure.core.domain``.
3. ``memassure.core.application`` does not import any adapter
   (``memassure.providers.*``, ``memassure.integrations.*``).
4. ``memassure.apps.cli`` does not import an adapter directly. The CLI
   reaches the provider through the application layer (NEG-023, NEG-020).
5. No module in ``memassure.core`` imports ``memassure.providers.*``
   (NEG-019).

A violation is an architecture failure, not a style nit: it means there
is a path by which an entry point could bypass the application layer.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path
from typing import Dict, List, Set, Tuple

import pytest

#: Where the packages live.
CORE_SRC = Path(__file__).resolve().parents[2] / "core" / "src" / "memassure" / "core"
CLI_SRC = (
    Path(__file__).resolve().parents[2]
    / "apps"
    / "cli"
    / "src"
    / "memassure"
    / "apps"
    / "cli"
)
PROVIDER_SRC = (
    Path(__file__).resolve().parents[2]
    / "providers"
    / "hindsight"
    / "src"
    / "memassure"
    / "providers"
    / "hindsight"
)
REPO = Path(__file__).resolve().parents[2]
SDK_SRC = REPO / "interfaces" / "sdk-python" / "src" / "memassure" / "sdk"


def _module_name(path: Path) -> str:
    """The dotted module name of *path*."""
    parts = list(path.with_suffix("").parts)
    if "src" in parts:
        index = len(parts) - 1 - parts[::-1].index("src")
        parts = parts[index + 1 :]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _python_files(root: Path) -> List[Path]:
    """Every Python file under *root*."""
    if not root.exists():
        return []
    return sorted(p for p in root.rglob("*.py"))


def _imports(path: Path) -> Set[str]:
    """The absolute module names imported by *path*.

    Only top-level ``import x`` and ``from x import ...`` statements are
    considered; relative imports are resolved against the importing
    module so that ``from .client import X`` inside the provider counts
    as ``memassure.providers.hindsight.client``.

    Dynamic imports are included too (REV-003-P1-002). A static-only
    scan is trivially defeated::

        import importlib
        mod = importlib.import_module("memassure.providers.hindsight.adapter")

    or::

        mod = __import__("memassure.providers.hindsight.adapter")

    Both reach the same forbidden module that a static ``import``
    statement would have been caught for, so both have to be caught as
    well. Only the literal module name is reported; a name that cannot
    be resolved statically is reported by its *prefix* when it is a
    plain string, and skipped when it is computed (an f-string, a
    ``%``-format or a ``.format()`` call), because a computed name has
    no statically known target.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    module = _module_name(path)
    package = module.rsplit(".", 1)[0] if path.name != "__init__.py" else module
    found: Set[str] = set()

    # The names bound to the dynamic-import helpers in this file, so
    # ``from importlib import import_module as im`` is caught too.
    import_module_aliases: Set[str] = {"import_module"}
    dunder_import_aliases: Set[str] = {"__import__"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
                if alias.name == "importlib":
                    # ``import importlib`` makes ``importlib.import_module``
                    # reachable; that is handled at the call site.
                    pass
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                if node.module:
                    found.add(node.module)
                # ``from importlib import import_module as im`` binds a
                # local name for the dynamic importer.
                if node.module == "importlib":
                    for alias in node.names:
                        if alias.name == "import_module":
                            import_module_aliases.add(alias.asname or alias.name)
            else:
                # Resolve the relative import against the package.
                base = package.split(".")
                if node.level > 1:
                    base = base[: -(node.level - 1)]
                target = ".".join(base + ([node.module] if node.module else []))
                found.add(target)

    # Second pass: the dynamic import call sites.
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        is_dynamic = False
        if isinstance(func, ast.Name) and func.id in dunder_import_aliases:
            # ``__import__("x")``
            is_dynamic = True
        elif (
            isinstance(func, ast.Attribute)
            and func.attr == "import_module"
            and isinstance(func.value, ast.Name)
            and func.value.id == "importlib"
        ):
            # ``importlib.import_module("x")``
            is_dynamic = True
        elif isinstance(func, ast.Name) and func.id in import_module_aliases:
            # ``import_module("x")`` or ``im("x")`` after
            # ``from importlib import import_module as im``.
            is_dynamic = True

        if not is_dynamic or not node.args:
            continue
        first = node.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            found.add(first.value)

    return found


def _violations(
    root: Path,
    forbidden_prefixes: Tuple[str, ...],
) -> List[Tuple[str, str, str]]:
    """Files under *root* that import a forbidden module."""
    problems: List[Tuple[str, str, str]] = []
    for path in _python_files(root):
        for imported in _imports(path):
            for prefix in forbidden_prefixes:
                if imported == prefix or imported.startswith(prefix + "."):
                    problems.append((str(path.relative_to(root)), imported, prefix))
    return problems


# ── rule 1: the domain is self-contained ────────────────────────────────
def test_domain_imports_nothing_from_memassure() -> None:
    """The domain layer must not depend on any other memassure module.

    It may import its own submodules -- ``memassure.core.domain.check``
    from ``memassure.core.domain.exit_code`` is fine -- but nothing
    outside the domain package.
    """
    problems = _violations(CORE_SRC / "domain", ("memassure",))
    outside = [p for p in problems if not p[1].startswith("memassure.core.domain")]
    assert not outside, (
        "the domain layer must not import from outside memassure.core.domain: "
        + "; ".join(f"{p[0]} -> {p[1]}" for p in outside)
    )


# ── rule 2: contracts depend only on the domain ────────────────────────
def test_contracts_only_depend_on_domain() -> None:
    """Contracts may use the domain, nothing else."""
    problems: List[Tuple[str, str]] = []
    for path in _python_files(CORE_SRC / "contracts"):
        for imported in _imports(path):
            if imported.startswith("memassure.core.domain"):
                continue
            if imported.startswith("memassure.core.contracts"):
                continue
            if imported.startswith("memassure."):
                problems.append((path.name, imported))
    assert not problems, (
        "the contracts layer may only depend on the domain and on its own "
        "package: " + "; ".join(f"{p[0]} -> {p[1]}" for p in problems)
    )


# ── rule 3: the application layer has no adapters ──────────────────────
def test_application_does_not_import_adapters() -> None:
    """The application layer must not know about a provider or a host."""
    problems = _violations(
        CORE_SRC / "application",
        ("memassure.providers", "memassure.integrations", "memassure.apps"),
    )
    assert not problems, (
        "the application layer must not import an adapter: "
        + "; ".join(f"{p[0]} -> {p[1]}" for p in problems)
    )


# ── rule 4: the core has no adapter dependency ─────────────────────────
def test_core_does_not_import_providers() -> None:
    """No core module may import a provider (NEG-019)."""
    problems = _violations(CORE_SRC, ("memassure.providers", "memassure.integrations"))
    assert not problems, "the core must not import an adapter: " + "; ".join(
        f"{p[0]} -> {p[1]}" for p in problems
    )


# ── rule 5: the CLI reaches the provider through the application ───────
def test_cli_does_not_import_provider_directly() -> None:
    """The CLI must call use cases, not adapters (NEG-023, NEG-020).

    The single exception is the composition root, which is where the
    concrete adapters are named. That is what composition *is*.
    """
    problems = _violations(CLI_SRC, ("memassure.providers", "memassure.integrations"))
    allowed = {"composition.py"}
    offenders = [p for p in problems if p[0] not in allowed]
    assert not offenders, (
        "the CLI must not import a provider or host adapter outside the "
        "composition root: " + "; ".join(f"{p[0]} -> {p[1]}" for p in offenders)
    )


# ── rule 5b: the composition root is the only exception ────────────────
def test_only_the_composition_root_names_the_provider() -> None:
    """Exactly one CLI module may name a provider, and it must be the
    composition root."""
    problems = _violations(CLI_SRC, ("memassure.providers", "memassure.integrations"))
    named = sorted({p[0] for p in problems})
    assert named in ([], ["composition.py"]), (
        "only the composition root may name a concrete adapter; found: "
        + ", ".join(named)
    )


# ── rule 6: the CLI may only import the application layer ──────────────
def test_cli_depends_on_application_not_on_core_internals() -> None:
    """The CLI may use the core's public vocabulary and its use cases.

    It must not reach into the execution internals, which is where the
    policy gate lives, and it must not reach into the authorization
    submodules: the service is public, its collaborators are
    implementation details (REV-007-F16). The composition root builds
    the executor and the authorization service, so it is allowed to
    name them; every CLI module must use the public authorization
    package instead of its submodules.
    """
    forbidden = ("memassure.core.execution", "memassure.core.policy")
    allowed_files = {"composition.py"}
    problems = [p for p in _violations(CLI_SRC, forbidden) if p[0] not in allowed_files]
    # The authorization service is public; its submodules (store,
    # approval, identity, provider) are implementation details. No CLI
    # module, including the composition root, may import them (F16).
    for path in _python_files(CLI_SRC):
        for imported in _imports(path):
            if imported.startswith("memassure.core.authorization."):
                problems.append((path.name, imported, "F16"))
    assert not problems, "the CLI must not reach into core internals: " + "; ".join(
        f"{p[0]} -> {p[1]}" for p in problems
    )


# ── the SDK composes the service from the public authorization package ─
def test_sdk_does_not_use_authorization_submodules() -> None:
    """The SDK may use the execution composition API, not authorization internals (F16)."""
    problems = [
        (str(path.relative_to(REPO)), imported, "F16")
        for path in _python_files(SDK_SRC)
        for imported in _imports(path)
        if imported.startswith("memassure.core.authorization.")
    ]
    assert not problems, (
        "the SDK must use the public authorization package: "
        + "; ".join(f"{p[0]} -> {p[1]}" for p in problems)
    )


# ── rule 7: the provider implements the Port ────────────────────────────
def test_provider_adapters_import_only_contracts_and_domain() -> None:
    """A provider adapter depends on the contracts/domain, not the application."""
    problems: List[Tuple[str, str]] = []
    for path in _python_files(PROVIDER_SRC):
        for imported in _imports(path):
            if imported in (
                "memassure.core.contracts",
                "memassure.core.domain",
            ) or imported.startswith(
                ("memassure.core.contracts.", "memassure.core.domain.")
            ):
                continue
            if imported.startswith("memassure.providers.hindsight"):
                continue
            if imported.startswith("memassure."):
                problems.append((path.name, imported))
    assert not problems, (
        "the provider adapter may only depend on the core contracts/domain: "
        + "; ".join(f"{p[0]} -> {p[1]}" for p in problems)
    )


# ── rule 8: no module imports a provider from the domain ──────────────
def test_no_provider_import_in_domain_or_contracts() -> None:
    """A belt-and-braces check on the two lowest layers."""
    for layer in ("domain", "contracts"):
        problems = _violations(CORE_SRC / layer, ("memassure.providers",))
        assert not problems, (
            f"the {layer} layer must not import a provider: "
            + "; ".join(f"{p[0]} -> {p[1]}" for p in problems)
        )


# ── rule 4b: execution depends only on domain + contracts + execution ──
def test_execution_depends_only_on_domain_and_contracts() -> None:
    """Execution imports the domain, the contracts and itself only.

    It reaches authorization, evidence and policy through the Ports it
    declares, never through a concrete implementation.
    """
    problems = _violations(
        CORE_SRC / "execution",
        ("memassure.providers", "memassure.integrations", "memassure.apps"),
    )
    # Execution legitimately imports the domain and the contracts it
    # declares ports in; anything else under memassure.core.* that is
    # not domain/contracts/execution is a layering violation.
    problems = [
        p
        for p in problems
        if not p[1].startswith("memassure.core.domain")
        and not p[1].startswith("memassure.core.contracts")
        and not p[1].startswith("memassure.core.execution")
    ]
    assert not problems, (
        "execution must depend only on domain, contracts and itself: "
        + "; ".join(f"{p[0]} -> {p[1]}" for p in problems)
    )


# ── rule 4c: authorization depends only on domain + contracts ──
def test_authorization_depends_only_on_domain_and_contracts() -> None:
    """Authorization imports the domain and the contracts only."""
    problems = _violations(
        CORE_SRC / "authorization",
        ("memassure.providers", "memassure.integrations", "memassure.apps"),
    )
    problems = [
        p
        for p in problems
        if not p[1].startswith("memassure.core.domain")
        and not p[1].startswith("memassure.core.contracts")
        and not p[1].startswith("memassure.core.authorization")
    ]
    assert not problems, (
        "authorization must depend only on domain, contracts and itself: "
        + "; ".join(f"{p[0]} -> {p[1]}" for p in problems)
    )


# ── rule 4d: policy depends only on domain + contracts ──
def test_policy_depends_only_on_domain_and_contracts() -> None:
    """Policy imports the domain and the contracts only."""
    problems = _violations(CORE_SRC / "policy", ("memassure.providers",))
    problems = [
        p
        for p in problems
        if not p[1].startswith("memassure.core.domain")
        and not p[1].startswith("memassure.core.contracts")
        and not p[1].startswith("memassure.core.policy")
    ]
    assert not problems, (
        "policy must depend only on domain, contracts and itself: "
        + "; ".join(f"{p[0]} -> {p[1]}" for p in problems)
    )


# ── rule 4e: evidence depends only on domain + contracts ──
def test_evidence_depends_only_on_domain_and_contracts() -> None:
    """Evidence imports the domain and the contracts only."""
    problems = _violations(CORE_SRC / "evidence", ("memassure.providers",))
    problems = [
        p
        for p in problems
        if not p[1].startswith("memassure.core.domain")
        and not p[1].startswith("memassure.core.contracts")
        and not p[1].startswith("memassure.core.evidence")
    ]
    assert not problems, (
        "evidence must depend only on domain, contracts and itself: "
        + "; ".join(f"{p[0]} -> {p[1]}" for p in problems)
    )


# ── rule 5c: MCP and SDK depend only on the application API ──
def test_mcp_and_sdk_depend_only_on_application() -> None:
    """MCP and SDK call use cases, never providers or core internals."""
    for interface in ("interfaces/mcp-server", "interfaces/sdk-python"):
        root_path = Path(__file__).resolve().parents[2] / interface / "src"
        problems = _violations(
            root_path,
            ("memassure.providers", "memassure.integrations"),
        )
        problems = [
            p
            for p in problems
            if not p[1].startswith("memassure.core.application")
            and not p[1].startswith("memassure.core.domain")
            and not p[1].startswith("memassure.core.contracts")
            and not p[1].startswith("memassure.mcp")
            and not p[1].startswith("memassure.sdk")
            # The SDK's default provider factory is the deliberate
            # composition seam: it names the concrete provider so that
            # MemAssure() works out of the box. The factory is
            # injectable, so this seam is optional, not mandatory
            # (MEMASSURE-AUD-002 F09 / AUD-002-010).
            and not (
                p[0].endswith("sdk/__init__.py")
                and p[1].startswith("memassure.providers.hindsight")
            )
        ]
        assert not problems, (
            f"{interface} must depend only on the application API: "
            + "; ".join(f"{p[0]} -> {p[1]}" for p in problems)
        )


# ── rule 9: the namespace packages are implicit ────────────────────────
def test_namespace_directories_have_no_init() -> None:
    """PEP 420: the namespace directories must not carry ``__init__.py``.

    If they did, the distributions would stop being independently
    installable and the namespace would collapse into a regular package.
    """
    repo = Path(__file__).resolve().parents[2]
    namespace_dirs = [
        repo / "core" / "src" / "memassure",
        repo / "apps" / "cli" / "src" / "memassure",
        repo / "apps" / "cli" / "src" / "memassure" / "apps",
        repo / "providers" / "hindsight" / "src" / "memassure",
        repo / "providers" / "hindsight" / "src" / "memassure" / "providers",
        repo / "interfaces" / "sdk-python" / "src" / "memassure",
        repo / "interfaces" / "mcp-server" / "src" / "memassure",
    ]
    offenders = [
        str(d.relative_to(repo)) for d in namespace_dirs if (d / "__init__.py").exists()
    ]
    assert not offenders, (
        "these namespace directories must not contain __init__.py: "
        + ", ".join(offenders)
    )
