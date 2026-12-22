"""The contract version -- what the five distributions agree on.

ADR-017 and ADR-022 make two things separate that are easy to
conflate:

* the **component version** -- the version of a distribution, which
  moves when that distribution changes;
* the **contract version** -- the version of the *seam* the
  distributions meet at, which moves when the seam changes.

The core publishes the contract version, and every distribution
declares the contract version it was built against. The rule is the
major version: a change to the major version is a change to the
contract, and a distribution must not be *loaded* against a contract
it was not built for. ADR-022 states the negative acceptance test
directly -- a major contract incompatibility must not be loaded
silently -- so the refusal here is explicit and says what to do.

Two layers keep a bad combination out, because they fail at
different times:

* **Install time.** The dependent distributions declare a bounded
  dependency on ``memassure-core``, so a resolver refuses a core from
  another release line instead of installing it and leaving the
  breakage to runtime.
* **Load time.** This module refuses a contract major that does not
  match, so a combination that slipped past the resolver -- an
  environment that was assembled by hand, an editable install, a
  vendored tree -- still cannot be used silently.

The compatibility *matrix* -- which combinations were declared, which
were tested, which are unsupported -- lives in the repository's
``compatibility.json`` and is checked against this module and the
packaging metadata by the test suite.
"""

from __future__ import annotations

from typing import Optional

#: The contract version this build of the core speaks.
#:
#: It is the version of the *seam*: the Ports in
#: :mod:`memassure.core.contracts`, the operation vocabulary and the
#: result shape. It moves when that seam moves, not when the core's
#: own implementation changes.
CORE_CONTRACT_VERSION = "1.0"


class ContractMismatchError(RuntimeError):
    """A distribution was asked to work with an incompatible contract.

    Raised instead of proceeding: a mismatch means the two sides do
    not agree on the seam, and the result would be undefined behaviour
    dressed up as a result.
    """


def contract_major(version: str) -> int:
    """The major component of a contract version.

    Raises:
        ContractMismatchError: when *version* is not a version at all.
    """
    try:
        return int(str(version).split(".", 1)[0])
    except (TypeError, ValueError) as exc:
        raise ContractMismatchError(f"not a contract version: {version!r}") from exc


def is_contract_compatible(required: str, actual: str) -> bool:
    """Whether a distribution built for *required* may run on *actual*.

    The rule is the major version. A distribution built against
    contract 1.x may run on any 1.y: the minor version moves within
    a contract. A distribution built against 1.x may **not** run on
    2.x, because the seam itself changed.
    """
    return contract_major(required) == contract_major(actual)


def require_contract_compatibility(
    required: str,
    actual: Optional[str] = None,
) -> None:
    """Refuse to run against an incompatible contract.

    Args:
        required: the contract version the caller was built against.
        actual: the contract version in play. Defaults to the core's
            own version, read at call time so that a test can change
            it.

    Raises:
        ContractMismatchError: when the major versions differ.
    """
    current = actual if actual else CORE_CONTRACT_VERSION
    if is_contract_compatible(required, current):
        return
    raise ContractMismatchError(
        f"this distribution requires contract {required}, but the installed "
        f"memassure-core speaks contract {current}. The major versions "
        "differ, so the combination is not supported: install a "
        "memassure-core from the same release line, or upgrade this "
        "distribution to the one that matches the core."
    )


__all__ = [
    "CORE_CONTRACT_VERSION",
    "ContractMismatchError",
    "contract_major",
    "is_contract_compatible",
    "require_contract_compatibility",
]
