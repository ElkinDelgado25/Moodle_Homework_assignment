"""Herramientas de los entregables: datos de portada, generar el DOCX y el PDF con portada ULEAM y APA 7, y
verificar un documento hecho fuera del servidor."""

import secrets
import shutil
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from pydantic import BeforeValidator, Field

from .delivery import copy_pair, finish_delivery as copy_and_open_delivery, open_file, prepare_workspace
from .document_model import COVER_FIELDS, CoverFields, DeliveryDocument
from .downloads import delivery_directory
from .listing import course_name
from .paths import resolve_destination_directory
from .profile import load_profile, remember_teacher, subject_key
from .server_base import (
    _B,
    _I,
    _S,
    _SN,
    _STRINGS,
    LOCAL,
    LOCAL_READONLY,
    Result,
    StrictId,
    ToolsBase,
    _array,
    _digits,
    _object,
)
from .storage import user_config_dir
from .verification import DocumentCheckError, check_delivery_pair

DOCUMENT_CONTENT_POLICY = (
    "Práctica con repositorio: desarrollo y enlace del proyecto, sin citas ni referencias salvo que la consigna o el "
    "usuario las pidan. El tutorial del docente es material de entrada, no una referencia ni el repositorio del "
    "estudiante. Confirma la URL del repositorio realmente trabajado (git remote y gh repo view --json url,nameWithOwner); "
    "nunca la deduzcas de una carpeta o del título, distingue el fork del tutorial y escríbela exacta como texto y enlace. "
    "Si no puedes confirmarla, dilo y pide el enlace. Las incidencias de Git o de preparación van en la conversación, no "
    "en el documento, salvo que la consigna las pida. Trabajos con bibliografía: citas autor-fecha y referencias APA "
    "verificadas; no inventes fuentes."
)

MAX_DRAFTS = 8


def spanish_defaults(profile: dict) -> dict[str, Any]:
    """El perfil con los mismos nombres que cover, sea cual sea la versión que lo guardó."""
    defaults: dict[str, Any] = {}
    for field, keys in (("materia", ("materia", "subject")), ("nombre_docente", ("nombre_docente", "teacher")),
                        ("carrera", ("carrera", "degree")), ("curso", ("curso", "class_group")),
                        ("anio", ("anio", "year"))):
        value = next((profile[key] for key in keys if profile.get(key)), None)
        if value:
            defaults[field] = value
    students = profile.get("estudiantes")
    if students:
        defaults["estudiantes"] = students
    if profile.get("teachers"):
        defaults["docentes_por_materia"] = profile["teachers"]
    if profile.get("courses"):
        defaults["materias_verificadas"] = [course_name(course) for course in profile["courses"]]
    return defaults


FILES = _array(name=_S, path=_S, download_url=_S)

OUTPUT_SCHEMAS: dict[str, dict[str, Any]] = {
    "get_document_template": _object(template_path=_S, download_url=_S, fields=_STRINGS,
                                     local_defaults={"type": "object"}, content_policy=_S),
    "build_delivery_document": _object(
        status={"enum": ["ok", "missing_cover_fields"]}, docx_path=_SN, pdf_path=_SN, draft_id=_S,
        missing_cover_fields=_STRINGS, known_cover={"type": "object"}, cover={"type": "object"}, pages=_I,
        warnings=_STRINGS, files=FILES),
    "finish_delivery": _object(docx_path=_S, pdf_path=_S, opened=_B, checks={"type": "object"}, files=FILES),
}


