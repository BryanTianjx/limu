"""Shared HMAC key loading -- the single key root for anchors and MACs.

REV-009-R5/R6: the evidence MAC (R5) and the checkpoint signature (R6)
both need a 32-byte key that the *log/evidence writer* does not
co-locate with the data it protects. Instead of each module re-implementing
key loading (and each getting the restrictive permission / base64-hex
rules slightly wrong), this module owns it once.

The pattern is the one already used for isolation proofs
(``MEMASSURE_ISOLATION_PROOF_KEY(_FILE)``): a 32-byte key, read from a
0600 file preferred over the environment, or root-owned 0640 for a
dedicated service group; refused if group/world writable. Group read is
allowed only for a dedicated service group. Keys are base64 or hex
encoded, with a short fingerprint so a key can be identified and rotated
without guessing.

Two invariants are enforced here and inherited by both users:

1. The key file must not be group/world writable. Group read is allowed
   only for a dedicated service group; world access is always refused.
2. The caller passes the *directory the data lives in*; if the key is
   inside that directory, loading is refused, because whoever can write
   the data can then also write/replace the key. This is the property
   that makes an anchor or an evidence MAC meaningful rather than
   theatre.

The key is not logged, never returned in a payload, and only ever used
to compute/verify an HMAC.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import stat
from pathlib import Path
from typing import Mapping, Optional

#: Environment variable holding the raw/base64/hex key.
KEY_ENV = "MEMASSURE_ANCHOR_KEY"
#: Path to a 0600 or root-owned 0640 file holding the key.
KEY_FILE_ENV = "MEMASSURE_ANCHOR_KEY_FILE"

#: Key length in bytes (HMAC-SHA256 with a 32-byte key).
KEY_BYTES = 32


class KeyringError(RuntimeError):
    """A key is configured but unusable (malformed, over-permissive, or co-located)."""


def decode_key_text(raw: str, *, key_bytes: int, what: str) -> bytes:
    """Decode a key from hex or base64.

    A string of ``2 * key_bytes`` hex characters is *also* a valid base64
    string, so base64 cannot be tried first: it would decode a perfectly
    good hex key into ``key_bytes * 3 // 2`` bytes and the key would be
    refused. Hex is therefore recognised first, and base64 is the
    fallback for the keys that are not hex.

    Raises:
        ValueError: not valid base64/hex, or not exactly ``key_bytes``.
    """
    text = raw.strip()
    key: Optional[bytes] = None
    if len(text) == key_bytes * 2:
        try:
            key = bytes.fromhex(text)
        except ValueError:
            key = None
    if key is None:
        try:
            key = base64.b64decode(text, validate=True)
        except (binascii.Error, ValueError):
            try:
                key = bytes.fromhex(text)
            except ValueError as exc:
                raise ValueError(f"{what} must be base64 or hex") from exc
    if len(key) != key_bytes:
        raise ValueError(f"{what} must be {key_bytes} bytes, got {len(key)}")
    return key


def _decode_key(raw: str) -> bytes:
    """Decode a 32-byte key from hex or base64.

    The keyring format documented in the README stores keys as 64
    hexadecimal characters (``openssl rand -hex 32``). See
    :func:`decode_key_text` for why hex is tried first.

    Raises:
        KeyringError: not valid base64/hex, or not 32 bytes.
    """
    try:
        return decode_key_text(raw, key_bytes=KEY_BYTES, what="anchor key")
    except ValueError as exc:
        raise KeyringError(str(exc)) from exc


def key_fingerprint(key: bytes) -> str:
    """A short, non-reversible identifier for a key (for rotation/audit)."""
    return hashlib.sha256(key).hexdigest()[:16]




def is_host_protected_file(path: Optional[Path]) -> bool:
    """Whether a file is outside the service UID's write boundary."""
    if path is None or not hasattr(os, "geteuid"):
        return False
    candidate = Path(path)
    try:
        resolved = candidate.resolve(strict=True)
        st = resolved.stat()
        if st.st_uid == os.geteuid() or os.access(resolved, os.W_OK):
            return False
        for directory in (resolved.parent, *resolved.parent.parents):
            if os.access(directory, os.W_OK):
                return False
        return True
    except OSError:
        return False


def _read_key_file(path: Path) -> tuple[os.stat_result, str, Path]:
    """Read a key file through one stable descriptor, refusing final symlinks."""
    try:
        if path.is_symlink():
            raise KeyringError(f"the key file at {path} must not be a symlink")
        resolved_path = path.parent.resolve(strict=True) / path.name
        before = resolved_path.stat()
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(str(resolved_path), flags)
        try:
            opened = os.fstat(descriptor)
            if (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino):
                raise KeyringError(
                    f"the key file at {path} changed while it was being opened"
                )
            chunks = []
            while True:
                chunk = os.read(descriptor, 65536)
                if not chunk:
                    break
                chunks.append(chunk)
            return opened, b"".join(chunks).decode("utf-8"), resolved_path
        finally:
            os.close(descriptor)
    except KeyringError:
        raise
    except (OSError, UnicodeDecodeError) as exc:
        raise KeyringError(f"the key file at {path} is unreadable: {exc}") from exc


