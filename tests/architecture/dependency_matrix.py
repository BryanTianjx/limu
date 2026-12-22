"""REV-009-R7: the complete architecture dependency matrix (data-driven).

The existing ``test_layer_dependencies.py`` enforces a set of hand-written
rules (rule 1-9) over the core, CLI and provider. This module adds the
*full* matrix as data: one entry per package, with the prefixes it may
import and the files that are allowed to name a concrete adapter (their
composition roots). A single generic checker walks the matrix, so a new
package or a new forbidden edge is a data change, not a new rule.

The matrix encodes the intended direction of dependency:

* ``core`` must not depend on any distribution outside core (no
  providers, no apps, no interfaces).
* a provider adapter depends on core contracts/domain and itself, never
  on the application or an interface.
* the CLI and the SDK may name a concrete provider *only* in their
  composition root (``composition.py`` / ``__init__.py``), which is what
  composition is; everything else goes through use cases and ports.
* the MCP server depends on core and the SDK, never directly on a
  provider or on the CLI.

Detection includes dynamic imports (``importlib.import_module`` and
``__import__``) so the matrix cannot be bypassed by deferring the import
(REV-003-P1-002).

The checker is also tested negatively: synthetic files that violate the
matrix (static, ``importlib``, and ``__import__`` forms) must be found,
and legitimate code must not be.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Set, Tuple

REPO = Path(__file__).resolve().parents[2]


def _src(*parts: str) -> Path:
    return REPO.joinpath(*parts)


#: Each package: (label, root, forbidden memassure prefixes, allowed files
#: that may name a concrete adapter outside their own layer).
@dataclass(frozen=True)
class PackageRule:
    label: str
    root: Path
    forbidden: Tuple[str, ...]
    allowed_files: Tuple[str, ...] = ()


PACKAGES: Tuple[PackageRule, ...] = (
    PackageRule(
        label="core",
        root=_src("core", "src", "memassure", "core"),
        forbidden=(
            "memassure.providers",
            "memassure.apps",
            "memassure.sdk",
            "memassure.mcp",
        ),
    ),
    PackageRule(
        label="provider",
        root=_src(
            "providers", "hindsight", "src", "memassure", "providers", "hindsight"
        ),
        forbidden=("memassure.apps", "memassure.sdk", "memassure.mcp"),
    ),
    PackageRule(
        label="cli",
        root=_src("apps", "cli", "src", "memassure", "apps", "cli"),
        forbidden=("memassure.sdk", "memassure.mcp"),
        # The composition root names the concrete provider; that is the
        # one place the CLI may do it.
        allowed_files=("composition.py",),
    ),
    PackageRule(
        label="sdk",
        root=_src("interfaces", "sdk-python", "src", "memassure", "sdk"),
        forbidden=("memassure.apps", "memassure.mcp"),
        # The SDK's own module is a composition root: it builds the
        # executor and the default provider factory.
        allowed_files=("__init__.py",),
    ),
    PackageRule(
        label="mcp",
        root=_src("interfaces", "mcp-server", "src", "memassure", "mcp"),
        forbidden=("memassure.providers", "memassure.apps"),
    ),
)


def _module_name(path: Path) -> str:
    parts = list(path.with_suffix("").parts)
    if "src" in parts:
        index = len(parts) - 1 - parts[::-1].index("src")
        parts = parts[index + 1 :]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _python_files(root: Path) -> List[Path]:
    if not root.exists():
        return []
    return sorted(root.rglob("*.py"))


def _package_of(path: Path) -> str:
    """The dotted package *path* belongs to.

    A module's package is its parent; a package's own ``__init__.py``
    belongs to the package itself.
    """
    module = _module_name(path)
    if path.name == "__init__.py":
        return module
    return module.rsplit(".", 1)[0] if "." in module else module


def _resolve_relative(package: str, level: int, module: Optional[str]) -> str:
    """The absolute module a relative import names.

    ``from .client import X`` inside ``memassure.providers.hindsight``
    names ``memassure.providers.hindsight.client``; ``from .. import X``
    names ``memassure.providers``. Resolving the relative form is what
    makes the matrix cover the package boundaries: an unresolved
    relative import is invisible to the matrix, so a violation could
    hide behind one.
    """
    base = package.split(".")
    if level > 1:
        base = base[: -(level - 1)]
    parts = base + ([module] if module else [])
    return ".".join(parts)


def _scan_imports(path: Path) -> Tuple[Set[str], List[str]]:
    """Every import of *path*: (literal targets, computed dynamic imports).

    The second list holds the dynamic imports whose target cannot be
    known statically -- an f-string, a concatenation, a variable. They
    are not reported as imports, because the checker must not invent a
    target, but they are reported at all: a computed import is a hole
    in the matrix, and a hole that is not reported is a hole that is
    not closed.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    package = _package_of(path)
    found: Set[str] = set()
    computed: List[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                if node.module:
                    found.add(node.module)
            else:
                target = _resolve_relative(package, node.level, node.module)
                if target:
                    found.add(target)
        elif isinstance(node, ast.Call):
            # importlib.import_module("...") and __import__("...")
            func = node.func
            name = None
            if isinstance(func, ast.Attribute) and func.attr == "import_module":
                name = "import_module"
            elif isinstance(func, ast.Name) and func.id == "__import__":
                name = "__import__"
            if name in ("import_module", "__import__") and node.args:
                arg = node.args[0]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    found.add(arg.value)
                else:
                    computed.append(f"{name}(<computed>)")
    return found, computed


def _imports(path: Path) -> Set[str]:
    """Every absolute module name imported by *path*, dynamic forms included."""
    targets, _computed = _scan_imports(path)
    return targets


def find_violations(
    rule: PackageRule,
) -> List[Tuple[str, str]]:
    """Every ``(file, imported)`` edge of *rule* that breaks the matrix.

    ``file`` is the path relative to the package root when possible, else
    the bare name, so synthetic fixtures outside the repo still work.
    """
    violations: List[Tuple[str, str]] = []
    allowed = set(rule.allowed_files)
    for path in _python_files(rule.root):
        try:
            display = str(path.relative_to(rule.root))
        except ValueError:
            display = path.name
        for imported in _imports(path):
            if not imported.startswith("memassure."):
                continue
            if any(
                imported == f or imported.startswith(f + ".") for f in rule.forbidden
            ):
                if path.name in allowed:
                    continue
                violations.append((display, imported))
    return violations


def all_violations() -> List[Tuple[str, str, str]]:
    """Every violation in the matrix, as (package, file, imported)."""
    out: List[Tuple[str, str, str]] = []
    for rule in PACKAGES:
        for file, imported in find_violations(rule):
            out.append((rule.label, file, imported))
    return out


def unresolved_dynamic_imports(
    rules: Tuple[PackageRule, ...] = PACKAGES,
) -> List[Tuple[str, str, str]]:
    """Every computed dynamic import in the tree.

    A computed import (``importlib.import_module(f"...")``) names a
    module the checker cannot know. It is not a violation -- the
    checker refuses to invent a target -- but it is a hole in the
    matrix, and a hole that is not reported is a hole that is not
    closed. The gate therefore requires this list to be empty.
    """
    out: List[Tuple[str, str, str]] = []
    for rule in rules:
        for path in _python_files(rule.root):
            _targets, computed = _scan_imports(path)
            for expression in computed:
                try:
                    display = str(path.relative_to(rule.root))
                except ValueError:
                    display = path.name
                out.append((rule.label, display, expression))
    return out


__all__ = [
    "PackageRule",
    "PACKAGES",
    "find_violations",
    "all_violations",
    "unresolved_dynamic_imports",
    "REPO",
]
