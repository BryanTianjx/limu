"""Hex / Base64 key encoding contract.

A 64-character hex key is *also* a valid base64 string. The decoders must
try hex first, otherwise a real hex key (``openssl rand -hex 32``) is
misread as 48 bytes and refused. This file pins that contract for both
the anchor key and the isolation proof key, and records the regression
the old base64-first behaviour caused.
"""

from __future__ import annotations

import base64
import os

import pytest

from memassure.core.contracts.isolation import _decode_proof_key
from memassure.core.contracts.keyring import KeyringError, _decode_key

KEY_BYTES = 32


def test_hex_key_is_accepted_and_is_32_bytes():
    key = os.urandom(KEY_BYTES)
    assert _decode_key(key.hex()) == key


def test_base64_key_is_accepted_and_is_32_bytes():
    key = os.urandom(KEY_BYTES)
    assert _decode_key(base64.b64encode(key).decode()) == key


def test_hex_and_base64_forms_of_the_same_key_agree():
    key = os.urandom(KEY_BYTES)
    assert _decode_key(key.hex()) == _decode_key(base64.b64encode(key).decode())


def test_48_byte_base64_key_is_refused():
    # 48 bytes is not a valid key length; it must not be accepted as 32.
    key48 = os.urandom(48)
    with pytest.raises(KeyringError):
        _decode_key(base64.b64encode(key48).decode())


def test_garbage_key_is_refused():
    with pytest.raises(KeyringError):
        _decode_key("not a key" * 8)


def test_proof_key_hex_and_base64_agree():
    key = os.urandom(KEY_BYTES)
    assert _decode_proof_key(key.hex()) == key
    assert _decode_proof_key(base64.b64encode(key).decode()) == key


def test_proof_key_48_bytes_is_refused():
    with pytest.raises(ValueError):
        _decode_proof_key(base64.b64encode(os.urandom(48)).decode())


def test_proof_key_garbage_is_refused():
    with pytest.raises(ValueError):
        _decode_proof_key("not a key" * 8)


def test_hex_key_is_not_misread_as_48_bytes():
    """Regression: base64-first decoding turned 64 hex chars into 48 bytes."""
    key = os.urandom(KEY_BYTES)
    decoded = _decode_key(key.hex())
    assert len(decoded) == KEY_BYTES
    assert decoded == key
    # The old behaviour returned the base64 interpretation (48 bytes).
    assert len(base64.b64decode(key.hex())) == 48