def load_key(
    *,
    key_path: Optional[Path] = None,
    data_dir: Optional[Path] = None,
    environ: Optional[Mapping[str, str]] = None,
    env_name: str = KEY_ENV,
    file_env_name: str = KEY_FILE_ENV,
) -> Optional[bytes]:
    """Load the 32-byte HMAC key, or return ``None`` when none is configured.

    Args:
        key_path: explicit key path. When ``None``, the path comes from
            ``file_env_name`` (or is absent, meaning "no key configured").
        data_dir: the directory the protected data lives in. When given,
            the key must not be inside it -- otherwise the writer of the
            data could also replace the key and the protection is void.
        environ: the environment to read. Defaults to ``os.environ``.
        env_name: environment variable holding the raw key.
        file_env_name: environment variable pointing at a 0600 or dedicated-group 0640 key file.

    Returns:
        The 32-byte key, or ``None`` when no key is configured.

    Raises:
        KeyringError: a key is configured but malformed, over-permissive,
            or co-located with the data directory.
    """
    env = os.environ if environ is None else environ
    path = key_path
    if path is None:
        override = str(env.get(file_env_name, "")).strip()
        path = Path(override) if override else None

    if path is None:
        raw = str(env.get(env_name, "")).strip()
        if not raw:
            return None
        return _decode_key(raw)

    path = Path(path)
    st, raw, resolved_key = _read_key_file(path)
    # A dedicated service group may need read access when the key is
    # provisioned by root and consumed by an unprivileged service account.
    # Group write/execute and every world permission remain forbidden.
    if st.st_mode & (stat.S_IWGRP | stat.S_IXGRP | stat.S_IRWXO):
        raise KeyringError(
            f"the key at {path} has unsafe group/world permissions; "
            f"use 0600 or root-owned 0640 with a dedicated service group"
        )
    if data_dir is not None:
        try:
            # Resolve both paths (including symlinks) and reject every
            # descendant, not only an immediate child. A key at
            # evidence/keys/mac.key is just as replaceable by the data
            # writer as evidence/mac.key (REV-010-F012).
            resolved_data = Path(data_dir).resolve(strict=False)
            if (
                resolved_key == resolved_data
                or resolved_data in resolved_key.parents
            ):
                raise KeyringError(
                    f"the key at {path} is inside the data directory "
                    f"{data_dir}; the writer of that data could replace the "
                    "key, so it must live elsewhere"
                )
        except OSError:
            # If we cannot resolve either path, refuse rather than guess.
            raise KeyringError(
                f"the key at {path} could not be resolved against "
                f"the data directory {data_dir}"
            ) from None
    return _decode_key(raw)



def load_keyring(
    *,
    keyring_path: Optional[Path] = None,
    key_path: Optional[Path] = None,
    data_dir: Optional[Path] = None,
    environ: Optional[Mapping[str, str]] = None,
    keyring_file_env_name: str,
    key_env_name: str,
    key_file_env_name: str,
) -> tuple[Optional[bytes], dict[str, bytes]]:
    """Load an active key and retained historical keys.

    The JSON document has active_key_id and a keys mapping. Each key id
    must equal the SHA-256 fingerprint of its decoded 32-byte key.
    """
    env = os.environ if environ is None else environ
    configured = keyring_path or str(env.get(keyring_file_env_name, "")).strip()
    if not configured:
        active = load_key(
            key_path=key_path,
            data_dir=data_dir,
            environ=env,
            env_name=key_env_name,
            file_env_name=key_file_env_name,
        )
        return active, ({key_fingerprint(active): active} if active else {})

    path = Path(configured)
    st, raw, resolved_path = _read_key_file(path)
    if st.st_mode & (stat.S_IWGRP | stat.S_IXGRP | stat.S_IRWXO):
        raise KeyringError(
            f"the keyring at {path} has unsafe group/world permissions; "
            "use 0600 or root-owned 0640 with a dedicated service group"
        )
    if data_dir is not None:
        try:
            resolved_data = Path(data_dir).resolve(strict=False)
            if resolved_path == resolved_data or resolved_data in resolved_path.parents:
                raise KeyringError(
                    f"the keyring at {path} is inside the protected data directory"
                )
        except OSError as exc:
            raise KeyringError(
                f"the keyring at {path} could not be resolved against {data_dir}"
            ) from exc
    try:
        document = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise KeyringError(f"the keyring at {path} is not valid JSON: {exc}") from exc
    if not isinstance(document, dict) or not isinstance(document.get("keys"), dict):
        raise KeyringError("keyring must contain an object-valued 'keys' mapping")
    keys: dict[str, bytes] = {}
    for key_id, encoded in document["keys"].items():
        if not isinstance(key_id, str) or not isinstance(encoded, str):
            raise KeyringError("keyring ids and encoded keys must be strings")
        key = _decode_key(encoded)
        if key_fingerprint(key) != key_id:
            raise KeyringError(
                f"keyring id {key_id!r} does not match its key fingerprint"
            )
        keys[key_id] = key
    active_id = document.get("active_key_id")
    if not isinstance(active_id, str) or active_id not in keys:
        raise KeyringError("keyring active_key_id must reference a key in 'keys'")
    return keys[active_id], keys


def mac(key: bytes, message: bytes) -> str:
    """HMAC-SHA256 as lowercase hex."""
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def verify_mac(key: bytes, message: bytes, expected: str) -> bool:
    """Constant-time HMAC comparison."""
    return hmac.compare_digest(mac(key, message), expected or "")


__all__ = [
    "KEY_BYTES",
    "KEY_ENV",
    "KEY_FILE_ENV",
    "KeyringError",
    "key_fingerprint",
    "is_host_protected_file",
    "load_key",
    "load_keyring",
    "mac",
    "verify_mac",
]