class DocumentTools(ToolsBase):
    """Entregables: portada y formato, generación con borradores en memoria y verificación de un par propio."""

    def profile_dir(self) -> Path:
        """Dónde vive document_profile.json: la configuración local, o en remoto una carpeta propia de cada usuario."""
        return self.files_root / "perfil" if self.files_root is not None else user_config_dir()

    def document_template(self) -> dict[str, Any]:
        assets = Path(__file__).resolve().parent / "assets"
        try:
            defaults = spanish_defaults(load_profile(self.profile_dir()))
        except (ValueError, OSError):
            raise ValueError("No se pudo leer el perfil local de portada document_profile.json. Corrige su formato "
                             "antes de generar el documento.") from None
        template = assets / "academic-cover.docx"
        extra: dict[str, Any] = {}
        if self.files_root is not None:
            # Remoto: la plantilla del paquete no es accesible; se deja una copia en la carpeta del usuario.
            copy = self.files_root / "plantillas" / template.name
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(template, copy)
            shown = self.expose_files({"name": template.name, "path": str(copy)})
            template, extra = shown["path"], {"download_url": shown["download_url"]}
        return {**extra, "template_path": str(template),
                "fields": ["titulo", *COVER_FIELDS],
                "local_defaults": defaults,
                "formatting": {"standard": "APA 7", "font": "Times New Roman", "font_size_pt": 12,
                               "margins_cm": 2.54, "line_spacing": 2, "first_line_indent_cm": 1.27,
                               "references_hanging_indent_cm": 1.27},
                "content_policy": DOCUMENT_CONTENT_POLICY,
                "instructions": ("Usa build_delivery_document: aplica esta portada y el formato automáticamente; "
                                 "local_defaults ya usa los nombres de cover y el docente guardado solo vale para su materia. "
                                 "La plantilla (campos {{campo}}) solo hace falta si el usuario pide editar un documento "
                                 "propio; en ese caso verifica y copia el resultado con finish_delivery.")}

    def keep_draft(self, document: DeliveryDocument) -> str:
        identifier = secrets.token_hex(4)
        self.drafts[identifier] = document
        while len(self.drafts) > MAX_DRAFTS:
            self.drafts.popitem(last=False)
        return identifier

    def build_task(self, document: DeliveryDocument | None, cover: CoverFields | None, draft_id: str | None,
                   assignment_id: int | None, destination_directory: str | None, file_name: str | None,
                   open_pdf: bool, pdf_engine: str) -> dict[str, Any]:
        # python-docx y fpdf2 solo se cargan al generar un entregable: el arranque de serve no los paga.
        from .document import MissingCoverFields, build_delivery, cover_values

        if document is None:
            if not draft_id:
                raise ValueError("Indica document (el contenido) o el draft_id de un intento anterior.")
            document = self.drafts.get(draft_id)
            if document is None:
                raise ValueError("Ese draft_id ya no está disponible (el servidor se reinició o es antiguo); envía "
                                 "document de nuevo.")
            self.drafts.move_to_end(draft_id)
        else:
            draft_id = self.keep_draft(document)
        cover = cover or CoverFields()
        warnings: list[str] = []
        try:
            profile = load_profile(self.profile_dir())
        except (ValueError, OSError):
            profile = {}
            warnings.append("No se pudo leer document_profile.json; se usaron solo los datos indicados.")
        course = (self.known_tasks.get(assignment_id) or {}).get("course") if assignment_id is not None else None
        if assignment_id is not None and not course and not cover.materia:
            warnings.append("No se conoce la materia de esa tarea en esta sesión; llama antes a get_assignment o "
                            "indica cover.materia.")
        try:
            values = cover_values(cover, profile, course, warnings)
        except MissingCoverFields as error:
            return {"status": "missing_cover_fields", "missing_cover_fields": error.fields, "known_cover": error.known,
                    "draft_id": draft_id, "docx_path": None, "pdf_path": None, "warnings": warnings,
                    "message": ("Pide al usuario solo estos datos de portada (no los inventes) y vuelve a llamar con "
                                "draft_id y cover; no reenvíes document.")}
        courses = {subject_key(name) for item in profile.get("courses") or [] for name in (item, course_name(item))}
        if courses and subject_key(values["materia"]) not in courses:
            warnings.append("La materia no coincide con ninguna de las materias verificadas del perfil.")
        destination = resolve_destination_directory(destination_directory or str(delivery_directory()))
        workspace = prepare_workspace()
        try:
            built = build_delivery(document, values, workspace, file_name or document.title, pdf_engine)
            checks = check_delivery_pair(built["docx"], built["pdf"])
            if not checks["ok"]:
                raise DocumentCheckError("El documento generado no pasó la verificación: " + " ".join(checks["errors"]))
            final_docx, final_pdf = copy_pair(built["docx"], built["pdf"], destination)
        finally:
            shutil.rmtree(workspace, ignore_errors=True)
        if cover.nombre_docente:
            # El docente indicado queda guardado para esa materia: la próxima tarea suya no lo vuelve a pedir.
            remember_teacher(values["materia"], values["nombre_docente"], self.profile_dir())
        # En remoto no hay escritorio donde abrir nada: el usuario recibe los enlaces de descarga.
        opened = open_file(final_pdf) if open_pdf and self.files is None else False
        return {"status": "ok", **self.delivered(final_docx, final_pdf), "draft_id": draft_id,
                "cover": values, "pages": checks["pages"], "pdf_engine": built["engine"], "opened": opened,
                "hyperlinks": checks["hyperlinks"], "tables": built["tables"], "figures": built["figures"],
                "warnings": built["warnings"] + checks["warnings"] + warnings}

    def delivered(self, docx: Path, pdf: Path) -> dict[str, Any]:
        """docx_path y pdf_path (relativas a la carpeta del usuario en remoto) y, en remoto, files con download_url."""
        result: dict[str, Any] = {"docx_path": self.shown_path(docx), "pdf_path": self.shown_path(pdf)}
        if self.files is not None:
            result["files"] = self.expose_files([{"name": path.name, "path": str(path)} for path in (docx, pdf)])
        return result

    def finish_task(self, docx_path: str, pdf_path: str, destination_directory: str, open_pdf: bool) -> dict[str, Any]:
        result = copy_and_open_delivery(docx_path, pdf_path, destination_directory,
                                        open_pdf=open_pdf and self.files is None)
        return {**result, **self.delivered(Path(result["docx_path"]), Path(result["pdf_path"]))}


