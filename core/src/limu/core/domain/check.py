"""Check results -- the four-value verdict vocabulary.

MEMASSURE-AUD-001 MA-003 found that the previous toolkit expressed a check
outcome as a bare boolean, which made three things indistinguishable:

* "the check passed",
* "the check passed but with a caveat worth a human's attention",
* "the check was never run".

Those are different facts and they must not collapse into one another. The
audit's rule is explicit (section 2.3): *NOT_CHECKED must never be
interpreted as PASS*.

So the vocabulary is a closed enum of four values, and the type refuses to
be constructed from anything else. An unknown verdict is a schema error, not
a silent PASS (NEG-013, NEG-047).
"""

from __future__ import annotations

from enum import Enum
from typing import Iterable, Sequence


class CheckResult(str, Enum):
    """The outcome of a single verification check.

    Inherits from ``str`` so that a result serialises straight into JSON
    without a custom encoder, and so that ``result == "PASS"`` works for
    consumers that compare against the raw wire value.
    """

    PASS = "PASS"
    WARN = "WARN"
    FAIL = "FAIL"
    NOT_CHECKED = "NOT_CHECKED"

    @classmethod
    def coerce(cls, value: object) -> "CheckResult":
        """Return *value* as a :class:`CheckResult`, rejecting unknown values.

        This is the single entry point for parsing a verdict that came from
        outside the process (a JSON report, an MCP response, a provider
        payload). It raises instead of defaulting, because defaulting is
        exactly the failure the audit names.

        Raises:
            ValueError: if *value* is not one of the four known verdicts.
        """
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            candidate = value.strip().upper()
            for member in cls:
                if member.value == candidate:
                    return member
        raise ValueError(
            f"unknown check result {value!r}; expected one of "
            + ", ".join(m.value for m in cls)
        )

    @property
    def is_pass(self) -> bool:
        """True only for an actual PASS."""
        return self is CheckResult.PASS

    @property
    def severity(self) -> int:
        """Ordering used when several checks must be reduced to one verdict.

        Higher wins. The order is:

            FAIL > NOT_CHECKED > WARN > PASS

        NOT_CHECKED outranks WARN because "we did not establish this" is a
        larger gap than "we established this and there is a caveat" -- but
        the important property is that **neither** outranks PASS. A run
        that skipped a check can never aggregate into PASS, which is the
        rule the audit states outright: *NOT_CHECKED must never be
        interpreted as PASS*.
        """
        return {
            CheckResult.PASS: 0,
            CheckResult.WARN: 1,
            CheckResult.NOT_CHECKED: 2,
            CheckResult.FAIL: 3,
        }[self]

    def to_dict(self) -> dict:
        """JSON-friendly representation."""
        return {"result": self.value}


def aggregate(results: Iterable[CheckResult]) -> CheckResult:
    """Reduce many check results into one.

    The reduction is severity-based: the worst result wins. A run of
    ``[PASS, PASS, NOT_CHECKED]`` aggregates to ``NOT_CHECKED``, never to
    ``PASS``.

    Args:
        results: the individual verdicts.

    Returns:
        The worst verdict seen.

    Raises:
        ValueError: if *results* is empty -- there is no honest verdict for
            "nothing was checked", and returning PASS would be the lie the
            audit forbids.
    """
    items: Sequence[CheckResult] = list(results)
    if not items:
        raise ValueError("cannot aggregate an empty result set")
    return max(items, key=lambda r: r.severity)


__all__ = ["CheckResult", "aggregate"]
