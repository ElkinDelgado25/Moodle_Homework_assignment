"""Archivos del modo remoto: enlaces de descarga firmados y limpieza de las carpetas de cada usuario.

Un usuario de claude.ai no puede abrir rutas del servidor: cada archivo que una herramienta crea se entrega como un
enlace `MOODLE_PUBLIC_URL/files/<token>`. El token es la credencial (se abre en el navegador, sin bearer): lleva la
carpeta del usuario, la ruta relativa a ella y la expiración, firmados con HMAC-SHA256 con una clave derivada de
MOODLE_SERVER_SECRET_KEY distinta de la que cifra las contraseñas.
"""

import base64
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .delivery import cleanup_workspaces
from .paths import PRIVATE_FOLDERS

logger = logging.getLogger("moodle_tasks.remote")

LINK_SECONDS = 24 * 3600
FILE_MAX_AGE_SECONDS = 7 * 24 * 3600
CLEANUP_INTERVAL_SECONDS = 3600
FOLDER_PATTERN = re.compile(r"[0-9a-f]{32}")
# Carpetas del usuario cuyo contenido caduca; sessions y libreoffice-profile no se tocan.
EXPIRING_FOLDERS = ("Moodle", "entregas", "plantillas")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


@dataclass(frozen=True)
class FileLinks:
    """Firma y comprueba los enlaces de descarga de todo el servidor."""

    secret: str
    public_url: str

    @property
    def key(self) -> bytes:
        return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"moodle-mcp-remote", info=b"file-links").derive(
            self.secret.strip().encode("utf-8"))

    def _mac(self, payload: str) -> str:
        return _b64(hmac.new(self.key, payload.encode("ascii"), hashlib.sha256).digest())

    def sign(self, folder: str, relative: str, now: float | None = None, seconds: int = LINK_SECONDS) -> str:
        body = json.dumps({"f": folder, "p": relative, "e": int((now or time.time()) + seconds)},
                          separators=(",", ":"), ensure_ascii=False)
        payload = _b64(body.encode("utf-8"))
        return f"{payload}.{self._mac(payload)}"

    def url(self, folder: str, relative: str) -> str:
        return f"{self.public_url}/files/{self.sign(folder, relative)}"

    def verify(self, token: str, now: float | None = None) -> tuple[str, str] | None:
        """(carpeta del usuario, ruta relativa) si el token es auténtico y no ha caducado; si no, None."""
        try:
            payload, mac = token.split(".")
            if not hmac.compare_digest(self._mac(payload), mac):
                return None
            data = json.loads(_unb64(payload))
            folder, relative, expires = data["f"], data["p"], data["e"]
            if not (isinstance(folder, str) and isinstance(relative, str) and isinstance(expires, int)):
                return None
        except (ValueError, KeyError, TypeError, UnicodeError):
            return None
        if (now or time.time()) > expires or not FOLDER_PATTERN.fullmatch(folder):
            return None
        return folder, relative

    def for_user(self, folder: str, root: Path) -> "UserFiles":
        return UserFiles(self, folder, root)


@dataclass(frozen=True)
class UserFiles:
    """Los archivos de un usuario: rutas relativas a su carpeta y sus enlaces de descarga."""

    links: FileLinks
    folder: str
    root: Path

    def relative(self, path: str | Path) -> str | None:
        """Ruta de path relativa a la carpeta del usuario, o None si cae fuera de ella."""
        try:
            return Path(os.path.realpath(path)).relative_to(os.path.realpath(self.root)).as_posix()
        except ValueError:
            return None

    def url(self, path: str | Path) -> str | None:
        relative = self.relative(path)
        return self.links.url(self.folder, relative) if relative else None


def resolve_download(links: FileLinks, data_dir: Path, token: str, now: float | None = None) -> Path | None:
    """Archivo al que da derecho el token, o None. Nunca sale de la carpeta del usuario (.., enlaces simbólicos)."""
    verified = links.verify(token, now)
    if verified is None:
        return None
    folder, relative = verified
    parts = Path(relative).parts
    if (not parts or Path(relative).is_absolute() or ".." in parts or "\x00" in relative
            or parts[0] in PRIVATE_FOLDERS):
        return None
    root = Path(os.path.realpath(data_dir / "users" / folder))
    target = Path(os.path.realpath(root / relative))
    if root not in target.parents or not target.is_file():
        return None
    return target


# Tipos MIME explícitos: mimetypes depende de /etc/mime.types o del registro de Windows, que en Arch, en contenedores
# mínimos y en Windows no conocen .docx y otros formatos de Office (saldría application/octet-stream).
MEDIA_TYPES = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".pdf": "application/pdf",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".ppt": "application/vnd.ms-powerpoint",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".odp": "application/vnd.oasis.opendocument.presentation",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".zip": "application/zip",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".json": "application/json",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
}


def media_type(name: str) -> str:
    """Tipo MIME por extensión: primero el mapa propio, luego el sistema y, al final, application/octet-stream."""
    suffix = Path(name).suffix.lower()
    return MEDIA_TYPES.get(suffix) or mimetypes.guess_type(name)[0] or "application/octet-stream"


def content_disposition(name: str) -> str:
    fallback = re.sub(r'[^A-Za-z0-9._ -]', "_", name) or "archivo"
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(name, safe='')}"


def _expire_folder(folder: Path, limit: float) -> int:
    """Borra los archivos de folder con más de cierta edad (sin seguir enlaces) y las carpetas que queden vacías."""
    removed = 0
    if folder.is_symlink() or not folder.is_dir():
        return 0
    for current, directories, names in os.walk(folder, topdown=False, followlinks=False):
        for name in names:
            path = Path(current) / name
            try:
                if path.lstat().st_mtime < limit:
                    path.unlink()
                    removed += 1
            except OSError:
                continue
        for name in directories:
            path = Path(current) / name
            try:
                if path.is_symlink():
                    if path.lstat().st_mtime < limit:
                        path.unlink()
                elif not any(path.iterdir()):
                    path.rmdir()
            except OSError:
                continue
    return removed


def cleanup_user_files(user_root: Path, now: float | None = None) -> int:
    """Borra borradores y archivos descargados o entregados con más de 7 días de la carpeta de un usuario."""
    moment = now or time.time()
    removed = cleanup_workspaces(moment, user_root)
    for name in EXPIRING_FOLDERS:
        removed += _expire_folder(user_root / name, moment - FILE_MAX_AGE_SECONDS)
    return removed


def cleanup_all(data_dir: Path, now: float | None = None) -> int:
    users = data_dir / "users"
    if users.is_symlink() or not users.is_dir():
        return 0
    removed = 0
    for child in users.iterdir():
        if FOLDER_PATTERN.fullmatch(child.name) and child.is_dir() and not child.is_symlink():
            removed += cleanup_user_files(child, now)
    return removed


def start_cleanup(data_dir: Path, interval: float = CLEANUP_INTERVAL_SECONDS) -> Callable[[], None]:
    """Limpieza al arrancar y cada hora en un hilo propio. Devuelve la función que la detiene."""
    stop = threading.Event()

    def loop() -> None:
        while not stop.is_set():
            try:
                removed = cleanup_all(data_dir)
                if removed:
                    logger.info("limpieza: %d archivos caducados borrados", removed)
            except Exception:
                logger.exception("fallo en la limpieza de archivos")
            stop.wait(interval)

    threading.Thread(target=loop, name="moodle-file-cleanup", daemon=True).start()
    return stop.set


__all__ = ["FileLinks", "UserFiles", "resolve_download", "content_disposition", "cleanup_user_files", "cleanup_all",
           "start_cleanup"]
