"""Herramientas de la vida del curso: foros y avisos (leer y responder), notas, agenda, cuestionarios, grupo y
notificaciones."""

from datetime import datetime
from typing import Annotated, Any

from mcp.server import MCPServer
from pydantic import BeforeValidator, Field

from . import session
from .forums import forum_discussions, is_announcements, read_discussion, reply_to_discussion
from .grades import course_assignment_progress, course_grade_items, grades_overview
from .listing import course_name
from .moodle_api import course_activities, current_user_id
from .notifications import inbox, upcoming_events
from .people import my_group
from .quizzes import course_quizzes
from .server_base import (
    _B,
    _I,
    _OBJECTS,
    _S,
    _STRINGS,
    READONLY,
    REPLY,
    Result,
    StrictId,
    ToolsBase,
    _digits,
    _object,
    describe_error,
)
from .urls import moodle_path

ANNOUNCEMENTS_PER_COURSE = 5
ANNOUNCEMENTS_READ = 3         # avisos de una materia que se abren con su texto

CourseName = Annotated[str, Field(min_length=1, max_length=200, description="Materia: nombre (o parte) o course_id.")]
OptionalCourse = Annotated[str | None, Field(min_length=1, max_length=200, description="Materia: nombre (o parte) o course_id; sin ella, todas.")]


OUTPUT_SCHEMAS: dict[str, dict[str, Any]] = {
    "get_grades": _object(course=_S, courses=_OBJECTS, items=_OBJECTS, progress={"type": "object"}, note=_S),
    "list_calendar_events": _object(checked_at=_S, events=_OBJECTS),
    "read_forum": _object(courses=_OBJECTS, discussions=_OBJECTS, posts=_OBJECTS, can_reply=_B, incomplete=_B),
    "reply_to_forum": _object(status={"enum": ["preview", "posted", "already_posted", "closed"]}, message=_S,
                              confirmation_token=_S, post_id=_I, note=_S),
    "list_quizzes": _object(course=_S, quizzes=_OBJECTS, note=_S),
    "get_my_group": _object(course=_S, groups=_STRINGS, members=_STRINGS, teachers=_STRINGS, note=_S),
    "list_notifications": _object(notifications=_OBJECTS, unread_notifications=_I, conversations=_OBJECTS),
}


