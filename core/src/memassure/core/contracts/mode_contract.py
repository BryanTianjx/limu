"""Execution mode contracts -- what each mode *may* do, not what it *says*.

REV-009-F001: the Executor decided whether an operation needed a grant
from the *mode* and a *trusted operation registry*, but the body was
always executed. So a caller could name a read-only operation type,
supply a body that writes, and reach the provider:

    executor.run(
        operation_type="memory.deploy",      # not in the read-only set
        mode=ExecutionMode.READ_ONLY,
        body=lambda ctx: provider.write(...),
    )

``READ_ONLY`` skipped the grant because the *type* was read-only, and
``PLAN`` skipped the grant because the *mode* was PLAN -- and in both
cases the body still ran. The grant requirement and the body's actual
capability were two unrelated things.

This module closes that gap by making the capability a **value the
Executor checks**, not a label the caller supplies:

* :class:`SideEffect` -- what an operation may do.
* :class:`ModeContract` -- the contract of one execution mode: which
  side effects it permits, and whether it requires a grant.
* :func:`contract_for` -- the contract of a mode.
* :func:`assert_body_is_plannable` -- the PLAN contract check.

The Executor refuses a mode/body combination that violates the mode's
contract. That makes "PLAN changes nothing" a property of the runtime
rather than a promise in a docstring.

Why PLAN is special: a plan *is* an operation, and a plan must be
computed by the same code that would later apply it -- otherwise the
plan would not describe what the apply would do. So PLAN cannot be
"no body at all". It can only be "a body that is *declared* to be
pure". The declaration is what the Executor verifies, and the negative
tests then prove that a declared-pure body which writes is caught.

That is the honest boundary: pure Python cannot be proven side-effect
free by inspection at runtime. What *can* be enforced is:

1. the declared capability is bound to the operation type in the
   *trusted* registry, not supplied by the caller (an attacker cannot
   declare ``memory.deploy`` to be pure);
2. the mode's contract is checked before the body runs;
3. a plan's *output* is checked for side-effect markers before it is
   accepted -- a plan body that reports a mutation is refused.

Point 1 is the load-bearing one: the caller cannot freely pair an
operation type with a body.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, FrozenSet


class SideEffect(str, Enum):
    """What an operation is allowed to do to the world.

    ``PURE`` computes and returns a description; it changes nothing.
    ``READ`` inspects; it changes nothing. ``WRITE`` changes state and
    therefore requires a grant.
    """

    PURE = "pure"
    """Computes a description. Changes nothing. Needs no grant."""

    READ = "read"
    """Inspects. Changes nothing. Needs no grant."""

    WRITE = "write"
    """Changes state. Always needs a grant."""


@dataclass(frozen=True)
class ModeContract:
    """The contract one execution mode enforces.

    The contract has three parts, and all three are checked:

    * ``permitted_side_effects`` -- the side effects a body may have in
      this mode;
    * ``requires_grant`` -- whether a grant is needed;
    * ``requires_guard_pipeline`` -- whether the full Guard Pipeline
      runs before the body.

    A mode whose contract says ``requires_guard_pipeline`` is False is
    *only* permitted for a side effect the contract allows.
    """

    mode: str
    permitted_side_effects: FrozenSet[SideEffect]
    requires_grant: bool
    requires_guard_pipeline: bool

    def permits(self, side_effect: SideEffect) -> bool:
        """Whether a body with *side_effect* may run in this mode."""
        return side_effect in self.permitted_side_effects


#: The contract of each execution mode.
#:
#: PLAN permits only ``PURE``: a plan body may compute, but it may not
#: read the provider's mutable state and it may not write. READ_ONLY
#: permits ``PURE`` and ``READ``. APPLY and ISOLATED_TEST permit
#: everything, and both require a grant.
_MODE_CONTRACTS: Dict[str, ModeContract] = {
    "plan": ModeContract(
        mode="plan",
        permitted_side_effects=frozenset({SideEffect.PURE}),
        requires_grant=False,
        requires_guard_pipeline=False,
    ),
    "read_only": ModeContract(
        mode="read_only",
        permitted_side_effects=frozenset({SideEffect.PURE, SideEffect.READ}),
        requires_grant=False,
        requires_guard_pipeline=False,
    ),
    "apply": ModeContract(
        mode="apply",
        permitted_side_effects=frozenset(
            {SideEffect.PURE, SideEffect.READ, SideEffect.WRITE}
        ),
        requires_grant=True,
        requires_guard_pipeline=True,
    ),
    "isolated_test": ModeContract(
        mode="isolated_test",
        permitted_side_effects=frozenset(
            {SideEffect.PURE, SideEffect.READ, SideEffect.WRITE}
        ),
        requires_grant=True,
        requires_guard_pipeline=True,
    ),
}


def contract_for(mode: Any) -> ModeContract:
    """The contract of *mode*.

    Args:
        mode: an :class:`~memassure.core.domain.operation.ExecutionMode`
            or its string value.

    Returns:
        The mode's contract.

    Raises:
        ValueError: when the mode is unknown. An unknown mode has no
            contract, and a mode with no contract must not be
            executed -- the default would be the permissive one.
    """
    value = getattr(mode, "value", mode)
    key = str(value)
    contract = _MODE_CONTRACTS.get(key)
    if contract is None:
        raise ValueError(
            f"unknown execution mode {value!r}; refusing to execute an "
            "operation whose contract is not known"
        )
    return contract


#: The keys in a body's result that indicate the body performed a
#: mutation.
#:
#: A plan body that reports a mutation is refused: the plan said it
#: would change something while running in a mode that permits no
#: change at all. This is the observable half of the PLAN contract --
#: the other half is that the *declared* capability of the operation
#: type must be ``PURE``.
_MUTATION_MARKERS = frozenset(
    {
        "applied",
        "created",
        "deleted",
        "updated",
        "written",
        "wrote",
        "modified",
        "mutated",
        "changed",
        "removed",
    }
)


class ModeContractViolation(RuntimeError):
    """A body would violate the contract of the mode it runs in."""


def assert_body_is_plannable(result: Any) -> None:
    """Refuse a plan result that reports a mutation.

    A plan is a *description* of what would change. If the body that
    produced it reports that something was changed, applied, created or
    deleted, then the plan ran a side effect while claiming not to.

    Args:
        result: the value the plan body returned.

    Raises:
        ModeContractViolation: when the result reports a mutation.
    """
    if not isinstance(result, dict):
        return
    summary = result.get("summary")
    if not isinstance(summary, dict):
        return
    for marker in _MUTATION_MARKERS:
        value = summary.get(marker)
        if value is True:
            raise ModeContractViolation(
                f"the plan reported a side effect ({marker}=true) while "
                "running in PLAN mode, which permits no change; refusing "
                "to accept the plan (REV-009-F001)"
            )


__all__ = [
    "ModeContract",
    "ModeContractViolation",
    "SideEffect",
    "assert_body_is_plannable",
    "contract_for",
]
