"""Piezas comunes del servidor MCP: resultados y errores con código, esquemas compactos, el SDK de MCP y el
estado que comparten las herramientas de cada tema (tareas, material, vida del curso y entregables)."""

import asyncio
import hashlib
import json
import logging
import time
from collections import OrderedDict
from pathlib import Path
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError
from pydantic import Field, ValidationError

from . import session
from .auth import open_authenticated_page
from .config import Config, config_values, load_config
from .core import Assignment
from .document_model import DeliveryDocument
from .errors import SERVER_ERROR_MESSAGE, MoodleAuthenticationError, MoodleHTTPError, redact_credentials
from .listing import course_name
from .materials import match_courses
from .moodle_api import MoodleServiceError, enrolled_courses, sesskey
from .paths import FILES_ROOT, UnsafePathError
from .search import visible_courses
from .session import BrowserThread, ensure_login
from .urls import ID_PATTERN, parse_id
from .verification import DocumentCheckError

logger = logging.getLogger("moodle_tasks.tools")

MATERIAL_CACHE_SECONDS = 600   # materias, índice de material y fechas de archivos en memoria

# Anotaciones de MCP de cada clase de herramienta.
READONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True)
LOCAL_READONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
DOWNLOAD = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True)
UPLOAD = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True)
LOCAL = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
REPLY = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True)


def compact(payload: dict[str, Any]) -> CallToolResult:
    """Resultado estructurado con su copia de texto en JSON compacto, como pide la especificación de MCP."""
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)
    return CallToolResult(content=[TextContent(type="text", text=text)], structured_content=payload)


def error_result(code: str, message: str, retryable: bool = False) -> CallToolResult:
    """Fallo con código estable: el agente decide por error_code, no por el texto."""
    return CallToolResult(content=[TextContent(type="text", text=f"{message} (error_code: {code})")],
                          structured_content={"error_code": code, "message": message, "retryable": retryable},
                          is_error=True)


def describe_error(error: Exception, tool: str) -> tuple[str, str, bool]:
    """(error_code, mensaje para el agente, si conviene reintentar más tarde)."""
    if isinstance(error, MoodleHTTPError):
        if 500 <= error.status < 600:
            if tool in ("list_assignments", "get_assignment", "check_moodle_connection"):
                return "moodle_server_error", SERVER_ERROR_MESSAGE, True
            extra = " Revisa la entrega en Moodle antes de reintentar." if tool == "upload_assignment_files" else ""
            return "moodle_server_error", (f"Moodle tiene un error del servidor (HTTP {error.status}) y la operación "
                                           f"no se completó. Inténtalo de nuevo más tarde.{extra}"), True
        if error.status == 404:
            return "not_found", "Moodle no encontró esa página (HTTP 404). Comprueba el assignment_id o la URL.", False
        return "moodle_http_error", str(error), False
    if isinstance(error, MoodleAuthenticationError):
        return "authentication_failed", str(error), False
    if isinstance(error, PlaywrightTimeoutError):
        return "timeout", "Moodle tardó demasiado en responder y la operación no se completó.", True
    if isinstance(error, PlaywrightError):
        # Sin el «Call log» de Playwright: selectores y pasos internos no ayudan al agente.
        first = str(error).split("Call log", 1)[0].strip().splitlines()
        return "browser_error", "El navegador no pudo completar la operación: " + (first[0] if first else "error")[:300], True
    if isinstance(error, UnsafePathError):
        return "unsafe_path", str(error), False
    if isinstance(error, DocumentCheckError):
        return "document_check_failed", str(error), False
    if isinstance(error, ValueError):
        code = "not_configured" if str(error).startswith("Falta la variable") else "invalid_arguments"
        return code, str(error), False
    if isinstance(error, OSError):
        return "local_file_error", (str(error) or type(error).__name__)[:500], False
    return "operation_failed", (str(error).splitlines() or [type(error).__name__])[0][:500], False