class CourseTools(ToolsBase):
    """Lo que pasa en cada materia: notas, agenda, foros, cuestionarios, grupo y mensajes."""

    def grades(self, course: str | None) -> dict[str, Any]:
        settings = self.config()
        with session.moodle_page(settings) as (_, page):
            if not course:
                return {"courses": grades_overview(page, settings),
                        "note": "Nota total actual de cada materia; grade=null: todavía sin calificaciones.",
                        "next_step": "Detalle y progreso de una materia: get_grades(course)."}
            choice = self.chosen_course(page, settings, course)
            if isinstance(choice, dict):
                return choice
            course_id, name = choice
            items = course_grade_items(page, settings, course_id)
            progress = course_assignment_progress(page, settings, course_id)
        return {"course_id": int(course_id), "course": name, "items": items, "progress": progress,
                "note": ("items: cada actividad con su peso y nota (grade=null: sin calificar). progress: tareas "
                         "entregadas, calificadas y pendientes según el índice de tareas. Moodle no registra qué "
                         "material se abrió en estas materias.")}

    def calendar(self, course: str | None) -> dict[str, Any]:
        settings = self.config()
        with session.moodle_page(settings) as (_, page):
            course_id, name = None, None
            if course:
                choice = self.chosen_course(page, settings, course)
                if isinstance(choice, dict):
                    return choice
                course_id, name = choice
            self.service_page(page, settings)
            events = upcoming_events(page, settings, course_id)
        return {"course": name, "checked_at": datetime.now().replace(microsecond=0).isoformat(), "events": events,
                "coverage": "Próximos eventos del calendario de Moodle, con el horizonte que tenga configurado."}

    def forum(self, course: str | None, url: str | None) -> dict[str, Any]:
        if course and url:
            raise ValueError("Indica course (sus avisos y foros) o url (un foro o una discusión), no ambos.")
        settings = self.config()
        with session.moodle_page(settings) as (_, page):
            if url:
                path = moodle_path(url, settings.base_url)
                if path == "/mod/forum/discuss.php":
                    return read_discussion(page, settings, url)
                if path == "/mod/forum/view.php":
                    return forum_discussions(page, settings, url)
                raise ValueError("url debe ser un foro (/mod/forum/view.php) o una discusión (/mod/forum/discuss.php).")
            if course:
                choice = self.chosen_course(page, settings, course)
                if isinstance(choice, dict):
                    return choice
                courses = [choice]
            else:
                courses = list(self.current_courses(page, settings).items())
            self.service_page(page, settings)
            result, errors = [], []
            for course_id, raw_name in courses:
                name = course_name(raw_name) if not course else raw_name
                try:
                    # Leer el foro anterior dejó otra página abierta: los servicios necesitan su clave de sesión.
                    self.service_page(page, settings)
                    forums = course_activities(page, settings, course_id, "forum")
                    news = next((item for item in forums if is_announcements(item["name"])), None)
                    entry: dict[str, Any] = {"course": name, "forums": forums}
                    if news is None:
                        entry["note"] = "Esta materia no tiene un foro de avisos."
                    else:
                        listed = forum_discussions(page, settings, news["url"])
                        entry["announcements"] = listed["discussions"][:ANNOUNCEMENTS_PER_COURSE]
                        if not listed["discussions"]:
                            entry["note"] = "El docente no ha publicado avisos en esta materia."
                        if course:
                            entry["latest"] = [read_discussion(page, settings, item["url"])
                                               for item in listed["discussions"][:ANNOUNCEMENTS_READ]]
                    result.append(entry)
                except Exception as error:
                    errors.append(f"{name}: {self.safe_error(describe_error(error, 'read_forum')[1])}")
        return {"courses": result, "errors": errors, "incomplete": bool(errors),
                "next_step": "Lee una discusión con read_forum(url) y sus mensajes en posts[]."}

    def reply(self, url: str, message: str, confirmed: bool, post_id: int | None,
              confirmation_token: str | None) -> dict[str, Any]:
        settings = self.config()
        with session.moodle_page(settings) as (_, page):
            return reply_to_discussion(page, settings, url, message, confirmed, post_id, confirmation_token)

    def quizzes(self, course: str) -> dict[str, Any]:
        settings = self.config()
        with session.moodle_page(settings) as (_, page):
            choice = self.chosen_course(page, settings, course)
            if isinstance(choice, dict):
                return choice
            course_id, name = choice
            self.service_page(page, settings)
            found = course_quizzes(page, settings, course_id)
        return {"course_id": int(course_id), "course": name, "quizzes": found,
                "note": ("info resume fechas, intentos permitidos, límite de tiempo y requisitos (p. ej. Safe Exam "
                         "Browser); attempts, tus intentos y notas. Solo lectura: no se abre ningún intento.")}

    def group(self, course: str) -> dict[str, Any]:
        settings = self.config()
        with session.moodle_page(settings) as (_, page):
            choice = self.chosen_course(page, settings, course)
            if isinstance(choice, dict):
                return choice
            course_id, name = choice
            self.service_page(page, settings)
            found = my_group(page, settings, course_id, current_user_id(page))
        note = ("Integrantes de tus grupos en esta materia (tú incluido)." if found["groups"] else
                "No estás en ningún grupo de esta materia; las tareas grupales pueden usar otra agrupación.")
        if not found["teachers"]:
            note += " Moodle no muestra a los docentes en la lista de participantes de esta materia."
        return {"course_id": int(course_id), "course": name, **found, "note": note}

    def notifications(self, limit: int) -> dict[str, Any]:
        settings = self.config()
        with session.moodle_page(settings) as (_, page):
            self.service_page(page, settings)
            return inbox(page, settings, current_user_id(page), limit)


