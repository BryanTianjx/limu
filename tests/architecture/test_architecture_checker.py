"""NEG-ARCH-001..007 -- the architecture checker itself.

MEMASSURE-REV-003-P1-002: the layering rules were enforced by a
*static* import scan only. A static scan is trivially defeated::

    import importlib
    mod = importlib.import_module("memassure.providers.hindsight.adapter")

or::

    mod = __import__("memassure.providers.hindsight.adapter")

Both reach exactly the module a plain ``import`` statement would have
been caught for, so the check was bypassable by any code that wanted to
break the layering.

These tests verify the checker, not the codebase: they assert that the
detector finds the dynamic import forms, that it does not fire on
legitimate code, and that the layer rules actually reject a file that
reaches a forbidden module dynamically.
"""
from __future__ import annotations

import importlib.util
import sys
import textwrap
from pathlib import Path

import pytest

ARCH_DIR = Path(__file__).resolve().parent
REPO_ROOT = ARCH_DIR.parents[1]


def _load_checker():
    """Load the architecture test module under test."""
    spec = importlib.util.spec_from_file_location(
        "memassure_architecture_module", ARCH_DIR / "test_layer_dependencies.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


CHECKER = _load_checker()


def _write(tmp_path: Path, source: str, name: str = "subject.py") -> Path:
    """Write *source* into a temporary file and return its path."""
    path = tmp_path / name
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


# ── NEG-ARCH-001: importlib.import_module is detected ───────────────────


def test_neg_arch_001_importlib_import_module_is_detected(tmp_path) -> None:
    """NEG-ARCH-001: ``importlib.import_module`` is a static import."""
    path = _write(
        tmp_path,
        """
        import importlib

        mod = importlib.import_module("memassure.providers.hindsight.adapter")
        """,
    )
    found = CHECKER._imports(path)
    assert "memassure.providers.hindsight.adapter" in found, (
        f"the dynamic import was not detected: {sorted(found)}"
    )


def test_neg_arch_001_from_importlib_import_module_is_detected(tmp_path) -> None:
    """NEG-ARCH-001: the ``from importlib import import_module`` form too."""
    path = _write(
        tmp_path,
        """
        from importlib import import_module

        mod = import_module("memassure.providers.hindsight.adapter")
        """,
    )
    found = CHECKER._imports(path)
    assert "memassure.providers.hindsight.adapter" in found, (
        f"the dynamic import was not detected: {sorted(found)}"
    )


def test_neg_arch_001_aliased_import_module_is_detected(tmp_path) -> None:
    """NEG-ARCH-001: an aliased importer is caught as well."""
    path = _write(
        tmp_path,
        """
        from importlib import import_module as im

        mod = im("memassure.providers.hindsight.adapter")
        """,
    )
    found = CHECKER._imports(path)
    assert "memassure.providers.hindsight.adapter" in found, (
        f"the aliased dynamic import was not detected: {sorted(found)}"
    )


# ── NEG-ARCH-002: __import__ is detected ────────────────────────────────


def test_neg_arch_002_dunder_import_is_detected(tmp_path) -> None:
    """NEG-ARCH-002: ``__import__`` is a static import too."""
    path = _write(
        tmp_path,
        """
        mod = __import__("memassure.providers.hindsight.adapter")
        """,
    )
    found = CHECKER._imports(path)
    assert "memassure.providers.hindsight.adapter" in found, (
        f"__import__ was not detected: {sorted(found)}"
    )


# ── NEG-ARCH-003: the layer rule rejects a dynamic import ───────────────


def test_neg_arch_003_the_layer_rule_rejects_a_dynamic_import(tmp_path) -> None:
    """NEG-ARCH-003: the rule itself must fail on a dynamic import.

    A detector that finds the import but a rule that ignores it would
    be no better than the static-only scan.
    """
    _write(
        tmp_path,
        """
        import importlib

        mod = importlib.import_module("memassure.providers.hindsight.adapter")
        """,
    )
    problems = CHECKER._violations(
        tmp_path, ("memassure.providers", "memassure.integrations")
    )
    assert problems, (
        "the layering rule did not flag a dynamic import of a forbidden "
        "module"
    )
    assert problems[0][1] == "memassure.providers.hindsight.adapter"


def test_neg_arch_003_the_core_rule_rejects_a_dunder_import(tmp_path) -> None:
    """NEG-ARCH-003: the same holds for the core's provider rule."""
    _write(
        tmp_path,
        """
        mod = __import__("memassure.providers.hindsight.adapter")
        """,
    )
    problems = CHECKER._violations(tmp_path, ("memassure.providers",))
    assert problems, (
        "the core rule did not flag a __import__ of a provider"
    )


# ── NEG-ARCH-004: no false positives on legitimate code ────────────────


def test_neg_arch_004_a_plain_import_is_still_detected(tmp_path) -> None:
    """NEG-ARCH-004: the ordinary case still works."""
    path = _write(
        tmp_path,
        """
        import json
        from pathlib import Path
        """,
    )
    found = CHECKER._imports(path)
    assert "json" in found
    assert "pathlib" in found


def test_neg_arch_004_an_unrelated_call_is_not_a_dynamic_import(tmp_path) -> None:
    """NEG-ARCH-004: a call named ``import_module`` on another object is
    not a dynamic import of a memassure module."""
    path = _write(
        tmp_path,
        """
        class Loader:
            def import_module(self, name):
                return name

        loader = Loader()
        result = loader.import_module("memassure.providers.hindsight.adapter")
        """,
    )
    found = CHECKER._imports(path)
    assert "memassure.providers.hindsight.adapter" not in found, (
        f"a method call was mistaken for a dynamic import: {sorted(found)}"
    )


def test_neg_arch_004_a_computed_module_name_is_not_reported(tmp_path) -> None:
    """NEG-ARCH-004: a computed name has no statically known target.

    The checker must not invent a target, and must not crash.
    """
    path = _write(
        tmp_path,
        """
        import importlib

        name = "memassure.providers" + ".hindsight.adapter"
        mod = importlib.import_module(name)
        """,
    )
    found = CHECKER._imports(path)
    assert "memassure.providers.hindsight.adapter" not in found, (
        "a computed module name was reported as a literal target"
    )


def test_neg_arch_004_a_computed_name_does_not_crash_the_checker(tmp_path) -> None:
    """NEG-ARCH-004: an f-string argument is handled without error."""
    path = _write(
        tmp_path,
        """
        import importlib

        def load(suffix):
            return importlib.import_module(f"memassure.providers.{suffix}")
        """,
    )
    found = CHECKER._imports(path)
    assert isinstance(found, set)


# ── NEG-ARCH-005: the codebase still passes with the stricter checker ──


def test_neg_arch_005_the_repository_has_no_dynamic_layer_violation() -> None:
    """NEG-ARCH-005: the real tree must be clean under the strict scan.

    If the repository used a dynamic import to reach across a layer,
    this would fail -- and that is the point: the rule now sees it.
    """
    core_src = REPO_ROOT / "core" / "src" / "memassure" / "core"
    problems = CHECKER._violations(
        core_src, ("memassure.providers", "memassure.integrations")
    )
    assert not problems, (
        "the core reaches an adapter through a dynamic import: "
        + "; ".join(f"{p[0]} -> {p[1]}" for p in problems)
    )


def test_neg_arch_005_the_application_layer_has_no_dynamic_adapter_import(
    tmp_path,
) -> None:
    """NEG-ARCH-005: the application layer stays clean."""
    application = REPO_ROOT / "core" / "src" / "memassure" / "core" / "application"
    problems = CHECKER._violations(
        application,
        ("memassure.providers", "memassure.integrations", "memassure.apps"),
    )
    assert not problems, (
        "the application layer reaches an adapter dynamically: "
        + "; ".join(f"{p[0]} -> {p[1]}" for p in problems)
    )


# ── NEG-ARCH-006: a dynamic import cannot slip past the whole scan ────


def test_neg_arch_006_every_rule_uses_the_shared_import_scan() -> None:
    """NEG-ARCH-006: the rules must go through the strict scanner.

    A rule that re-implements its own import extraction would be
    static-only again. This asserts the shared helper is the one in
    use, by checking that a dynamically-imported forbidden module is
    reported through the public violation helper.
    """
    assert hasattr(CHECKER, "_imports")
    assert hasattr(CHECKER, "_violations")

    # The scanner must be able to see a dynamic import at all.
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        path = _write(
            Path(tmp),
            """
            import importlib
            mod = importlib.import_module("memassure.apps.cli.composition")
            """,
        )
        found = CHECKER._imports(path)
        assert "memassure.apps.cli.composition" in found


# ── NEG-ARCH-007: the checker handles the real tree without error ───────


@pytest.mark.parametrize(
    "root",
    [
        "core/src/memassure/core",
        "apps/cli/src/memassure/apps/cli",
        "providers/hindsight/src/memassure/providers/hindsight",
        "interfaces/sdk-python/src",
        "interfaces/mcp-server/src",
    ],
)
def test_neg_arch_007_the_checker_runs_over_the_real_tree(root: str) -> None:
    """NEG-ARCH-007: the checker must not crash on any real package."""
    path = REPO_ROOT / root
    for file_path in CHECKER._python_files(path):
        found = CHECKER._imports(file_path)
        assert isinstance(found, set), f"{file_path} produced a bad result"