VALIDATION_TEXT = {
    "missing": "falta este dato", "extra_forbidden": "campo desconocido", "string_type": "debe ser texto",
    "int_type": "debe ser un número entero", "int_parsing": "debe ser un número entero",
    "int_from_float": "debe ser un número entero", "bool_type": "debe ser true o false",
    "bool_parsing": "debe ser true o false", "list_type": "debe ser una lista", "dict_type": "debe ser un objeto",
    "model_type": "debe ser un objeto", "model_attributes_type": "debe ser un objeto",
}


def validation_message(error: ValidationError) -> str:
    """Errores de argumentos en una línea por campo, sin el formato ni los enlaces de Pydantic."""
    items = error.errors(include_url=False, include_input=False)
    lines = []
    for item in items[:8]:
        location = ".".join(str(part) for part in item["loc"]) or "argumentos"
        if item["type"] == "value_error":
            text = item["msg"].removeprefix("Value error, ")
        elif item["type"] == "literal_error":
            text = "valor no admitido; usa " + str((item.get("ctx") or {}).get("expected", "uno de los valores permitidos"))
        else:
            text = VALIDATION_TEXT.get(item["type"]) or "fuera de los límites (" + item["msg"] + ")"
        lines.append(f"- {location}: {text}")
    if len(items) > 8:
        lines.append(f"- y {len(items) - 8} más")
    return "Argumentos no válidos; corrige solo esto y vuelve a llamar:\n" + "\n".join(lines)


# Límites de tamaño contra abusos (20.000 caracteres, 800 bloques...): el agente no los necesita para elegir los
# argumentos y pydantic los sigue validando, con invalid_arguments si se superan.
SIZE_LIMITS = frozenset({"maxLength", "minLength", "maxItems", "minItems"})


