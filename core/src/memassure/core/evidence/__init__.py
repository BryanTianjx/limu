"""Evidence layer -- redaction and the evidence store.

Two responsibilities, kept together because they are the same concern:
what leaves the process, and the proof of what left it.
"""

from __future__ import annotations

from .redaction import (
    HOME_PLACEHOLDER,
    REDACTED,
    RedactionClass,
    RedactionLevel,
    contains_secret,
    is_secret_key,
    redact_mapping,
    redact_text,
    protect_credentials,
    redact_value,
    scrub_lines,
)
from .store import (
    EVIDENCE_TYPES,
    EVIDENCE_VERSION,
    EvidenceRecord,
    EvidenceStore,
    record_hash,
)

__all__ = [
    "REDACTED",
    "HOME_PLACEHOLDER",
    "RedactionLevel",
    "RedactionClass",
    "redact_text",
    "protect_credentials",
    "redact_value",
    "redact_mapping",
    "contains_secret",
    "scrub_lines",
    "is_secret_key",
    "EvidenceStore",
    "EvidenceRecord",
    "EVIDENCE_VERSION",
    "EVIDENCE_TYPES",
    "record_hash",
]
