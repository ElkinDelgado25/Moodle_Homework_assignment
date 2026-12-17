"""Herramientas de tareas: listar, leer una tarea, comprobar si admite archivos, descargar sus anexos y subir
la entrega."""

from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from pydantic import BeforeValidator, Field

from . import session
from .assignment import read_assignment
from .availability import check_upload_availability
from .core import NO_DESCRIPTION, Assignment, is_pending
from .downloads import attachments_directory, download_attachment
from .extract import MAX_FILE_CHARS, extract_text
from .linked_content import read_linked_resources
from .listing import course_name, deadline_display, pending_table
from .main import collect_assignments
from .paths import resolve_destination_directory
from .server_base import (_B, _BN, _I, _OBJECTS, _S, _SN, _STRINGS, DOWNLOAD, READONLY, UPLOAD, Result, StrictId,
                          ToolsBase, _array, _digits, _object, describe_error, reporter)
from .uploads import upload_files, validate_upload
from .urls import assignment_view_id, moodle_path, parse_id

MAX_ATTACHMENT_TEXT = 40_000   # total por llamada de descarga

AssignmentId = Annotated[StrictId | None, BeforeValidator(_digits),
                         Field(description="Identificador numérico de la tarea en Moodle.")]
AssignmentUrl = Annotated[str | None, Field(min_length=1, max_length=2048,
                                            description="URL de Moodle de la tarea (/mod/assign/view.php?id=...); alternativa a assignment_id.")]


def assignment_id_from_reference(assignment_id: int | None, url: str | None, base_url: str) -> int:
    """Acepta el id de Moodle o el enlace de una tarea, sin navegar a otra URL."""
    if assignment_id is not None:
        if url:
            raise ValueError("Indica assignment_id o url, no ambos.")
        identifier = parse_id(assignment_id)
        if identifier is None:
            raise ValueError("El assignment_id debe ser un número entero positivo.")
        return identifier
    if not url:
        raise ValueError("Indica el assignment_id o la URL de la tarea.")
    identifier = assignment_view_id(url, base_url)
    if identifier is None:
        raise ValueError("La URL debe ser el enlace de Moodle a una tarea (mod/assign/view.php?id=...).")
    return identifier


def assignment_resources(task: Assignment, base_url: str) -> list[str]:
    """Anexos de la descripción, sus imágenes, recursos enlazados (/mod/resource redirige al archivo con
    redirect=1) y los archivos corregidos que devolvió el docente, sin repetir."""
    resources = [link["url"].split("#", 1)[0] + ("&" if "?" in link["url"] else "?") + "redirect=1"
                 for link in task.links if moodle_path(link["url"], base_url) == "/mod/resource/view.php"]
    images = [image["url"] for image in task.images
              if "pluginfile.php" in (moodle_path(image["url"], base_url) or "")]
    corrected = [item["url"] for item in (task.feedback or {}).get("files", [])]
    return list(dict.fromkeys([*(attachment["url"] for attachment in task.attachments), *images, *resources,
                               *corrected]))


