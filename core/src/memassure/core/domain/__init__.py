"""MemAssure core domain model.

Layer L3 of SAD-001. This package holds the *domain* vocabulary that every
entry point (CLI, MCP, SDK, Plugin) shares.

Dependency rule (ADR-023 §3, enforced by
``tests/architecture/test_layer_dependencies.py``):

    memassure.core.domain imports NOTHING from memassure.*

The domain is the vocabulary. It does not know whether the caller arrived
through a terminal, an MCP client, or a Python import, and it does not know
whether the memory provider is Hindsight or something else. Those are Port
concerns and live in :mod:`memassure.core.contracts`.

The three status models that MEMASSURE-AUD-001 flagged as mixed together
(MA-003) are separated here and nowhere else:

* :class:`OperationStatus` -- the *execution lifecycle*.
* :class:`CheckResult` -- the *outcome of one check*.
* :mod:`memassure.core.domain.exit_code` -- the *process-level summary*.

They are deliberately not convertible into one another. A successful
operation can contain a failing check; a failing check does not make the
operation itself have failed.
"""

from __future__ import annotations

__all__ = [
    "check",
    "compatibility",
    "operation",
    "exit_code",
]
