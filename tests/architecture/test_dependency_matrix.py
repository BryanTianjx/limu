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
