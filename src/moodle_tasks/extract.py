"""Texto de los anexos descargados, para que el agente lea la consigna sin abrir el archivo."""

import re
import threading
import zipfile
from collections import OrderedDict
from pathlib import Path
from xml.etree import ElementTree as ET

MAX_FILE_CHARS = 15_000
MAX_SOURCE_BYTES = 30 * 1024 * 1024
# DOCX y PPTX son ZIP: 30 MB comprimidos pueden ocupar varios GB al leerlos. zipfile nunca entrega más que el
# tamaño declarado de cada parte, así que sumar esos tamaños antes de abrirlo acota la memoria.
MAX_UNPACKED_BYTES = 200 * 1024 * 1024
ZIP_SUFFIXES = frozenset({".docx", ".pptx"})
PLAIN_SUFFIXES = frozenset({".txt", ".md", ".csv", ".json", ".xml", ".html", ".py", ".java", ".js", ".ts", ".sql",
                            ".c", ".cpp", ".h", ".cs", ".php", ".yml", ".yaml"})
# Texto ya extraído, por ruta, fecha de modificación y tamaño: leer un material por tramos (next_offset) no vuelve
# a abrir el PDF entero en cada llamada, y un archivo que cambia tiene otra clave.
CACHE_FILES = 16
CACHE_CHARS = 8_000_000
DRAWING_TEXT = "{http://schemas.openxmlformats.org/drawingml/2006/main}t"
DRAWING_PARAGRAPH = "{http://schemas.openxmlformats.org/drawingml/2006/main}p"


def _pdf(path: Path) -> str:
    from pypdf import PdfReader

    return "\n\n".join((page.extract_text() or "").strip() for page in PdfReader(str(path)).pages)


def _docx(path: Path) -> str:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = Document(str(path))
    parts: list[str] = []
    # En el orden del documento: una tabla entre dos párrafos se lee donde está.
    for child in document.element.body.iterchildren():
        if child.tag.endswith("}p"):
            parts.append(Paragraph(child, document).text)
        elif child.tag.endswith("}tbl"):
            for row in Table(child, document).rows:
                cells = list(dict.fromkeys(" ".join(cell.text.split()) for cell in row.cells))
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def _pptx(path: Path) -> str:
    slides: list[str] = []
    with zipfile.ZipFile(path) as archive:
        names = sorted((name for name in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)),
                       key=lambda name: int(re.search(r"\d+", name.rsplit("/", 1)[-1]).group()))
        for index, name in enumerate(names, start=1):
            root = ET.fromstring(archive.read(name))
            lines = ["".join(node.text or "" for node in paragraph.iter(DRAWING_TEXT))
                     for paragraph in root.iter(DRAWING_PARAGRAPH)]
            slides.append(f"[Diapositiva {index}]\n" + "\n".join(line for line in lines if line.strip()))
    return "\n\n".join(slides)


def unpacked_size(path: Path) -> int:
    """Bytes que ocupan, ya descomprimidas, todas las partes de un DOCX o PPTX."""
    with zipfile.ZipFile(path) as archive:
        return sum(info.file_size for info in archive.infolist())


def _plain(path: Path) -> str:
    return path.read_bytes().decode("utf-8", "replace")


READERS = {".pdf": _pdf, ".docx": _docx, ".pptx": _pptx, **{suffix: _plain for suffix in PLAIN_SUFFIXES}}

_cache: OrderedDict[tuple[str, int, int], str] = OrderedDict()
_cache_lock = threading.Lock()


class FileTooBig(ValueError):
    """El archivo, o su contenido descomprimido, supera el límite para extraer su texto."""


def _text(path: Path, suffix: str, reader) -> str:
    """Texto normalizado del archivo; desde la caché si no cambió desde la última lectura."""
    stat = path.stat()
    if stat.st_size > MAX_SOURCE_BYTES:
        raise FileTooBig
    key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    if suffix in ZIP_SUFFIXES and unpacked_size(path) > MAX_UNPACKED_BYTES:
        raise FileTooBig
    text = re.sub(r"[ \t\f\v]+", " ", reader(path).replace("\x00", ""))
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    with _cache_lock:
        _cache[key] = text
        while len(_cache) > CACHE_FILES or sum(len(value) for value in _cache.values()) > CACHE_CHARS:
            _cache.popitem(last=False)
    return text


def extract_text(path: Path, max_chars: int = MAX_FILE_CHARS, offset: int = 0) -> dict:
    """Campos de texto para el resultado de una descarga; vacío si el formato no tiene texto legible aquí.

    El texto es material de la actividad: se entrega tal cual, recortado a max_chars desde offset (un
    material largo se lee por tramos).
    """
    suffix = path.suffix.lower()
    reader = READERS.get(suffix)
    if reader is None:
        return {}
    try:
        text = _text(path, suffix, reader)
    except FileTooBig:
        return {"text_error": "El archivo es demasiado grande para extraer su texto; ábrelo desde su ruta."}
    except Exception:
        return {"text_error": "No se pudo extraer el texto; abre el archivo desde su ruta."}
    if not text:
        return {"text_error": "El archivo no contiene texto extraíble (puede ser un documento escaneado)."}
    if max_chars <= 0:
        return {"text_chars": len(text), "text_truncated": True}
    result: dict = {"text": text[offset:offset + max_chars], "text_chars": len(text)}
    if len(text) > offset + max_chars:
        result["text_truncated"] = True
    return result
