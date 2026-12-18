"""Credential protection -- implementation lives in
:mod:`memassure.core.domain.redaction`.

The implementation moved to the domain layer so that the contracts layer
(the JSONL event store) can use the same redaction boundary without
contracts depending on evidence. This module is a compatibility facade:
new code should import ``memassure.core.domain.redaction`` directly.
"""

from memassure.core.domain.redaction import (  # noqa: F401
    HOME_PLACEHOLDER,
    REDACTED,
    RedactionClass,
    RedactionLevel,
    contains_secret,
    is_secret_key,
    protect_credentials,
    redact_mapping,
    redact_text,
    redact_value,
    scrub_lines,
)

__all__ = [
    "REDACTED",
    "HOME_PLACEHOLDER",
    "RedactionLevel",
    "RedactionClass",
    "is_secret_key",
    "protect_credentials",
    "redact_text",
    "redact_value",
    "redact_mapping",
    "contains_secret",
    "scrub_lines",
]
