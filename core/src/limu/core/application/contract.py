"""The use-case contract shared by every entry point.

NEG-021 / MA-005: the same use case, reached through the CLI, the MCP
server, the Python SDK or a host Plugin, must produce the same core
contract. This module is the single definition of that contract, so the
tests and any future entry point cannot drift: a new key has to be added
here, and every entry point has to decide whether it may render it.

``UseCaseResult.to_dict`` is the one serialization the entry points use
(see the application layer docstring). This module does not reimplement
it; it pins the key set and gives the tests a comparator for two
renderings of the same use case.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

#: Keys every rendering of a use case must carry.
REQUIRED_KEYS: frozenset[str] = frozenset(
    {
        "schema_version",
        "operation_id",
        "operation_type",
        "mode",
        "status",
        "checks",
        "summary",
        "evidence_ids",
        "refused",
        "error",
        "exit_code",
    }
)


def contract_keys(payload: Mapping[str, Any]) -> frozenset[str]:
    """The keys a rendering of a use case actually carries."""
    return frozenset(payload)


def missing_contract_keys(payload: Mapping[str, Any]) -> frozenset[str]:
    """Contract keys a rendering does not carry (empty means compatible)."""
    return REQUIRED_KEYS - contract_keys(payload)


def assert_same_contract(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
    *,
    ignore: Iterable[str] = (),
) -> None:
    """Assert two renderings of one use case carry the same contract.

    Args:
        left, right: two renderings (dicts) of the same use case.
        ignore: rendering-only keys that must not count as drift -- for
            example the MCP server's human-readable ``text``. Everything
            else must be present in both, and the *set* of the remaining
            keys must match: an entry point may not invent a new core
            field or drop one.

    Raises:
        AssertionError: with the missing keys and the key-set difference,
            so a failure names the drift instead of just "not equal".
    """
    ignore_set = frozenset(ignore)

    missing_left = missing_contract_keys(left)
    missing_right = missing_contract_keys(right)
    assert not missing_left, f"left rendering is missing {sorted(missing_left)}"
    assert not missing_right, f"right rendering is missing {sorted(missing_right)}"

    left_core = contract_keys(left) - ignore_set
    right_core = contract_keys(right) - ignore_set
    assert left_core == right_core, (
        "the two renderings do not carry the same contract keys: "
        f"only left={sorted(left_core - right_core)}, "
        f"only right={sorted(right_core - left_core)}"
    )