def register(server: MCPServer, tools: CourseTools) -> None:
    """Publica las herramientas de la vida del curso."""

    @server.tool(title="Notas y progreso", annotations=READONLY, structured_output=True)
    async def get_grades(course: OptionalCourse = None) -> Result:
        """Notas del estudiante. Sin course: la nota total de cada materia. Con course: cada actividad con peso y nota (items) y el progreso de entregas (progress: entregadas, calificadas, pendientes)."""
        return await tools.run("get_grades", tools.grades, course)

    @server.tool(title="Agenda de próximos eventos", annotations=READONLY, structured_output=True)
    async def list_calendar_events(course: OptionalCourse = None) -> Result:
        """Próximos eventos del calendario: tareas, cuestionarios, foros, sesiones de asistencia y eventos del docente, con hora local."""
        return await tools.run("list_calendar_events", tools.calendar, course)

    @server.tool(title="Leer avisos y foros", annotations=READONLY, structured_output=True)
    async def read_forum(
        course: OptionalCourse = None,
        url: Annotated[str | None, Field(min_length=1, max_length=2048, description="Un foro (/mod/forum/view.php) o una discusión (/mod/forum/discuss.php).")] = None,
    ) -> Result:
        """Avisos del docente y foros. Sin argumentos: últimos avisos de cada materia. course: sus foros y el texto de los últimos avisos. url: las discusiones de un foro o los mensajes (posts) de una discusión."""
        return await tools.run("read_forum", tools.forum, course, url)

    @server.tool(title="Responder en un foro", annotations=REPLY, structured_output=True)
    async def reply_to_forum(
        url: Annotated[str, Field(min_length=1, max_length=2048, description="Discusión (/mod/forum/discuss.php?d=...).")],
        message: Annotated[str, Field(min_length=1, max_length=10_000, description="Texto exacto que aprobó el estudiante.")],
        confirmed: Annotated[bool, Field(description="true solo después de que el estudiante apruebe este texto.")] = False,
        post_id: Annotated[StrictId | None, BeforeValidator(_digits), Field(description="Mensaje al que responde; por defecto, el que abrió la discusión.")] = None,
        confirmation_token: Annotated[str | None, Field(min_length=1, max_length=64, description="El de la vista previa de este mismo texto; obligatorio con confirmed=true.")] = None,
    ) -> Result:
        """Responde en una discusión con el nombre del estudiante, solo si lo pidió. Sin confirmed devuelve status=preview y un confirmation_token sin publicar; con confirmed=true y ese token publica exactamente ese texto. No repite un texto que el estudiante ya publicó."""
        return await tools.run("reply_to_forum", tools.reply, url, message, confirmed, post_id, confirmation_token)

    @server.tool(title="Cuestionarios", annotations=READONLY, structured_output=True)
    async def list_quizzes(course: CourseName) -> Result:
        """Cuestionarios de una materia: apertura, cierre, intentos permitidos, límite de tiempo, requisitos y tus intentos con nota. Nunca abre ni responde un intento."""
        return await tools.run("list_quizzes", tools.quizzes, course)

    @server.tool(title="Mi grupo", annotations=READONLY, structured_output=True)
    async def get_my_group(course: CourseName) -> Result:
        """Tu grupo en una materia: su nombre, los compañeros que lo integran y los docentes. Sin correos ni datos de contacto."""
        return await tools.run("get_my_group", tools.group, course)

    @server.tool(title="Notificaciones y mensajes", annotations=READONLY, structured_output=True)
    async def list_notifications(
        limit: Annotated[Annotated[int, Field(strict=True, ge=1, le=50)], BeforeValidator(_digits), Field(description="Máximo de notificaciones y conversaciones.")] = 10,
    ) -> Result:
        """Notificaciones de Moodle (calificaciones, avisos, entregas) y conversaciones con su último mensaje y no leídos."""
        return await tools.run("list_notifications", tools.notifications, limit)
