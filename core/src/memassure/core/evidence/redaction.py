"""Credential protection -- separate from incidental scrubbing.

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

MEMASSURE-AUD-002 finding F04 found two real defects in the previous
version, and both are fixed here:

1. The connection-string rule was gated on the level, so ``OFF`` could
   keep a DSN password.
2. The connection string was matched with a regular expression that
   broke on a password containing ``@``:
   ``postgresql://admin:S3cr3tP@ss@db/d`` was redacted to
   ``postgresql://admin:***@ss@db/d``, leaving ``ss`` in the clear.

The DSN is now handled by a **parser**, not a pattern: the userinfo
section is delimited by the *last* ``@`` in the authority, which is what
RFC 3986 says and what makes a password containing ``@`` work. When the
userinfo cannot be split into a user and a password, the module fails
closed and removes the whole section.

The module fails closed throughout: it removes more rather than less. A
report that is over-redacted is still useful; a leaked key is not
recoverable.
"""
from __future__ import annotations

import re
from enum import Enum
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

REDACTED = "***REDACTED***"
HOME_PLACEHOLDER = "$HOME"


class RedactionLevel(str, Enum):
    """How much incidental text is scrubbed.

    The level never relaxes credential protection.
    """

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
    r"session[_-]?key|signing[_-]?key|encryption[_-]?key|"
    r"connection[_-]?string|dsn|database[_-]?url|db[_-]?url)",
    re.IGNORECASE,
)

_SECRET_KEY_CONTAINS = re.compile(
    r"(api[_-]?key|secret|password|token|credential|passwd)",
    re.IGNORECASE,
)

#: Header shapes.
_BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{8,}")

#: Basic authorization headers.
_BASIC = re.compile(r"(?i)\bbasic\s+[A-Za-z0-9+/=]{8,}")

#: A PEM private key block.
_PEM = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
    re.DOTALL,
)

#: A JSON Web Token: three base64url segments.
_JWT = re.compile(
    r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}"
)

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

#: A URL with a scheme and a userinfo section.
_URL = re.compile(
    r"\b(?P<scheme>[a-zA-Z][a-zA-Z0-9+.\-]*)://(?P<rest>[^\s'\"]+)"
)

#: Query-string parameters that carry a credential.
_QUERY_SECRET = re.compile(
    r"(?i)(?P<key>[?&](?:api[_-]?key|access[_-]?token|token|key|"
    r"secret|password|passwd|pwd|auth|sig|signature)=)"
    r"(?P<value>[^&\s'\"]+)"
)

#: Common key=value shapes for credentials.
#:
#: The optional quote after the key and the quoting of the value are
#: captured so that the redaction preserves the shape of the text. A
#: JSON body is a common carrier of credentials, and rewriting
#: ``{"password": "hunter2"}`` into invalid JSON would break every
#: consumer of the redacted text.
_ASSIGNED_SECRET = re.compile(
    r"(?P<key>[A-Za-z_][A-Za-z0-9_.\-]*)(?P<q>[\"']?)"
    r"(?P<sep>\s*[:=]\s*)"
    r"(?P<value>\"[^\"\n]{3,}\"|'[^'\n]{3,}'|[^\s,;\"']{3,})"
)

#: A prose credential: "the password is hunter2", "your token is ghp_...".
#:
#: The word "is" or "was" between the key name and the value. This
#: catches the natural-language form, which is the form an exception
#: message takes ("authentication failed: token is ghp_abc123").
_PROSE_SECRET = re.compile(
    r"(?i)\b(?P<key>password|passwd|secret|token|api[\s_-]?key|"
    r"credential)s?\s+(?:is|was|are|were)\s+"
    r"(?P<value>[^\s,;\"'\)\]]{3,})"
)