OUTPUT_SCHEMAS: dict[str, dict[str, Any]] = {
    "list_assignments": _object(
        mode=_S, checked_at=_S, response_markdown=_S, has_more=_B, incomplete=_B, errors=_STRINGS, pending_count=_I,
        assignments=_array(assignment_id={"type": ["integer", "null"]}, title=_S, course=_S, due_at=_SN, submitted=_BN)),
    "get_assignment": _object(
        assignment_id=_I, title=_S, course=_S, due_at=_SN, due_display=_S, opens_at=_SN, status=_S, group=_S,
        submitted=_BN, grade=_SN, requires_submission=_BN, description=_S, description_found=_B,
        attachments=_OBJECTS, images=_OBJECTS,
        rubric=_object(description=_S, criteria=_array(criterion=_S, levels=_array(points=_S, definition=_S))),
        linked_resources=_array(url=_S, content=_S, truncated=_B, next_offset=_I, error=_S),
        linked_content_incomplete=_B,
        feedback=_object(grade=_S, graded_at=_SN, graded_by=_S, comments=_S, files=_array(name=_S, url=_S))),
    "check_assignment_upload_availability": _object(assignment_id=_I, title=_S, due_at=_SN, original_due_at=_SN,
                                                     cutoff_at=_SN, submitted=_BN, upload_available=_BN, reason=_S),
    "list_overdue_upload_availability": _object(checked_at=_S, coverage=_S, incomplete=_B, errors=_STRINGS,
                                                assignments=_array(assignment_id=_I, title=_S, course=_S, url=_S,
                                                                   due_at=_SN, cutoff_at=_SN, submitted=_BN,
                                                                   upload_available=_BN, reason=_S)),
    "download_assignment_attachments": _object(
        assignment_id=_I, destination_directory=_S, downloaded_count=_I, incomplete=_B,
        files=_array(name=_S, path=_S, reused=_B, text=_S, text_truncated=_B, text_error=_S),
        errors=_array(url=_S, error=_S)),
    "upload_assignment_files": _object(
        assignment_id=_I,
        status={"enum": ["uploaded", "already_uploaded", "blocked", "blocked_existing_files", "requires_statement",
                         "failed", "replacement_cancelled", "save_unconfirmed"]},
        complete=_B, files=_array(name=_S, status=_S, error=_S), existing_files=_STRINGS, replaced_files=_STRINGS,
        warnings=_STRINGS, errors=_STRINGS,
        submission=_object(state={"enum": ["draft", "submitted", "not_submitted", "unknown"]},
                           requires_submit_for_grading=_BN, note=_S)),
}


