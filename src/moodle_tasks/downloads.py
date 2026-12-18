"""Descargas de anexos con las cookies del mismo contexto de Moodle."""

import hashlib
import re
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

from playwright.sync_api import Page

from .auth import login
from .config import Config
from .errors import MoodleAuthenticationError, MoodleHTTPError
from .paths import files_root, windows_reserved
from .urls import moodle_path, same_origin

MAX_ATTACHMENT_BYTES = 100 * 1024 * 1024


def documents_directory() -> Path:
    """Base de descargas y entregas: Documentos en local; en remoto, la carpeta del usuario en el servidor."""
    root = files_root()
    if root is not None:
        return root
    spanish = Path.home() / "Documentos"
    return spanish if spanish.is_dir() else Path.home() / "Documents"


def delivery_directory() -> Path:
    """Carpeta por defecto de los entregables terminados."""
    root = files_root()
    return root / "entregas" if root is not None else documents_directory()


def attachments_directory(title: str) -> Path:
    """Carpeta propia de la tarea: los anexos no se mezclan con otros archivos de Documentos."""
    folder = attachment_name(title)[:80].strip(" .") or "Tarea"
    return documents_directory() / "Moodle" / folder


def materials_directory(course: str | None) -> Path:
    """Material de estudio por materia, aparte de las carpetas de cada tarea."""
    # attachment_name lee la última parte de una ruta: «ÉTICA / DEONTOLOGÍA» no debe perder la primera mitad.
    folder = attachment_name(course.replace("/", "-"))[:80].strip(" .") if course else ""
    return documents_directory() / "Moodle" / "Material de estudio" / (folder or "Sin materia")


def attachment_name(url: str) -> str:
    name = unicodedata.normalize("NFC", unquote(urlsplit(url).path.rsplit("/", 1)[-1]))
    # Sin controles bidi ni invisibles (p. ej. "factura\u202efdp.exe") ni separadores de ruta.
    name = "".join(character for character in name if unicodedata.category(character) != "Cf")
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", name).strip(" .")
    if len(name.encode("utf-8")) > 200:
        stem, dot, suffix = name.rpartition(".")
        suffix = suffix if dot and len(suffix) <= 10 else ""
        stem = stem if suffix else name
        while len((stem + ("." + suffix if suffix else "")).encode("utf-8")) > 200:
            stem = stem[:-1]
        name = stem.rstrip(" .") + ("." + suffix if suffix else "")
    if not name:
        name = "anexo"
    if windows_reserved(name):
        name = "_" + name
    return name


def authenticated_content(page: Page, config: Config, url: str) -> tuple[bytes, str, str]:
    """Devuelve (contenido, tipo, URL final) siguiendo solo redirecciones de Moodle.

    Nunca exporta cookies al agente. La URL final es la del archivo al que redirige un recurso
    (/mod/resource), de la que sale el nombre con el que se guarda.
    """
    path = moodle_path(url, config.base_url) or ""
    if not same_origin(url, config.base_url) or not ("pluginfile.php" in path or path == "/mod/resource/view.php"):
        raise ValueError("El enlace no es un anexo del Moodle configurado.")
    for attempt in range(2):
        current = url
        expired = False
        for _ in range(10):
            if not same_origin(current, config.base_url) or "/login/" in urlsplit(current).path:
                expired = True
                break
            response = page.context.request.get(current, max_redirects=0, timeout=60_000)
            try:
                status = response.status
                if status in (301, 302, 303, 307, 308):
                    location = response.headers.get("location")
                    if not location:
                        raise RuntimeError("El anexo devolvió una redirección sin destino.")
                    current = urljoin(current, location)
                    continue
                if status in (401, 403):
                    expired = True
                    break
                if status >= 400:
                    raise MoodleHTTPError(status, current)
                content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
                declared = response.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > MAX_ATTACHMENT_BYTES:
                    raise RuntimeError("El anexo supera 100 MB; descárgalo desde Moodle.")
                body = response.body()
                if len(body) > MAX_ATTACHMENT_BYTES:
                    raise RuntimeError("El anexo supera 100 MB; descárgalo desde Moodle.")
                prefix = body[:1024].lstrip().lower()
                html = content_type in ("text/html", "application/xhtml+xml") or prefix.startswith((b"<!doctype html", b"<html"))
                if html:
                    expired = True
                    break
                if not body:
                    raise RuntimeError("Moodle devolvió un anexo vacío.")
                if (urlsplit(current).path.lower().endswith(".pdf") or content_type == "application/pdf") and not body.startswith(b"%PDF-"):
                    raise RuntimeError("Moodle no devolvió un PDF válido; el anexo no se guardó.")
                return body, content_type, current
            finally:
                response.dispose()
        if not expired:
            raise RuntimeError("Demasiadas redirecciones al descargar el anexo.")
        if attempt == 0:
            login(page, config)
    raise MoodleAuthenticationError("Moodle devolvió una página de acceso o denegó el anexo después de renovar la sesión. No se guardó como archivo.")


def download_attachment(page: Page, config: Config, url: str, directory: Path) -> dict:
    body, content_type, final_url = authenticated_content(page, config, url)
    directory.mkdir(parents=True, exist_ok=True)
    # Un recurso (/mod/resource) redirige al archivo: el nombre sale de la URL final de pluginfile.
    name = attachment_name(final_url)
    digest = hashlib.sha256(body).digest()
    for number in range(1000):
        original = Path(name)
        candidate = directory / (name if number == 0 else f"{original.stem} ({number}){original.suffix}")
        try:
            output = candidate.open("xb")
        except FileExistsError:
            # Repetir la descarga no acumula copias: un archivo idéntico ya guardado se reutiliza.
            try:
                same = (candidate.is_file() and not candidate.is_symlink() and candidate.stat().st_size == len(body)
                        and hashlib.sha256(candidate.read_bytes()).digest() == digest)
            except OSError:
                same = False
            if same:
                return {"name": candidate.name, "path": str(candidate.resolve()), "size_bytes": len(body),
                        "content_type": content_type, "source_url": url, "reused": True}
            continue
        try:
            with output:
                output.write(body)
        except BaseException:
            candidate.unlink(missing_ok=True)
            raise
        return {"name": candidate.name, "path": str(candidate.resolve()), "size_bytes": len(body),
                "content_type": content_type, "source_url": url, "reused": False}
    raise RuntimeError("Ya existen demasiados anexos con el mismo nombre en la carpeta.")