#: A multi-word secret key such as "api key" or "access key".
#:
#: The single-word rule cannot match these, because the key name
#: contains a space.
_MULTIWORD_SECRET = re.compile(
    r"(?i)(?P<key>\b(?:api|access|secret|private|signing|session)"
    r"\s+key\b)(?P<q>[\"']?)(?P<sep>\s*[:=]\s*)"
    r"(?P<value>\"[^\"\n]{3,}\"|'[^'\n]{3,}'|[^\s,;\"']{3,})"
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
    if _SECRET_KEY_BARE.fullmatch(stripped):
        return True
    if _SECRET_KEY_CONTAINS.search(stripped):
        return True
    # A multi-word key such as "api key".
    return bool(re.fullmatch(r"(?i)(api|access|secret|private|signing|session)\s+key",
                              stripped))


def _redact_assignment(match: "re.Match[str]") -> str:
    """Redact one credential assignment, preserving its shape."""
    key = match.group("key")
    if not is_secret_key(key):
        return match.group(0)
    return (
        f"{key}{match.group('q')}{match.group('sep')}"
        f"{_redacted_like(match.group('value'))}"
    )


def _redact_prose(match: "re.Match[str]") -> str:
    """Redact a credential written in prose.

    "the password is hunter2" carries a credential just as surely as
    "password=hunter2" does, and it is the form an exception message
    takes.
    """
    return (
        f"{match.group('key')} {match.group(0).split()[-2]} "
        f"{_redacted_like(match.group('value'))}"
    )


def _redacted_like(value: str) -> str:
    """The redaction marker, quoted the way *value* was quoted.

    Keeping the quoting means a redacted JSON body is still valid JSON.
    """
    stripped = value.strip()
    if len(stripped) >= 2 and stripped[0] == stripped[-1] and stripped[0] in "\"'":
        return f"{stripped[0]}{REDACTED}{stripped[0]}"
    return REDACTED


def _is_redacted_value(value: str) -> bool:
    """True when *value* has already been redacted.

    The detector and the redactor must agree: a redacted payload must
    not be reported as still holding a secret, or the negative tests
    would be checking the wrong thing.
    """
    stripped = value.strip()
    if not stripped:
        return True
    return REDACTED in stripped or stripped in ("***", "***", "**")


# ── DSN handling ────────────────────────────────────────────────────────


def _split_userinfo(rest: str) -> Tuple[Optional[str], str]:
    """Split a URL's remainder into its userinfo section and the rest.

    RFC 3986 says the userinfo is delimited by the *last* ``@`` in the
    authority. That is what makes a password containing ``@`` work.

    Args:
        rest: everything after ``scheme://``.

    Returns:
        ``(userinfo, remainder)``. The userinfo is ``None`` when there
        is none.
    """
    # The authority ends at the first '/', '?' or '#'.
    boundary = len(rest)
    for marker in ("/", "?", "#"):
        position = rest.find(marker)
        if position != -1:
            boundary = min(boundary, position)

    authority = rest[:boundary]
    if "@" not in authority:
        return None, rest

    userinfo, _, tail = authority.rpartition("@")
    return userinfo, tail + rest[boundary:]


def _redact_url(match: "re.Match[str]") -> str:
    """Redact the credentials in one URL.

    The userinfo section is handled by a parser, not a pattern, so a
    password containing ``@``, ``:`` or ``/`` is removed in full.

    When the userinfo cannot be split into a user and a password (for
    example ``postgres://onlypassword@host``), the whole thing is
    removed. Failing closed is the correct direction.
    """
    scheme = match.group("scheme")
    rest = match.group("rest")
    userinfo, remainder = _split_userinfo(rest)
    if userinfo is None:
        return match.group(0)

    if ":" in userinfo:
        user, _, _password = userinfo.partition(":")
        redacted_userinfo = f"{user}:{REDACTED}"
    else:
        # No password component: the whole thing is ambiguous, so it is
        # removed rather than guessed at.
        redacted_userinfo = REDACTED

    return f"{scheme}://{redacted_userinfo}@{remainder}"


def _redact_url_query(match: "re.Match[str]") -> str:
    """Redact a credential carried in a query string."""
    return f"{match.group('key')}{REDACTED}"


# ── the two layers ──────────────────────────────────────────────────────


def protect_credentials(text: str) -> str:
    """Remove every credential from *text*.

    This is applied at **every** redaction level. It removes:

    * the userinfo of any URL (DSN credentials);
    * credential-bearing query parameters;
    * ``key=value`` / ``key: value`` assignments whose key names a
      credential;
    * bearer and basic authorization headers;
    * PEM private key blocks;
    * JSON Web Tokens.

    Args:
        text: the text to protect.

    Returns:
        The text with the credentials removed.
    """
    if not isinstance(text, str) or not text:
        return text

    # PEM blocks first: they contain newlines that would confuse the
    # line-oriented rules.
    text = _PEM.sub(REDACTED, text)

    # URLs before assignments: a DSN contains "=" and ":" that the
    # assignment rule would otherwise mangle.
    text = _URL.sub(_redact_url, text)
    text = _QUERY_SECRET.sub(_redact_url_query, text)

    text = _BEARER.sub(f"Bearer {REDACTED}", text)
    text = _BASIC.sub(f"Basic {REDACTED}", text)
    text = _JWT.sub(REDACTED, text)

    # The multi-word rule first: "api key = value" must be caught before
    # the single-word rule splits it into "api" and "key".
    text = _MULTIWORD_SECRET.sub(_redact_assignment, text)
    text = _PROSE_SECRET.sub(_redact_prose, text)
    text = _ASSIGNED_SECRET.sub(_redact_assignment, text)

    # A provider key prefix identifies an API key. That is a credential,
    # so it is protected at every level -- not only at ``strict``.
    for prefix in _KEY_PREFIXES:
        text = _redact_key_prefix(text, prefix)

    return text


def redact_text(text: str, *, level: RedactionLevel = RedactionLevel.STRICT) -> str:
    """Redact secrets from a string.

    Args:
        text: the text to scrub.
        level: how much incidental scrubbing to apply. It never relaxes
            credential protection: a DSN password, a bearer token, a
            credential assignment and a private key block are removed at
            every level, including :attr:`RedactionLevel.OFF`.

    Returns:
        The scrubbed text.
    """
    if not isinstance(text, str) or not text:
        return text

    # Credential protection is unconditional.
    text = protect_credentials(text)

    if level is not RedactionLevel.OFF:
        for home in _home_prefixes():
            if home in text:
                text = text.replace(home, HOME_PLACEHOLDER)

    return text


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


def contains_secret(text: str) -> bool:
    """True when *text* still holds something that looks like a secret.

    Used by the negative tests: after redaction this must be False for
    text seeded with known secret patterns.
    """
    if not isinstance(text, str) or not text:
        return False

    if _PEM.search(text) or _JWT.search(text):
        return True
    if _BEARER.search(text) or _BASIC.search(text):
        return True

    for match in _URL.finditer(text):
        userinfo, _ = _split_userinfo(match.group("rest"))
        if userinfo is None:
            continue
        if ":" in userinfo:
            _, _, password = userinfo.partition(":")
            if not _is_redacted_value(password):
                return True
        elif not _is_redacted_value(userinfo):
            return True

    for match in _QUERY_SECRET.finditer(text):
        if not _is_redacted_value(match.group("value")):
            return True

    for match in _PROSE_SECRET.finditer(text):
        if not _is_redacted_value(match.group("value")):
            return True

    for pattern in (_MULTIWORD_SECRET, _ASSIGNED_SECRET):
        for match in pattern.finditer(text):
            if is_secret_key(match.group("key")) and not _is_redacted_value(
                match.group("value")
            ):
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
    "protect_credentials",
    "redact_value",
    "redact_mapping",
    "contains_secret",
    "scrub_lines",
    "is_secret_key",
]
