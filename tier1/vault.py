"""Local accounts, the PII vault and the subject_uid boundary.

PII (display name, email, phone) is encrypted with the account's DEK and never
written anywhere else. Everything that leaves Tier 1 carries only subject_uid.
"""
from __future__ import annotations

import json
import secrets
import time
import uuid
from dataclasses import dataclass, field

from . import crypto
from .db import Database
from .timeutil import iso_utc, now_utc

PII_FIELDS = ("display_name", "email", "phone")
SESSION_TTL_S = 12 * 3600


class AuthError(Exception):
    pass


@dataclass
class Session:
    token: str
    account_id: str
    subject_uid: str
    dek: bytes = field(repr=False)
    expires_at: float = 0.0


class Vault:
    def __init__(self, db: Database, pepper: crypto.InstallPepper):
        self.db = db
        self.pepper = pepper
        self._sessions: dict[str, Session] = {}

    # ---------- registration ----------
    def register_password(self, login: str, password: str, pii: dict) -> Session:
        if len(password) < 10:
            raise AuthError("password must be at least 10 characters")
        salt = secrets.token_bytes(16)
        kek = crypto.kek_from_password(password, salt)
        return self._register(login, "password", salt, json.dumps(crypto.SCRYPT_PARAMS), kek, pii)

    def register_passkey(self, login: str, prf_output: bytes, pii: dict) -> Session:
        """prf_output: the WebAuthn PRF extension result from the user's passkey (client-side ceremony)."""
        salt = secrets.token_bytes(16)
        kek = crypto.kek_from_passkey_prf(prf_output, salt)
        return self._register(login, "passkey", salt, json.dumps({"hkdf": "sha256"}), kek, pii)

    def _register(self, login, method, salt, params, kek, pii) -> Session:
        login_hash = self.pepper.login_hash(login)
        if self.db.one("SELECT 1 FROM accounts WHERE login_hash=?", (login_hash,)):
            raise AuthError("account already exists")
        account_id = str(uuid.uuid4())
        dek = crypto.new_key()
        clean_pii = {k: (pii or {}).get(k) for k in PII_FIELDS}
        wrapped = crypto.seal(kek, dek, aad=f"dek:{account_id}".encode())
        pii_ct = crypto.seal_json(dek, clean_pii, aad=f"pii:{account_id}".encode())
        subject_uid = crypto.new_subject_uid()
        now = iso_utc(now_utc())
        with self.db.tx() as c:
            c.execute("INSERT INTO accounts VALUES (?,?,?,?,?,?,?,?)",
                      (account_id, login_hash, salt, params, wrapped, pii_ct, method, now))
            c.execute("INSERT INTO subject_keys VALUES (?,?,?)", (account_id, subject_uid, now))
        return self._new_session(account_id, subject_uid, dek)

    # ---------- unlock ----------
    def login_password(self, login: str, password: str) -> Session:
        row = self._account_row(login, "password")
        kek = crypto.kek_from_password(password, row["kdf_salt"], json.loads(row["kdf_params"]))
        return self._unlock(row, kek)

    def login_passkey(self, login: str, prf_output: bytes) -> Session:
        row = self._account_row(login, "passkey")
        return self._unlock(row, crypto.kek_from_passkey_prf(prf_output, row["kdf_salt"]))

    def _account_row(self, login, method):
        row = self.db.one("SELECT * FROM accounts WHERE login_hash=?", (self.pepper.login_hash(login),))
        if row is None or row["auth_method"] != method:
            raise AuthError("invalid credentials")
        return row

    def _unlock(self, row, kek) -> Session:
        try:
            dek = crypto.open_sealed(kek, row["wrapped_dek"], aad=f"dek:{row['account_id']}".encode())
        except Exception as e:  # InvalidTag
            raise AuthError("invalid credentials") from e
        sk = self.db.one("SELECT subject_uid FROM subject_keys WHERE account_id=?", (row["account_id"],))
        return self._new_session(row["account_id"], sk["subject_uid"], dek)

    def _new_session(self, account_id, subject_uid, dek) -> Session:
        s = Session(secrets.token_urlsafe(32), account_id, subject_uid, dek, time.time() + SESSION_TTL_S)
        self._sessions[s.token] = s
        return s

    def derive_session(self, s: Session) -> Session:
        """A second session for the same unlocked account (a paired phone). It ends on its own
        timer, and locking the vault from the computer does not end it."""
        return self._new_session(s.account_id, s.subject_uid, s.dek)

    def session(self, token: str | None) -> Session:
        s = self._sessions.get(token or "")
        if s is None or s.expires_at < time.time():
            self._sessions.pop(token or "", None)
            raise AuthError("locked")
        return s

    def lock(self, token: str):
        self._sessions.pop(token, None)

    # ---------- PII + secrets ----------
    def read_pii(self, s: Session) -> dict:
        row = self.db.one("SELECT pii_ct FROM accounts WHERE account_id=?", (s.account_id,))
        return crypto.open_json(s.dek, row["pii_ct"], aad=f"pii:{s.account_id}".encode())

    def seal_secrets(self, s: Session, connection_id: str, secrets_obj: dict) -> bytes:
        return crypto.seal_json(s.dek, secrets_obj, aad=f"conn:{connection_id}".encode())

    def open_secrets(self, s: Session, connection_id: str, blob: bytes | None) -> dict:
        if not blob:
            return {}
        return crypto.open_json(s.dek, blob, aad=f"conn:{connection_id}".encode())

    def device_pseudonym(self, s: Session, device_id: str) -> str:
        return crypto.pseudonym(s.dek, device_id, "device")

    def erase_account(self, s: Session):
        """Right to erasure inside Tier 1. Tier 2 is told via a subject withdrawal packet (see egress)."""
        self.db.x("DELETE FROM accounts WHERE account_id=?", (s.account_id,))
        self.lock(s.token)
