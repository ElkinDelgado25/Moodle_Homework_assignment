"""Almacén persistente del modo remoto: clientes OAuth, códigos, tokens y cuentas de Moodle cifradas.

Todo vive en un solo SQLite dentro de MOODLE_DATA_DIR. Los códigos y los tokens se guardan solo como hash
SHA-256 (un volcado de la base no sirve para entrar); la contraseña de Moodle se guarda cifrada con Fernet y una
clave derivada de MOODLE_SERVER_SECRET_KEY, que nunca se escribe en el disco.
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

CODE_SECONDS = 5 * 60
REQUEST_SECONDS = 15 * 60       # tiempo para completar el formulario de acceso
ACCESS_SECONDS = 60 * 60
REFRESH_SECONDS = 30 * 24 * 3600
MAX_CLIENTS = 5000              # el registro dinámico es público: tope para que no llene el disco

SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (client_id TEXT PRIMARY KEY, info TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS auth_requests (id_hash TEXT PRIMARY KEY, data TEXT NOT NULL, expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS auth_codes (code_hash TEXT PRIMARY KEY, data TEXT NOT NULL, expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tokens (
    token_hash TEXT PRIMARY KEY, kind TEXT NOT NULL, family TEXT NOT NULL, client_id TEXT NOT NULL,
    subject TEXT NOT NULL, scopes TEXT NOT NULL, resource TEXT, expires_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS tokens_family ON tokens (family);
CREATE INDEX IF NOT EXISTS tokens_subject ON tokens (subject);
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY, username TEXT NOT NULL, password_enc BLOB NOT NULL,
    created_at REAL NOT NULL, updated_at REAL NOT NULL);
"""


class SecretKeyError(RuntimeError):
    """Falta MOODLE_SERVER_SECRET_KEY o no sirve."""


def normalize_user(username: str) -> str:
    """Identidad estable de un usuario de Moodle: sin espacios laterales y en minúsculas."""
    return username.strip().casefold()


def user_folder(user_id: str) -> str:
    """Nombre de carpeta del usuario: un hash, para no poner el correo en el sistema de archivos."""
    return hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:32]


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def new_secret(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


@dataclass(frozen=True)
class Keys:
    """Claves derivadas del secreto del servidor, una por uso."""

    fernet: bytes
    signing: bytes

    @classmethod
    def derive(cls, secret: str | None) -> "Keys":
        secret = (secret or "").strip()
        if not secret:
            raise SecretKeyError("Falta MOODLE_SERVER_SECRET_KEY: es el secreto con el que el servidor cifra las "
                                 "contraseñas y firma los formularios. Genera uno con: "
                                 "python -c \"import secrets; print(secrets.token_urlsafe(48))\"")

        def derive(info: bytes) -> bytes:
            return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"moodle-mcp-remote", info=info).derive(
                secret.encode("utf-8"))

        return cls(fernet=base64.urlsafe_b64encode(derive(b"password-encryption")), signing=derive(b"form-signing"))

    def sign(self, message: str) -> str:
        return hmac.new(self.signing, message.encode("utf-8"), hashlib.sha256).hexdigest()

    def verify(self, message: str, signature: str) -> bool:
        return hmac.compare_digest(self.sign(message), signature or "")