class AssignmentTools(ToolsBase):
    """Tareas de Moodle: listas, una tarea, anexos y subida."""

    def list_tasks(self, mode: str, limit: int | None, only_pending: bool, progress) -> dict[str, Any]:
        stats: dict = {}
        settings = self.config()
        # Se pide una fila de más para saber si el límite dejó tareas fuera.
        tasks, errors = collect_assignments(settings, mode=mode, limit=None if limit is None else limit + 1,
                                            only_pending=only_pending, stats=stats, progress=progress)
        checked_at = datetime.now().replace(microsecond=0)
        now = checked_at.isoformat()
        matching = [task for task in tasks if not only_pending or is_pending(task)]
        has_more = limit is not None and len(matching) > limit
        assignments = matching[:limit] if limit is not None else matching
        pending = [task for task in assignments if is_pending(task)]
        reviewed = stats.get("candidates_checked", len(tasks))
        # Una línea de tiempo vacía es una respuesta completa: Moodle no muestra actividades próximas.
        incomplete = bool(errors) or (not reviewed and stats.get("timeline_status") != "empty")
        rows = []
        for task in assignments:
            identifier = assignment_view_id(task.url, settings.base_url)
            self.remember_task(identifier, task)
            rows.append({"assignment_id": identifier, "title": task.title, "course": course_name(task.course),
                         "due_at": task.due_at, "submitted": task.submitted})
        return {
            # Hora local, como las fechas que muestra Moodle (due_at no lleva zona horaria).
            "checked_at": now,
            "mode": mode,
            "source": stats.get("source", "course_indexes"),
            "reviewed_count": reviewed,
            "returned_count": len(assignments),
            "pending_count": len(pending),
            "overdue_count": sum(bool(task.due_at and task.due_at < now) for task in pending),
            "has_more": has_more,
            "availability_confirmed": mode == "upcoming" and not stats.get("availability_unconfirmed"),
            "incomplete": incomplete,
            "errors": [self.safe_error(error) for error in errors],
            "coverage": stats.get("coverage", "Solo actividades revisadas; no garantiza cubrir todo Moodle."),
            "assignments": rows,
            "response_markdown": pending_table(assignments, now=checked_at, mode=mode, only_pending=only_pending,
                                               incomplete=incomplete),
        }


    def get_task(self, assignment_id: int | None, url: str | None, resource_url: str | None,
                 resource_offset: int) -> dict[str, Any]:
        settings = self.config()
        resolved_id = assignment_id_from_reference(assignment_id, url, settings.base_url)
        with session.moodle_page(settings) as (browser, page):
            task = read_assignment(page, f"{settings.base_url}/mod/assign/view.php?id={resolved_id}", settings)
            linked = read_linked_resources(browser, task.links, (settings.username, settings.password),
                                           session_page=page, config=settings, only_url=resource_url,
                                           offset=resource_offset)
        self.remember_task(resolved_id, task)
        if resource_url is not None:
            # Continuación de un enlace truncado: solo ese texto, sin repetir la tarea.
            return {"assignment_id": resolved_id, "title": task.title, **linked}
        description_found = task.content != NO_DESCRIPTION
        result = {
            "assignment_id": resolved_id, "title": task.title, "url": task.url, "course": course_name(task.course),
            "due_at": task.due_at, "due_display": deadline_display(task, datetime.now()), "opens_at": task.opens_at,
            "status": task.status, "submitted": task.submitted, "grade": task.grade,
            "requires_submission": task.requires_submission,
            "description": task.content, "description_found": description_found,
            "attachments": task.attachments, **linked,
        }
        # Solo cuando Moodle los muestra: cierre previo a una prórroga, fecha límite, grupo, estado de calificación,
        # rúbrica, imágenes y retroalimentación.
        for key, value in (("original_due_at", task.original_due_at), ("cutoff_at", task.cutoff_at),
                           ("grading_status", task.grading_status), ("group", task.group),
                           ("rubric", task.rubric), ("images", task.images), ("feedback", task.feedback)):
            if value:
                result[key] = value
        result["next_step"] = ("Para resolverla: download_assignment_attachments, redactar el desarrollo y "
                               "build_delivery_document. Para solo informar, responde con estos datos.")
        return result

    def check_upload_task(self, assignment_id: int | None, url: str | None) -> dict[str, Any]:
        settings = self.config()
        resolved_id = assignment_id_from_reference(assignment_id, url, settings.base_url)
        with session.moodle_page(settings) as (_, page):
            return check_upload_availability(page, settings, resolved_id)

    def list_overdue_uploads(self, progress) -> dict[str, Any]:
        settings = self.config()
        listed = self.list_tasks("overdue", None, False, progress)
        candidates = listed["assignments"]
        results, errors = [], list(listed["errors"])
        checked_at = datetime.now().replace(microsecond=0).isoformat()
        if candidates:
            with session.moodle_page(settings) as (_, page):
                for index, task in enumerate(candidates):
                    if progress:
                        progress(index, len(candidates), "Comprobando formularios de tareas vencidas")
                    identifier = task["assignment_id"]
                    base = {**task, "url": f"{settings.base_url}/mod/assign/view.php?id={identifier}" if identifier else ""}
                    if identifier is None:
                        results.append({**base, "upload_available": None, "reason": "No se pudo identificar la tarea."})
                        continue
                    try:
                        details = check_upload_availability(page, settings, identifier)
                        # El índice no conoce prórrogas; la fecha individual tiene prioridad.
                        if details.get("due_at") and details["due_at"] >= checked_at:
                            continue
                        results.append({**base, **details, "due_at": details.get("due_at") or task["due_at"]})
                    except Exception as error:
                        message = self.safe_error(error)
                        results.append({**base, "upload_available": None, "reason": f"No se pudo comprobar: {message}"})
        return {"checked_at": checked_at, "coverage": listed["coverage"],
                "incomplete": listed["incomplete"] or any(item["upload_available"] is None for item in results),
                "errors": errors, "assignments": results}

    def download_task(self, assignment_id: int | None, url: str | None, destination_directory: str | None,
                      include_text: bool, progress) -> dict[str, Any]:
        settings = self.config()
        resolved_id = assignment_id_from_reference(assignment_id, url, settings.base_url)
        # Una carpeta indicada se valida y crea antes de abrir el navegador.
        directory = resolve_destination_directory(destination_directory) if destination_directory else None
        if directory is not None:
            directory.mkdir(parents=True, exist_ok=True)
        files, errors = [], []
        with session.moodle_page(settings) as (_, page):
            task = read_assignment(page, f"{settings.base_url}/mod/assign/view.php?id={resolved_id}", settings)
            self.remember_task(resolved_id, task)
            if directory is None:
                # Por defecto, una carpeta por tarea: los anexos no se mezclan en Documentos.
                directory = resolve_destination_directory(str(attachments_directory(task.title)))
                directory.mkdir(parents=True, exist_ok=True)
            urls = assignment_resources(task, settings.base_url)
            for index, attachment_url in enumerate(urls):
                if progress is not None:
                    progress(index, len(urls), f"Descargando anexo {index + 1} de {len(urls)}")
                try:
                    files.append(download_attachment(page, settings, attachment_url, directory))
                except Exception as error:
                    message = describe_error(error, "download_assignment_attachments")[1]
                    errors.append({"url": attachment_url, "error": self.safe_error(message)})
        if include_text:
            remaining = MAX_ATTACHMENT_TEXT
            for item in files:
                if not isinstance(item.get("path"), str):
                    continue
                extracted = extract_text(Path(item["path"]), min(MAX_FILE_CHARS, remaining))
                remaining -= len(extracted.get("text", ""))
                item.update(extracted)
        return {"assignment_id": resolved_id, "title": task.title, "destination_directory": str(directory),
                "attachment_count": len(urls), "downloaded_count": len(files), "files": files,
                "incomplete": bool(errors), "errors": errors}

    def upload_task(self, assignment_id: int | None, url: str | None, file_paths: list[str], replace_existing: bool,
                    progress) -> dict[str, Any]:
        settings = self.config()
        resolved_id = assignment_id_from_reference(assignment_id, url, settings.base_url)
        # Los archivos se validan antes de abrir el navegador o iniciar sesión.
        validated, blocked = validate_upload(resolved_id, file_paths)
        if blocked is not None:
            return blocked
        with session.moodle_page(settings) as (_, page):
            return upload_files(page, settings, resolved_id, file_paths, replace_existing=replace_existing,
                                progress=progress, validated=validated)


