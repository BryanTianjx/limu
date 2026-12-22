"""REV-009-R7: the full architecture dependency matrix is enforced.

Positive: every package in :mod:`dependency_matrix` has no forbidden edge,
including dynamic imports (so the matrix cannot be bypassed by deferring
an import).

Negative: the checker itself is tested. A file that violates the matrix
must be found in the static, ``importlib.import_module`` and
``__import__`` forms; legitimate code must not be. Without these, a
"0 violations" result could be a checker that sees nothing.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

import dependency_matrix as dm


def _write(tmp_path: Path, source: str, name: str = "subject.py") -> Path:
    path = tmp_path / name
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


# ── positive: the real tree obeys the matrix ────────────────────────────


def test_matrix_has_no_violations_in_the_real_tree():
    """Every package obeys its allowed edges (0 violations)."""
    violations = dm.all_violations()
    assert not violations, "architecture matrix violations: " + "; ".join(
        f"{pkg}: {file} -> {imported}" for pkg, file, imported in violations
    )


def test_matrix_covers_every_distribution():
    """The matrix is not quietly missing a package."""
    labels = {rule.label for rule in dm.PACKAGES}
    assert labels == {"core", "provider", "cli", "sdk", "mcp"}


def test_each_package_root_exists():
    """A matrix row pointing at a missing root would silently pass."""
    for rule in dm.PACKAGES:
        assert rule.root.exists(), f"{rule.label} root missing: {rule.root}"


# ── negative: the checker finds forbidden edges (three encodings) ───────


def _violations_for(root: Path, forbidden, allowed=()):
    rule = dm.PackageRule(
        label="synthetic",
        root=root,
        forbidden=tuple(forbidden),
        allowed_files=tuple(allowed),
    )
    return dm.find_violations(rule)


def test_negative_matrix_static_import_is_detected(tmp_path):
    """A plain ``from memassure.providers... import`` in core is a violation."""
    root = tmp_path / "core"
    root.mkdir()
    _write(
        root,
        "from memassure.providers.hindsight.adapter import HindsightProvider\n",
        "client.py",
    )
    violations = _violations_for(root, ("memassure.providers",))
    assert violations, "static provider import was not detected"


def test_negative_matrix_importlib_is_detected(tmp_path):
    """``importlib.import_module`` is a static import too (REV-003-P1-002)."""
    root = tmp_path / "core"
    root.mkdir()
    _write(
        root,
        "import importlib\n"
        "mod = importlib.import_module('memassure.providers.hindsight.adapter')\n",
        "client.py",
    )
    violations = _violations_for(root, ("memassure.providers",))
    assert violations, "dynamic importlib import was not detected"


def test_negative_matrix_dunder_import_is_detected(tmp_path):
    """``__import__('memassure.providers...')`` is detected."""
    root = tmp_path / "core"
    root.mkdir()
    _write(
        root,
        "mod = __import__('memassure.providers.hindsight.adapter')\n",
        "client.py",
    )
    violations = _violations_for(root, ("memassure.providers",))
    assert violations, "__import__ was not detected"


def test_negative_matrix_composition_root_exception_is_honoured(tmp_path):
    """The allowed composition root may name a provider; others may not."""
    root = tmp_path / "cli"
    root.mkdir()
    _write(
        root,
        "from memassure.providers.hindsight.adapter import HindsightProvider\n",
        "composition.py",
    )
    assert (
        _violations_for(root, ("memassure.providers",), allowed=("composition.py",))
        == []
    )
    _write(
        root,
        "from memassure.providers.hindsight.adapter import HindsightProvider\n",
        "use_case.py",
    )
    assert _violations_for(
        root, ("memassure.providers",), allowed=("composition.py",)
    ), "a non-composition file imported a provider and was not flagged"


def test_negative_matrix_legitimate_import_is_not_a_violation(tmp_path):
    """core importing core is fine; the matrix is not a blanket ban."""
    root = tmp_path / "core"
    root.mkdir()
    _write(root, "from memassure.core.contracts.store import JsonlEventStore\n", "a.py")
    assert _violations_for(root, ("memassure.providers", "memassure.apps")) == []


# ── the matrix resolves the package boundaries (REV-011) ───────────────
#
# Three ways a violation could hide from the matrix, each closed here:
#
# 1. a *relative* import ("from ..providers... import X") names a
#    module the matrix could not see, because only absolute imports
#    were resolved;
# 2. a *computed* dynamic import ("import_module(f'...')") names a
#    module no static scan can know, so it could not be reported as a
#    violation at all;
# 3. a "TYPE_CHECKING" import is invisible at runtime, but it is
#    still an import, and a forbidden one is still forbidden.


def test_negative_matrix_relative_import_is_detected(tmp_path):
    """A relative import that reaches a forbidden module is a violation.

    The file lives in the package "memassure.core", so
    "from ..providers.hindsight.adapter import X" names
    "memassure.providers.hindsight.adapter".
    """
    root = tmp_path / "src" / "memassure" / "core"
    root.mkdir(parents=True)
    _write(
        root,
        "from ..providers.hindsight.adapter import HindsightProvider\n",
        "contract.py",
    )
    violations = _violations_for(root, ("memassure.providers",))
    assert violations, "a relative import reaching a forbidden module was not detected"
    assert violations[0][1] == "memassure.providers.hindsight.adapter"


def test_negative_matrix_relative_import_inside_a_package_is_detected(tmp_path):
    """The same, one level deeper, in a package's own __init__."""
    root = tmp_path / "src" / "memassure" / "core" / "application"
    root.mkdir(parents=True)
    _write(
        root,
        "from ...providers.hindsight.adapter import HindsightProvider\n",
        "__init__.py",
    )
    violations = _violations_for(root, ("memassure.providers",))
    assert violations, "a relative import in a package __init__ was not detected"


