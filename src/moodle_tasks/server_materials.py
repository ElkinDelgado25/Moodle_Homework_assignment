"""Herramientas del material de estudio: listar lo que publicó el docente y leer un material, la última clase
de una materia o una unidad entera."""

import time
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from pydantic import BeforeValidator, Field

from . import session
from .downloads import materials_directory
from .materials import (
    MAX_MATERIAL_CHARS,
    course_materials,
    latest_class,
    latest_class_candidates,
    material_dates,
    read_material,
    section_materials,
)
from .paths import resolve_destination_directory
from .server_base import (
    _B,
    _I,
    _OBJECTS,
    _S,
    DOWNLOAD,
    MATERIAL_CACHE_SECONDS,
    READONLY,
    Result,
    ToolsBase,
    _array,
    _digits,
    _object,
    describe_error,
    reporter,
)

MAX_SECTION_MATERIALS = 12     # materiales de una unidad leídos en una llamada


OUTPUT_SCHEMAS: dict[str, dict[str, Any]] = {
    "list_course_materials": _object(
        course_id=_I, course=_S, message=_S, courses=_array(course_id=_I, name=_S),
        materials=_array(name=_S, kind=_S, section=_S, url=_S)),
    "read_course_material": _object(
        url=_S, kind=_S, content=_S, next_offset=_I, text_error=_S, error=_S, incomplete=_B,
        files=_array(name=_S, path=_S, download_url=_S, text=_S, text_error=_S), errors=_OBJECTS, course=_S, latest_basis=_S,
        note=_S, materials=_OBJECTS),
}


class MaterialTools(ToolsBase):
    """Material de estudio de una materia, con su índice y sus fechas guardados unos minutos en memoria."""

    def course_index(self, page, settings, course_id: str, with_dates: bool) -> list[dict]:
        """Material de la materia (y, si se pide, la fecha de cada archivo), guardado unos minutos en memoria:
        Moodle atiende una petición a la vez por sesión y cada fecha cuesta casi un segundo."""
        cached = self.material_cache.get(course_id)
        fresh = cached is not None and time.monotonic() - cached[0] < MATERIAL_CACHE_SECONDS
        materials = [dict(item) for item in cached[2]] if fresh else course_materials(page, settings, course_id)
        dated = fresh and cached[1]
        if with_dates and not dated:
            readable = latest_class_candidates(materials)
            files = [item for item in readable if item["kind"] == "resource"]
            self.service_page(page, settings)
            for item, uploaded_at in zip(files, material_dates(page, files), strict=True):
                if uploaded_at:
                    item["uploaded_at"] = uploaded_at
            dated = True
        if not fresh or dated != cached[1]:
            self.material_cache[course_id] = (time.monotonic(), dated, [dict(item) for item in materials])
        return materials

    def remember_materials(self, materials: list[dict], course: str) -> None:
        for item in materials:
            self.known_materials[item["url"]] = {"title": item["name"], "course": course}
        while len(self.known_materials) > 2000:
            self.known_materials.pop(next(iter(self.known_materials)))

    def clean_read(self, result: dict[str, Any]) -> dict[str, Any]:
        """Errores de lectura sin credenciales, como en el resto de herramientas."""
        for key in ("error", "text_error"):
            if key in result:
                result[key] = self.safe_error(result[key])
        result["errors"] = [{**item, "error": self.safe_error(item["error"])} for item in result.get("errors", [])]
        return result

    def list_materials(self, course: str | None) -> dict[str, Any]:
        settings = self.config()
        with session.moodle_page(settings) as (_, page):
            choice = self.course_choice(page, settings, course)
            if isinstance(choice, dict):
                return choice
            course_id, name = choice
            materials = self.course_index(page, settings, course_id, with_dates=False)
        self.remember_materials(materials, name)
        return {"course_id": int(course_id), "course": name, "material_count": len(materials), "materials": materials,
                "next_step": "Lee cada material que necesites con read_course_material(url).",
                "coverage": ("Material de /course/resources.php: archivos, carpetas, páginas, libros y enlaces. "
                             "Los enlaces escritos dentro de etiquetas o secciones no aparecen.")}

    def read_course_material(self, url: str | None, course: str | None, section: str | None, offset: int,
                             progress) -> dict[str, Any]:
        if bool(url) == bool(course):
            raise ValueError("Indica url (un material) o course (su última clase o una unidad), no ambos.")
        if section and not course:
            raise ValueError("section va con course: la unidad de esa materia.")
        if course is not None and offset:
            raise ValueError("offset solo sirve con url: continúa cada material con su url y su next_offset.")
        if course is not None:
            return self.read_course_selection(course, section, progress)
        settings = self.config()
        known = self.known_materials.get(url.split("#", 1)[0]) or {}
        directory = resolve_destination_directory(str(materials_directory(known.get("course"))))
        with session.moodle_page(settings) as (browser, page):
            result = read_material(browser, page, settings, url, directory, offset, progress)
        if known.get("title"):
            result["title"] = known["title"]
        if known.get("course"):
            result["course"] = known["course"]
        return self.expose_files(self.clean_read(result))

    def read_course_selection(self, course: str, section: str | None, progress) -> dict[str, Any]:
        """La última clase de una materia («resume la última clase de X») o una unidad entera («guía de la
        unidad 2»), elegida y leída en una llamada."""
        settings = self.config()
        with session.moodle_page(settings) as (browser, page):
            choice = self.course_choice(page, settings, course)
            if isinstance(choice, dict):
                return choice
            course_id, name = choice
            if progress is not None:
                progress(0, None, f"Buscando el material de {name}")
            materials = self.course_index(page, settings, course_id, with_dates=not section)
            if section:
                selected, basis = section_materials(materials, section)[:MAX_SECTION_MATERIALS], "section"
                if not selected:
                    self.remember_materials(materials, name)
                    sections = list(dict.fromkeys(item["section"] for item in materials if item["section"]))
                    return {"course_id": int(course_id), "course": name, "materials": [], "sections": sections,
                            "message": "Ninguna unidad coincide con section; elige una de sections."}
            else:
                selected, basis = latest_class(materials)
            directory = resolve_destination_directory(str(materials_directory(name)))
            share = MAX_MATERIAL_CHARS // max(1, len(selected))
            read = []
            for index, item in enumerate(selected):
                if progress is not None and len(selected) > 1:
                    progress(index, len(selected), f"Leyendo {item['name']}")
                try:
                    content = read_material(browser, page, settings, item["url"], directory, max_chars=share)
                except Exception as error:
                    content = {"error": describe_error(error, "read_course_material")[1]}
                read.append(self.expose_files(self.clean_read({**item, **content})))
        self.remember_materials(materials, name)
        notes = {
            "date": "Material subido el día más reciente (uploaded_at); es la última clase según Moodle.",
            "bulk_upload": ("El docente subió varios temas el mismo día: se tomó el último. Dile al estudiante cuál "
                            "se resumió y ofrece otro de list_course_materials si su última clase fue otra."),
            "course_order": ("Moodle no distingue las clases por fecha (todo se subió a la vez): se tomó el último "
                             "material del curso. Dile al estudiante cuál se resumió y ofrece otro de "
                             "list_course_materials si su última clase fue otra."),
            "section": ("Todo el material legible de la unidad, en el orden del curso. Para una guía de estudio: "
                        "conceptos clave por tema, ejemplos del propio material y preguntas de práctica."),
            "none": "La materia no tiene material publicado en Moodle.",
        }
        return {"course_id": int(course_id), "course": name, "latest_basis": basis, "note": notes[basis],
                "materials": read,
                "next_step": ("Resume content de cada material indicando su nombre; si uno trae next_offset, sigue "
                              "con read_course_material(url, offset).")}