def register(server: MCPServer, tools: AssignmentTools) -> None:
    """Publica las herramientas de tareas."""

    @server.tool(title="Listar tareas", annotations=READONLY, structured_output=True)
    async def list_assignments(
        ctx: Context,
        mode: Annotated[Literal["upcoming", "overdue", "all"], Field(description="upcoming: próximas abiertas (por defecto). overdue: solo si piden vencidas. all: solo si piden todas las materias, un total o una revisión completa.")] = "upcoming",
        limit: Annotated[Annotated[int, Field(strict=True, ge=1, le=200)] | None, BeforeValidator(_digits), Field(description="Máximo de filas; 5 por defecto (sin límite en all).")] = None,
        only_pending: Annotated[bool, Field(description="false incluye también las ya entregadas o calificadas.")] = True,
    ) -> Result:
        """Lista tareas de Moodle sin abrirlas. Para 'qué tareas pendientes tengo' úsala sin argumentos y muestra response_markdown tal cual."""
        effective = limit if limit is not None else (None if mode == "all" else 5)
        return await tools.run("list_assignments", tools.list_tasks, mode, effective, only_pending, reporter(ctx))

    @server.tool(title="Leer una tarea", annotations=READONLY, structured_output=True)
    async def get_assignment(
        assignment_id: AssignmentId = None,
        url: AssignmentUrl = None,
        resource_url: Annotated[str | None, Field(min_length=1, max_length=2048, description="Solo para continuar un enlace truncado: su url en linked_resources.")] = None,
        resource_offset: Annotated[Annotated[int, Field(strict=True, ge=0, le=10_000_000)], BeforeValidator(_digits), Field(description="next_offset que devolvió ese enlace.")] = 0,
    ) -> Result:
        """Lee UNA tarea: description, fechas, estado, grupo, rúbrica, anexos, imágenes, el texto de hasta cinco páginas enlazadas (linked_resources) y la retroalimentación del docente (feedback). No crea archivos ni sube entregas."""
        return await tools.run("get_assignment", tools.get_task, assignment_id, url, resource_url, resource_offset)

    @server.tool(title="Comprobar disponibilidad de subida", annotations=READONLY, structured_output=True)
    async def check_assignment_upload_availability(
        assignment_id: AssignmentId = None,
        url: AssignmentUrl = None,
    ) -> Result:
        """Comprueba si Moodle muestra un formulario habilitado para adjuntar archivos, también en tareas vencidas. upload_available=null significa que no pudo confirmarse. No sube ni guarda archivos; la disponibilidad puede cambiar."""
        return await tools.run("check_assignment_upload_availability", tools.check_upload_task, assignment_id, url)

    @server.tool(title="Buscar tareas vencidas que admiten archivos", annotations=READONLY, structured_output=True)
    async def list_overdue_upload_availability(ctx: Context) -> Result:
        """Busca todas las tareas vencidas en los cursos visibles y revisa si sus formularios admiten archivos. Incluye tareas entregadas, cerradas y no confirmadas para explicar la cobertura; presenta primero las que tienen upload_available=true. No sube ni guarda archivos."""
        return await tools.run("list_overdue_upload_availability", tools.list_overdue_uploads, reporter(ctx))

    @server.tool(title="Descargar y leer anexos", annotations=DOWNLOAD, structured_output=True)
    async def download_assignment_attachments(
        ctx: Context,
        assignment_id: AssignmentId = None,
        url: AssignmentUrl = None,
        destination_directory: Annotated[str | None, Field(min_length=1, max_length=4096, description="Carpeta absoluta; por defecto ~/Documentos/Moodle/<tarea>.")] = None,
        include_text: Annotated[bool, Field(description="Devuelve el texto de PDF, DOCX, PPTX y archivos de texto en files[].text.")] = True,
    ) -> Result:
        """Descarga los anexos de UNA tarea y sus archivos de retroalimentación con la sesión de Moodle y devuelve su texto (files[].text) para leerlos sin abrirlos. No sobrescribe ni duplica archivos idénticos; informa descargas parciales."""
        return await tools.run("download_assignment_attachments", tools.download_task, assignment_id, url,
                               destination_directory, include_text, reporter(ctx))

    @server.tool(title="Subir archivos a una tarea", annotations=UPLOAD, structured_output=True)
    async def upload_assignment_files(
        ctx: Context,
        file_paths: Annotated[list[Annotated[str, Field(min_length=1, max_length=4096)]],
                              Field(min_length=1, max_length=10, description="Rutas absolutas de los archivos finales, por ejemplo el DOCX y el PDF.")],
        assignment_id: AssignmentId = None,
        url: AssignmentUrl = None,
        replace_existing: Annotated[bool, Field(description="true solo si el usuario pidió reemplazar los archivos ya entregados.")] = False,
    ) -> Result:
        """Adjunta archivos a UNA tarea y guarda la entrega, solo si el usuario lo pidió. Valida tipo y ubicación antes de abrir Moodle; todo o nada; no reemplaza archivos salvo replace_existing=true autorizado. Nunca envía para calificar: devuelve status, submission.state y submission.note."""
        return await tools.run("upload_assignment_files", tools.upload_task, assignment_id, url, file_paths,
                               replace_existing, reporter(ctx))