class RemoteStore:
    """SQLite con un candado: las consultas son de milisegundos y se llaman desde el bucle de eventos y desde hilos."""

    def __init__(self, data_dir: Path, secret: str | None):
        self.keys = Keys.derive(secret)
        self._fernet = Fernet(self.keys.fernet)
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.data_dir / "remote.sqlite3"
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(SCHEMA)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        self.purge()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, params)

    def purge(self) -> None:
        """Borra lo vencido."""
        now = time.time()
        for table in ("auth_requests", "auth_codes", "tokens"):
            self._execute(f"DELETE FROM {table} WHERE expires_at < ?", (now,))

    # ------------------------------------------------------------- clientes OAuth

    def save_client(self, client_id: str, info: dict[str, Any]) -> bool:
        with self._lock:
            count = self._execute("SELECT COUNT(*) FROM clients").fetchone()[0]
            if count >= MAX_CLIENTS:
                return False
            self._execute("INSERT OR REPLACE INTO clients VALUES (?, ?, ?)", (client_id, json.dumps(info), time.time()))
            return True

    def get_client(self, client_id: str) -> dict[str, Any] | None:
        row = self._execute("SELECT info FROM clients WHERE client_id = ?", (client_id,)).fetchone()
        return json.loads(row["info"]) if row else None

    # ------------------------------------------------------------- peticiones y códigos

    def save_request(self, data: dict[str, Any]) -> str:
        """Guarda la petición de /authorize mientras el usuario escribe sus datos; devuelve su identificador."""
        identifier = new_secret()
        self._execute("INSERT INTO auth_requests VALUES (?, ?, ?)",
                      (hash_secret(identifier), json.dumps(data), time.time() + REQUEST_SECONDS))
        return identifier

    def get_request(self, identifier: str) -> dict[str, Any] | None:
        row = self._execute("SELECT data, expires_at FROM auth_requests WHERE id_hash = ?",
                            (hash_secret(identifier or ""),)).fetchone()
        if not row or row["expires_at"] < time.time():
            return None
        return json.loads(row["data"])

    def delete_request(self, identifier: str) -> None:
        self._execute("DELETE FROM auth_requests WHERE id_hash = ?", (hash_secret(identifier),))

    def save_code(self, code: str, data: dict[str, Any]) -> None:
        self._execute("INSERT INTO auth_codes VALUES (?, ?, ?)", (hash_secret(code), json.dumps(data), data["expires_at"]))

    def get_code(self, code: str) -> dict[str, Any] | None:
        row = self._execute("SELECT data, expires_at FROM auth_codes WHERE code_hash = ?", (hash_secret(code),)).fetchone()
        if not row or row["expires_at"] < time.time():
            return None
        return json.loads(row["data"])

    def delete_code(self, code: str) -> bool:
        """True si este llamador es quien lo consumió (un código sirve una sola vez)."""
        return self._execute("DELETE FROM auth_codes WHERE code_hash = ?", (hash_secret(code),)).rowcount > 0

    # ------------------------------------------------------------- tokens

    def issue_tokens(self, *, client_id: str, subject: str, scopes: list[str], resource: str | None,
                     family: str | None = None) -> dict[str, Any]:
        """Crea un access token y un refresh token enlazados (misma familia) y devuelve ambos en claro."""
        family = family or new_secret(12)
        now = time.time()
        access, refresh = new_secret(), new_secret()
        scope_text = json.dumps(scopes)
        with self._lock:
            for token, kind, ttl in ((access, "access", ACCESS_SECONDS), (refresh, "refresh", REFRESH_SECONDS)):
                self._execute("INSERT INTO tokens VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                              (hash_secret(token), kind, family, client_id, subject, scope_text, resource, now + ttl))
        return {"access": access, "refresh": refresh, "expires_in": ACCESS_SECONDS,
                "access_expires_at": int(now + ACCESS_SECONDS), "refresh_expires_at": int(now + REFRESH_SECONDS)}

    def get_token(self, token: str, kind: str) -> dict[str, Any] | None:
        row = self._execute("SELECT * FROM tokens WHERE token_hash = ? AND kind = ?", (hash_secret(token), kind)).fetchone()
        if not row or row["expires_at"] < time.time():
            return None
        return {**dict(row), "scopes": json.loads(row["scopes"])}

    def revoke_family(self, family: str) -> None:
        self._execute("DELETE FROM tokens WHERE family = ?", (family,))

    def revoke_user(self, user_id: str) -> None:
        self._execute("DELETE FROM tokens WHERE subject = ?", (user_id,))

    # ------------------------------------------------------------- cuentas de Moodle

    def save_user(self, username: str, password: str) -> str:
        """Guarda (o actualiza) la cuenta con la contraseña cifrada y devuelve su identidad normalizada."""
        user_id, now = normalize_user(username), time.time()
        encrypted = self._fernet.encrypt(password.encode("utf-8"))
        with self._lock:
            self._execute(
                "INSERT INTO users VALUES (?, ?, ?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET "
                "username = excluded.username, password_enc = excluded.password_enc, updated_at = excluded.updated_at",
                (user_id, username.strip(), encrypted, now, now))
        return user_id

    def get_user(self, user_id: str) -> tuple[str, str] | None:
        """(usuario tal como lo escribió, contraseña) o None; una contraseña que ya no se puede descifrar cuenta como ausente."""
        row = self._execute("SELECT username, password_enc FROM users WHERE user_id = ?", (user_id,)).fetchone()
        if not row:
            return None
        try:
            return row["username"], self._fernet.decrypt(bytes(row["password_enc"])).decode("utf-8")
        except InvalidToken:
            return None

    def delete_user(self, user_id: str) -> None:
        with self._lock:
            self._execute("DELETE FROM users WHERE user_id = ?", (user_id,))
            self.revoke_user(user_id)