def test_relative_resolution_matches_python_semantics(tmp_path):
    """The resolution is the one Python itself applies."""
    root = tmp_path / "src" / "memassure" / "providers" / "hindsight"
    root.mkdir(parents=True)
    path = _write(root, "from .client import HindsightClient\n", "adapter.py")

    found = dm._imports(path)
    assert "memassure.providers.hindsight.client" in found, sorted(found)


def test_negative_matrix_type_checking_import_is_detected(tmp_path):
    """A "TYPE_CHECKING" import is an import."""
    root = tmp_path / "src" / "memassure" / "core"
    root.mkdir(parents=True)
    _write(
        root,
        "from typing import TYPE_CHECKING\n"
        "\n"
        "if TYPE_CHECKING:\n"
        "    from memassure.providers.hindsight.adapter import HindsightProvider\n",
        "contract.py",
    )
    violations = _violations_for(root, ("memassure.providers",))
    assert violations, "a TYPE_CHECKING import of a forbidden module was not detected"


def test_negative_matrix_computed_dynamic_import_is_reported(tmp_path):
    """A computed dynamic import is a hole, and holes are reported.

    The checker must not invent the target -- the module name is
    computed at runtime -- so it is not a violation. But it is not a
    clean bill of health either: it is listed, so that the gate can
    require the list to be empty.
    """
    root = tmp_path / "src" / "memassure" / "core"
    root.mkdir(parents=True)
    _write(
        root,
        "import importlib\n"
        "\n"
        "def load(suffix):\n"
        "    return importlib.import_module(f'memassure.providers.{suffix}')\n",
        "loader.py",
    )
    rule = dm.PackageRule(
        label="synthetic",
        root=root,
        forbidden=("memassure.providers",),
    )
    # Not reported as a violation: the target is unknown.
    assert dm.find_violations(rule) == []
    # But reported as an unresolved dynamic import.
    computed = dm.unresolved_dynamic_imports((rule,))
    assert computed, "the computed dynamic import was not reported"
    assert "import_module" in computed[0][2]


def test_the_real_tree_has_no_computed_dynamic_import():
    """The gate requires this list to be empty.

    A computed import is a hole in the matrix: the checker cannot see
    through it, so the only honest state is "there are none".
    """
    computed = dm.unresolved_dynamic_imports()
    assert not computed, (
        "the tree imports a module the matrix cannot see: "
        + "; ".join(f"{pkg}: {file} -> {expr}" for pkg, file, expr in computed)
    )
