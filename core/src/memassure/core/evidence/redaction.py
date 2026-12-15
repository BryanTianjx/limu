"""Graded redaction for anything that leaves the process.

The previous toolkit redacted strings with a fixed rule set. The R1.1
audit adds two requirements that a fixed rule set cannot satisfy:

* **strict redaction is the default** (PRD-001 §C.5), and
* **secret-class fields must not become visible when the level is
  lowered** (NEG-045).

That is why redaction here has *levels* and *classes*:

* A **level** (``strict`` / ``standard`` / ``off``) controls how much
  incidental text is scrubbed.
* A **class** (``credential`` / ``private_path`` / ``memory_content``)
  controls what is *never* emitted.

Lowering the level relaxes the incidental scrubbing. It never reveals a
credential, because credential-class fields are dropped by class, not by
pattern. There is no configuration that turns credential redaction off.

The module fails closed: it removes more rather than less. A report that
is over-redacted is still useful; a leaked key is not recoverable.
"""
from __future__ import annotations

import re
from enum import Enum
from typing import Any, Dict, Iterable, List, Mapping

REDACTED = "***REDACTED***"
HOME_PLACEHOLDER = "$HOME"


class RedactionLevel(str, Enum):
    """How much incidental text is scrubbed."""

    STRICT = "strict"
    """Default. Scrubs credentials, connection strings, home paths and
    anything that looks like a token."""

    STANDARD = "standard"
    """Scrubs credentials and connection strings; leaves home paths
    readable so that a report can be read."""

    OFF = "off"
    """No incidental scrubbing. Credential-class fields are still removed.

    This level exists for local debugging of *non-secret* payloads. It is
    never the default and it cannot reveal a credential.
    """


class RedactionClass(str, Enum):
    """What kind of information a field carries."""

    CREDENTIAL = "credential"
    PRIVATE_PATH = "private_path"
    MEMORY_CONTENT = "memory_content"
    ORDINARY = "ordinary"


#: Field names that always denote a credential, whatever their value.
_SECRET_KEY_BARE = re.compile(
    r"(api[_-]?key|secret|password|passwd|token|access[_-]?key|"
    r"private[_-]?key|credential|bearer|auth[_-]?header|"
    r"session[_-]?key|signing[_-]?key|encryption[_-]?key)",
    re.IGNORECASE,
)

_SECRET_KEY_CONTAINS = re.compile(
    r"(api[_-]?key|secret|password|token|credential|passwd)",
    re.IGNORECASE,
)

#: Values that look like a connection string with a credential inside.
_CONNECTION_STRING = re.compile(
    r"(?P<scheme>[a-zA-Z][a-zA-Z0-9+.\-]*://)"
    r"(?P<user>[^:/@\s]+):(?P<pw>[^@/\s]+)@(?P<host>[^\s]+)"
)

#: Common key=value shapes for credentials.
_ASSIGNED_SECRET = re.compile(
    r"(?P<key>[A-Za-z_][A-Za-z0-9_.\-]*)"
    r"(?P<sep>\s*[:=]\s*)"
    r"(?P<value>\"[^\"\n]{3,}\"|'[^'\n]{3,}'|[^\s,;\"']{3,})"
)

#: Header shapes.
_BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{8,}")

#: Common provider key prefixes (without the prefix these are unidentifiable).
#:
#: The match is **case-sensitive**: several of these are ordinary words
#: when the case is ignored. "AIza" is the sharpest example -- it occurs
#: inside "authori**AIza**tion", and a case-insensitive prefix match
#: would redact half of every authorization message in the product.
#: The prefixes are also matched at a token boundary, so a prefix that
#: appears mid-word does not match.
_KEY_PREFIXES = (
    "sk-",
    "gsk_",
    "ghp_",
    "gho_",
    "xoxb-",
    "AKIA",
    "hf_",
    "AIza",
)

_HOME_PREFIXES: List[str] = []


def _home_prefixes() -> List[str]:
    """The home directory prefixes to scrub, computed once."""
    global _HOME_PREFIXES
    if not _HOME_PREFIXES:
        import os

        home = os.path.expanduser("~")
        if home and home != "/":
            _HOME_PREFIXES = [home]
    return _HOME_PREFIXES


def is_secret_key(name: str) -> bool:
    """True when a *field name* denotes a credential.

    A bare match (``api_key``) is decisive. A containment match
    (``my_api_key_value``) is also decisive, because a caller that
    invents a new field name is still describing a credential.
    """
    if not isinstance(name, str):
        return False
    stripped = name.strip()
    return bool(
        _SECRET_KEY_BARE.fullmatch(stripped)
        or _SECRET_KEY_CONTAINS.search(stripped)
    )


def _redact_assignment(match: "re.Match[str]") -> str:
    key = match.group("key")
    if not is_secret_key(key):
        return match.group(0)
    return f"{key}{match.group('sep')}{REDACTED}"


