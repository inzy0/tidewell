"""Envelope encryption for the Tier 1 vault.

- A random 256-bit data key (DEK) per account encrypts PII and provider secrets
  with AES-256-GCM.
- The DEK is wrapped by a key-encryption key derived from the login secret:
  scrypt for passwords, HKDF for a passkey's WebAuthn PRF output (already high entropy).
- The DEK only exists in memory while a session is unlocked.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import uuid
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

SCRYPT_PARAMS = {"n": 2 ** 15, "r": 8, "p": 1}
NONCE_LEN = 12


def new_key() -> bytes:
    return secrets.token_bytes(32)


def new_subject_uid() -> str:
    """Cryptographically random, non-derivable subject key (UUIDv4 layout, 122 random bits)."""
    return str(uuid.UUID(bytes=secrets.token_bytes(16), version=4))


def kek_from_password(password: str, salt: bytes, params: dict | None = None) -> bytes:
    p = params or SCRYPT_PARAMS
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=p["n"], r=p["r"], p=p["p"],
                          maxmem=128 * 1024 * 1024, dklen=32)


def kek_from_passkey_prf(prf_output: bytes, salt: bytes) -> bytes:
    if len(prf_output) < 32:
        raise ValueError("passkey PRF output must be at least 32 bytes")
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=b"tier1-vault-kek").derive(prf_output)


def seal(key: bytes, plaintext: bytes, aad: bytes) -> bytes:
    nonce = os.urandom(NONCE_LEN)
    return nonce + AESGCM(key).encrypt(nonce, plaintext, aad)


def open_sealed(key: bytes, blob: bytes, aad: bytes) -> bytes:
    return AESGCM(key).decrypt(blob[:NONCE_LEN], blob[NONCE_LEN:], aad)


def seal_json(key: bytes, obj, aad: bytes) -> bytes:
    return seal(key, json.dumps(obj, sort_keys=True).encode(), aad)


def open_json(key: bytes, blob: bytes, aad: bytes):
    return json.loads(open_sealed(key, blob, aad))


def pseudonym(key: bytes, value: str, purpose: str) -> str:
    """Stable per-subject pseudonym (e.g. a device serial) that cannot be reversed outside Tier 1."""
    return hmac.new(key, f"{purpose}:{value}".encode(), hashlib.sha256).hexdigest()[:16]


class InstallPepper:
    """Per-installation secret used to hash login identifiers, kept beside the database."""

    def __init__(self, path: Path):
        self.path = path
        if path.exists():
            self.value = path.read_bytes()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            self.value = secrets.token_bytes(32)
            path.write_bytes(self.value)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass

    def login_hash(self, login: str) -> str:
        return hmac.new(self.value, login.strip().lower().encode(), hashlib.sha256).hexdigest()