def register(server: MCPServer, tools: MaterialTools) -> None:
    """Publica las herramientas del material de estudio."""

    @server.tool(title="Listar material de estudio", annotations=READONLY, structured_output=True)
    async def list_course_materials(
        course: Annotated[str | None, Field(min_length=1, max_length=200, description="Nombre (o parte) de la materia o su course_id; sin él, lista las materias.")] = None,
    ) -> Result:
        """Lista el material que el docente publicó en UNA materia (archivos, carpetas, páginas, libros, enlaces) con sección y url. No descarga."""
        return await tools.run("list_course_materials", tools.list_materials, course)

    @server.tool(title="Leer material de estudio", annotations=DOWNLOAD, structured_output=True)
    async def read_course_material(
        ctx: Context,
        url: Annotated[str | None, Field(min_length=1, max_length=2048, description="url de un material de list_course_materials.")] = None,
        course: Annotated[str | None, Field(min_length=1, max_length=200, description="Materia (nombre o course_id): lee su última clase. Alternativa a url.")] = None,
        section: Annotated[str | None, Field(min_length=1, max_length=200, description="Con course: lee toda esa unidad (p. ej. «unidad 2»), para una guía de estudio.")] = None,
        offset: Annotated[Annotated[int, Field(strict=True, ge=0, le=10_000_000)], BeforeValidator(_digits), Field(description="next_offset de la llamada anterior para seguir leyendo.")] = 0,
    ) -> Result:
        """Lee UN material (url) o la última clase de una materia (course: materials[] con latest_basis y note). Texto en content (carpeta: files[].text); guarda los archivos en ~/Documentos/Moodle/Material de estudio/<materia>. Con next_offset, repite con url y offset."""
        return await tools.run("read_course_material", tools.read_course_material, url, course, section, offset,
                               reporter(ctx))