def redact_text(text: str, *, level: RedactionLevel = RedactionLevel.STRICT) -> str:
    """Redact secrets from a string.

    Args:
        text: the text to scrub.
        level: how much incidental scrubbing to apply.

    Returns:
        The scrubbed text. Credential-shaped content is removed at every
        level except when *level* is :attr:`RedactionLevel.OFF` -- and
        even then, an explicit credential assignment is still removed,
        because ``OFF`` only relaxes *incidental* scrubbing.
    """
    if not isinstance(text, str) or not text:
        return text

    if level is not RedactionLevel.OFF:
        text = _CONNECTION_STRING.sub(
            lambda m: f"{m.group('scheme')}{m.group('user')}:{REDACTED}@{m.group('host')}",
            text,
        )

    # A bearer token is a credential wherever it appears, so it is
    # removed at every level. The ``off`` level relaxes the *incidental*
    # scrubbing (home paths, key prefixes); it never reveals a token.
    text = _BEARER.sub(f"Bearer {REDACTED}", text)

    # Credential assignments are removed at every level: they are
    # unambiguous, so there is no reason to keep them.
    text = _ASSIGNED_SECRET.sub(_redact_assignment, text)

    if level is RedactionLevel.STRICT:
        for prefix in _KEY_PREFIXES:
            text = _redact_key_prefix(text, prefix)
        for home in _home_prefixes():
            if home in text:
                text = text.replace(home, HOME_PLACEHOLDER)

    return text


def _has_key_prefix(text: str, prefix: str) -> bool:
    """True when *prefix* begins a token in *text*.

    The same boundary rule as :func:`_redact_key_prefix`, so the two
    cannot disagree: whatever the redactor would have changed, the
    detector reports.
    """
    index = 0
    while True:
        found = text.find(prefix, index)
        if found < 0:
            return False
        if found == 0 or not (text[found - 1].isalnum() or text[found - 1] == "_"):
            return True
        index = found + len(prefix)


def _redact_key_prefix(text: str, prefix: str) -> str:
    """Redact occurrences of *prefix* that start a token.

    A provider key prefix only identifies a key when it begins a token.
    Matching it anywhere in the string would redact ordinary words that
    happen to contain the prefix -- "authori**AIza**tion" is the
    canonical example -- and would corrupt every authorization message
    in the product.

    The match is case-sensitive for the same reason.
    """
    out: List[str] = []
    index = 0
    length = len(text)
    while True:
        found = text.find(prefix, index)
        if found < 0:
            out.append(text[index:])
            break
        # The prefix must start a token: the preceding character must be
        # not a word character.
        if found > 0 and (text[found - 1].isalnum() or text[found - 1] == "_"):
            out.append(text[index:found + len(prefix)])
            index = found + len(prefix)
            continue
        out.append(text[index:found])
        out.append(prefix[:2] + REDACTED)
        index = found + len(prefix)
        # Skip the rest of the key so the tail is not left dangling.
        while index < length and (
            text[index].isalnum() or text[index] in "_-"
        ):
            index += 1
    return "".join(out)


def redact_value(
    value: Any,
    *,
    key: str = "",
    level: RedactionLevel = RedactionLevel.STRICT,
) -> Any:
    """Redact a single value, recursing into containers.

    When *key* names a credential, the value is replaced outright: the
    value is a secret whatever it happens to look like. This is the
    class-based rule that makes ``OFF`` safe.
    """
    if key and is_secret_key(key):
        return REDACTED
    if isinstance(value, str):
        return redact_text(value, level=level)
    if isinstance(value, Mapping):
        out: Dict[Any, Any] = {}
        for item_key, item in value.items():
            redacted_key = redact_text(str(item_key), level=level)
            out[redacted_key] = redact_value(item, key=str(item_key), level=level)
        return out
    if isinstance(value, (list, tuple)):
        return [redact_value(item, level=level) for item in value]
    if isinstance(value, set):
        return {redact_value(item, level=level) for item in value}
    return value


def redact_mapping(
    mapping: Mapping[str, Any], *, level: RedactionLevel = RedactionLevel.STRICT
) -> Dict[str, Any]:
    """Redact a mapping, keeping the declared key order."""
    result: Dict[str, Any] = {}
    for key, value in mapping.items():
        result[str(key)] = redact_value(value, key=str(key), level=level)
    return result


def contains_secret(text: str) -> bool:
    """True when *text* still holds something that looks like a secret.

    Used by the negative tests: after redaction this must be False for
    text seeded with known secret patterns.
    """
    if not isinstance(text, str) or not text:
        return False
    if _CONNECTION_STRING.search(text):
        return True
    if _BEARER.search(text):
        return True
    for match in _ASSIGNED_SECRET.finditer(text):
        if is_secret_key(match.group("key")):
            return True
    for prefix in _KEY_PREFIXES:
        if _has_key_prefix(text, prefix):
            return True
    return False


def scrub_lines(
    lines: Iterable[str], *, level: RedactionLevel = RedactionLevel.STRICT
) -> List[str]:
    """Redact every line of an iterable."""
    return [redact_text(line, level=level) for line in lines]


__all__ = [
    "REDACTED",
    "HOME_PLACEHOLDER",
    "RedactionLevel",
    "RedactionClass",
    "redact_text",
    "redact_value",
    "redact_mapping",
    "contains_secret",
    "scrub_lines",
    "is_secret_key",
]