def register(server: MCPServer, tools: DocumentTools) -> None:
    """Publica las herramientas de los entregables."""

    @server.tool(title="Portada y formato del entregable", annotations=LOCAL_READONLY, structured_output=True)
    async def get_document_template() -> Result:
        """Datos de portada guardados (estudiantes, materia, docentes por materia), formato APA 7 y política de contenido para el entregable. No genera archivos."""
        return await tools.run("get_document_template", tools.document_template, moodle=False)

    @server.tool(title="Generar el entregable", annotations=LOCAL, structured_output=True)
    async def build_delivery_document(
        document: Annotated[DeliveryDocument | None, Field(description="Contenido del informe; omítelo solo al reintentar con draft_id.")] = None,
        cover: Annotated[CoverFields | None, Field(description="Datos de portada; lo que falte sale del perfil guardado.")] = None,
        draft_id: Annotated[str | None, Field(min_length=1, max_length=32, description="Reutiliza el document de un intento anterior (p. ej. tras missing_cover_fields).")] = None,
        assignment_id: Annotated[StrictId | None, BeforeValidator(_digits), Field(description="Tarea a la que pertenece: su materia va a la portada.")] = None,
        destination_directory: Annotated[str | None, Field(min_length=1, max_length=4096, description="Carpeta final absoluta; por defecto ~/Documentos o ~/Documents.")] = None,
        file_name: Annotated[str | None, Field(min_length=1, max_length=150, description="Nombre base sin extensión; por defecto el título.")] = None,
        open_pdf: Annotated[bool, Field(description="Abre el PDF al terminar.")] = True,
        pdf_engine: Literal["auto", "builtin", "libreoffice"] = "auto",
    ) -> Result:
        """Genera el entregable: DOCX editable (Word/WPS) y su PDF con portada ULEAM y APA 7. Tú redactas el contenido real en document; el servidor pone portada y formato, verifica el resultado y no sobrescribe archivos. Práctica con repositorio: sin citas ni referencias salvo que se pidan; el enlace de GitHub es la URL confirmada (gh repo view --json url) escrita tal cual. No inventes resultados ni fuentes."""
        return await tools.run("build_delivery_document", tools.build_task, document, cover, draft_id, assignment_id,
                               destination_directory, file_name, open_pdf, pdf_engine, moodle=False)

    @server.tool(title="Verificar un documento propio", annotations=LOCAL, structured_output=True)
    async def finish_delivery(
        docx_path: Annotated[str, Field(min_length=1, max_length=4096, description="Ruta absoluta del DOCX ya creado.")],
        pdf_path: Annotated[str, Field(min_length=1, max_length=4096, description="Ruta absoluta del PDF exportado desde ese DOCX.")],
        destination_directory: Annotated[str, Field(min_length=1, max_length=4096, description="Carpeta final absoluta.")],
        open_pdf: Annotated[bool, Field(description="Abre el PDF al terminar.")] = True,
    ) -> Result:
        """Solo para documentos hechos fuera de build_delivery_document: verifica el DOCX y su PDF (mismo nombre, sin campos {{...}}, PDF legible), los copia sin sobrescribir y abre el PDF."""
        return await tools.run("finish_delivery", tools.finish_task, docx_path, pdf_path, destination_directory,
                               open_pdf, moodle=False)