def slim_schema(schema: Any) -> Any:
    """Quita los title autogenerados, el «anyOf … null» de los opcionales y los límites de tamaño: menos texto en
    el catálogo que el agente lee en cada conversación, mismo contrato."""
    if isinstance(schema, list):
        return [slim_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    result: dict[str, Any] = {}
    for key, value in schema.items():
        if (key == "title" and isinstance(value, str)) or (key in SIZE_LIMITS and isinstance(value, int)):
            continue
        if key in ("properties", "$defs") and isinstance(value, dict):
            result[key] = {name: slim_schema(item) for name, item in value.items()}
        elif key == "default":
            result[key] = value
        else:
            result[key] = slim_schema(value)
    options = result.get("anyOf")
    if (isinstance(options, list) and len(options) == 2 and {"type": "null"} in options
            and "default" in result and result["default"] is None):
        other = next(option for option in options if option != {"type": "null"})
        del result["anyOf"], result["default"]
        result = {**other, **result}
    return result


def _digits(value: Any) -> Any:
    """Muchos clientes envían los números como texto: "362681" se acepta; true, 11.0 o " 11" no."""
    return int(value) if isinstance(value, str) and ID_PATTERN.fullmatch(value) else value


StrictId = Annotated[int, Field(strict=True, ge=1)]
Result = Annotated[CallToolResult, dict[str, Any]]

# Esquemas de salida: los campos y estados en los que el agente se apoya; el resultado puede traer más.
# Sin required: un fallo devuelve error_code, message y retryable. Las abreviaturas (_S, _object...) solo las
# usan los módulos server_* para declarar sus esquemas.
_S, _B, _I = {"type": "string"}, {"type": "boolean"}, {"type": "integer"}
_SN, _BN = {"type": ["string", "null"]}, {"type": ["boolean", "null"]}
_STRINGS = {"type": "array", "items": _S}


def _object(**properties: Any) -> dict[str, Any]:
    return {"type": "object", "properties": properties}


def _array(**properties: Any) -> dict[str, Any]:
    return {"type": "array", "items": _object(**properties)}


_OBJECTS = {"type": "array", "items": {"type": "object"}}

SCHEMAS = {"configuration_status": _object(configured=_B, missing_variables=_STRINGS),
           "check_moodle_connection": _object(connected=_B, error=_S, error_code=_S, http_status=_I)}


SDK_CHANGED = ("El SDK de MCP cambió su API interna de herramientas (_tool_manager); esta versión de Moodle MCP "
               "necesita la serie de mcp indicada en pyproject.toml.")


def tool_manager(server: MCPServer) -> Any:
    """Registro interno de herramientas del SDK.

    Es la única API privada que se usa (para rechazar argumentos desconocidos y publicar esquemas
    compactos): si una versión nueva del SDK la cambia, el servidor falla al arrancar con un
    mensaje claro en vez de publicar esquemas incorrectos.
    """
    manager = getattr(server, "_tool_manager", None)
    if manager is None or not callable(getattr(manager, "get_tool", None)):
        raise RuntimeError(SDK_CHANGED)
    return manager



class MoodleServer(MCPServer):
    """Rechaza argumentos desconocidos y devuelve los errores de validación en una forma corta y con código."""

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
        tool = tool_manager(self).get_tool(name)
        if tool is not None:
            known = list(tool.parameters.get("properties", {}))
            unknown = sorted(set(arguments or {}) - set(known))
            if unknown:
                logger.info("tool=%s outcome=invalid_arguments unknown=%s", name, unknown)
                return error_result("invalid_arguments", f"Argumentos desconocidos: {', '.join(unknown)}. "
                                                         f"Esta herramienta admite: {', '.join(known) or 'ninguno'}.")
        try:
            return await super().call_tool(name, arguments, context)
        except UnexpectedToolError:
            raise
        except ToolError as error:
            if isinstance(error.__cause__, ValidationError):
                logger.info("tool=%s outcome=invalid_arguments", name)
                return error_result("invalid_arguments", validation_message(error.__cause__))
            raise


def reporter(context: Context | None):
    """Avisos de progreso desde el hilo de trabajo; sin efecto si el cliente no los pidió."""
    if context is None:
        return None
    loop = asyncio.get_running_loop()

    def report(done: float, total: float | None, message: str) -> None:
        try:
            future = asyncio.run_coroutine_threadsafe(context.report_progress(done, total, message), loop)
            future.add_done_callback(lambda finished: finished.cancelled() or finished.exception())
        except Exception:
            pass

    return report


class ToolsBase:
    """Estado compartido y lógica común de las herramientas. create_server solo las publica en el SDK de MCP.

    Cada método público devuelve el resultado como dict (o lanza la excepción): run() lo convierte en
    la respuesta MCP con su error_code y su registro de duración.
    """

    def __init__(self, env_file: Path | None = None, *, config: Config | None = None, user_root: Path | None = None,
                 files: Any = None):
        """env_file: modo local, la configuración se lee del disco en cada llamada. config: modo remoto, la cuenta de un
        usuario ya resuelta (nunca se lee credentials.env ni el entorno). user_root: carpeta base de ese usuario; files
        (remote_files.UserFiles): sus enlaces de descarga."""
        if env_file is None and config is None:
            raise ValueError("Indica env_file o config.")
        self.env_file = env_file
        self.fixed_config = config
        self.user_root = user_root
        # Raíz de los archivos del usuario: todo lo que lee o escribe una herramienta cae dentro. None en stdio, donde
        # se usan las carpetas locales de siempre.
        self.files_root = user_root
        self.files = files
        # Una sola operación de Moodle a la vez: las llamadas en paralelo no abren varios navegadores ni varios
        # inicios de sesión.
        self.moodle_lock = asyncio.Lock()
        # Memoria del proceso: materia de las tareas vistas y documentos ya validados, para no pedirlos de nuevo.
        self.known_tasks: dict[int, dict[str, str]] = {}
        # Material listado en esta sesión: su nombre y su materia nombran la carpeta donde se guarda.
        self.known_materials: dict[str, dict[str, str]] = {}
        self.courses_cache: tuple[float, dict[str, str]] | None = None
        self.material_cache: dict[str, tuple[float, bool, list[dict]]] = {}
        self.drafts: OrderedDict[str, DeliveryDocument] = OrderedDict()
        # Hilo de Moodle con su Chromium: el navegador y la sesión siguen abiertos entre herramientas.
        self.browser = BrowserThread()
        self._secrets_stamp: tuple | None = None
        self._secrets: tuple[str | None, str | None] = (None, None)

    # ------------------------------------------------------------- comunes

    def config(self):
        return self.fixed_config or load_config(self.env_file)

    def safe_error(self, error: object) -> str:
        if self.fixed_config is not None:
            return redact_credentials(error, (self.fixed_config.username, self.fixed_config.password))
        try:
            # El contenido (no solo la fecha) decide si hay que releer las credenciales.
            stamp = (str(self.env_file), hashlib.sha256(Path(self.env_file).read_bytes()).hexdigest())
        except OSError:
            stamp = (str(self.env_file), "")
        if stamp != self._secrets_stamp:
            values = config_values(self.env_file)
            self._secrets = (values.get("MOODLE_USERNAME"), values.get("MOODLE_PASSWORD"))
            self._secrets_stamp = stamp
        return redact_credentials(error, self._secrets)

    def failure(self, error: Exception, tool: str) -> CallToolResult:
        code, message, retryable = describe_error(error, tool)
        return error_result(code, self.safe_error(message), retryable)

    async def run(self, tool: str, function, *args, moodle: bool = True) -> CallToolResult:
        started = time.monotonic()
        try:
            if moodle:
                async with self.moodle_lock:
                    payload = await asyncio.wrap_future(self.browser.submit(self.scoped, function, *args))
            else:
                payload = await asyncio.to_thread(self.scoped, function, *args)
            result = compact(payload)
            # status es un estado de la herramienta solo al generar o subir; en una tarea es texto de Moodle.
            outcome = str(payload.get("status")) if tool in ("build_delivery_document", "upload_assignment_files") else "ok"
        except Exception as error:
            result = self.failure(error, tool)
            outcome = result.structured_content["error_code"]
        # Registro local por llamada (stderr): duración y tamaño, nunca el contenido.
        logger.info("tool=%s outcome=%s ms=%d chars=%d", tool, outcome, (time.monotonic() - started) * 1000,
                    len(result.content[0].text))
        return result

    def scoped(self, function, *args):
        """Ejecuta la herramienta con la carpeta de archivos del usuario fijada (el contextvar es del hilo que la corre)."""
        token = FILES_ROOT.set(self.files_root)
        try:
            return function(*args)
        finally:
            FILES_ROOT.reset(token)

    def shown_path(self, path: str | Path) -> str:
        """Ruta para el agente: relativa a la carpeta del usuario en remoto (nunca la del servidor); igual en local."""
        relative = self.files.relative(path) if self.files is not None else None
        return relative if relative is not None else str(path)

    def expose_files(self, payload: Any) -> Any:
        """Remoto: cada archivo ({name, path, ...}) pasa a ruta relativa y con download_url. Sin efecto en local."""
        if self.files is None:
            return payload
        if isinstance(payload, list):
            for item in payload:
                self.expose_files(item)
        elif isinstance(payload, dict):
            path = payload.get("path")
            if isinstance(path, str) and "name" in payload:
                url = self.files.url(path)
                if url:
                    payload["path"], payload["download_url"] = self.shown_path(path), url
            for value in payload.values():
                if isinstance(value, (dict, list)):
                    self.expose_files(value)
        return payload

    def close(self) -> None:
        """Cierra el navegador de Moodle; el servidor lo llama al desconectarse el cliente."""
        self.browser.close()

    def remember_task(self, identifier: int | None, task: Assignment) -> None:
        if identifier is not None:
            self.known_tasks[identifier] = {"title": task.title, "course": course_name(task.course)}
            while len(self.known_tasks) > 500:
                self.known_tasks.pop(next(iter(self.known_tasks)))

    # ------------------------------------------------------------- configuración

    def configuration_status(self) -> dict[str, Any]:
        if self.fixed_config is not None:
            # Modo remoto: la cuenta existe porque el usuario inició sesión; no hay variables locales que revisar.
            return {"configured": True, "missing_variables": []}
        values = config_values(self.env_file)
        missing = [name for name in ("MOODLE_URL", "MOODLE_USERNAME", "MOODLE_PASSWORD")
                   if not (values.get(name) or "").strip()]
        return {"configured": not missing, "missing_variables": missing}

    def check_connection(self) -> dict[str, Any]:
        try:
            settings = self.config()
            # Misma sesión que el resto de herramientas: la reutiliza si sigue activa y la deja guardada.
            with session.moodle_page(settings) as (_, page):
                ensure_login(page, settings)
            return {"connected": True}
        except Exception as error:
            code, message, _ = describe_error(error, "check_moodle_connection")
            result = {"connected": False, "error": self.safe_error(message), "error_code": code}
            if isinstance(error, MoodleHTTPError):
                result["http_status"] = error.status
            return result

    # ------------------------------------------------------------- materias (material y vida del curso)

    def course_choice(self, page, settings, course: str | None) -> tuple[str, str] | dict[str, Any]:
        """(course_id, nombre) de la materia pedida, o la lista de materias para elegir si no queda clara."""
        errors: list[str] = []
        courses = self.current_courses(page, settings)
        matches = match_courses(courses, course) if course else []
        if not matches:
            # Una materia pasada u oculta no está entre las actuales: se busca con el filtro de Mis cursos.
            courses = {**(visible_courses(page, settings, {}, errors) or {}), **courses}
            matches = match_courses(courses, course) if course else []
        if course and not matches and course.strip().isdigit():
            # Un curso que no está en Mis cursos (p. ej. oculto en esa vista) se intenta igual por su id.
            matches = [(course.strip(), f"Curso {course.strip()}")]
        if len(matches) == 1:
            return matches[0]
        candidates = matches or [(course_id, course_name(name)) for course_id, name in courses.items()]
        message = ("Indica course con el nombre o el id de una de estas materias." if not course else
                   "Varias materias coinciden; repite con el course_id de la correcta." if matches else
                   "Ninguna materia coincide con ese nombre; elige una de estas.")
        return {"message": message, "errors": [self.safe_error(error) for error in errors],
                "courses": [{"course_id": int(course_id), "name": name} for course_id, name in candidates],
                "materials": []}

    def current_courses(self, page, settings) -> dict[str, str]:
        """Materias en curso (id → nombre) del servicio de Moodle, guardadas unos minutos en memoria.

        Una página liviana del perfil basta para la sesión y su clave: el Área personal tarda mucho más.
        """
        cached = self.courses_cache
        if cached and time.monotonic() - cached[0] < MATERIAL_CACHE_SECONDS:
            return dict(cached[1])
        open_authenticated_page(page, f"{settings.base_url}/user/preferences.php", settings)
        try:
            courses = {str(item["id"]): " ".join(str(item.get("fullname") or "").split())
                       for item in enrolled_courses(page, settings, "inprogress") if parse_id(item.get("id"))}
        except MoodleServiceError:
            return {}
        self.courses_cache = (time.monotonic(), courses)
        return dict(courses)

    def service_page(self, page, settings) -> None:
        """Los servicios y las fechas salen de una página del propio Moodle con su clave de sesión: con la lista de
        cursos en memoria la pestaña puede estar vacía, y entonces se abre una liviana."""
        if page.url.startswith(settings.base_url):
            try:
                sesskey(page)
                return
            except MoodleServiceError:
                pass
        open_authenticated_page(page, f"{settings.base_url}/user/preferences.php", settings)

    def chosen_course(self, page, settings, course: str) -> tuple[str, str] | dict[str, Any]:
        choice = self.course_choice(page, settings, course)
        return choice if isinstance(choice, dict) else (choice[0], choice[1])
