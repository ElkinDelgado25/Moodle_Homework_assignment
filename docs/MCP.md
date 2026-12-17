# Moodle como servidor MCP

Para instalar y conectar el MCP con preguntas en la terminal, sigue [la instalación global con asistente](INSTALL.md). Las instrucciones de esta página también permiten conectarlo manualmente desde un checkout de desarrollo.

El proyecto usa el [SDK oficial de MCP para Python](https://github.com/modelcontextprotocol/python-sdk) v2. El servidor se comunica por `stdio`, por lo que pueden usarlo Codex, Claude Code, Claude Desktop, Copilot en VS Code y otros clientes que admitan servidores MCP locales. Cada cliente inicia su propia instancia cuando lo necesita.

## Preparación

Desde la carpeta del proyecto:

```bash
uv sync
uv run playwright install chromium
```

Completa y guarda `.env`, como indica el README. El servidor lee ese archivo aunque el cliente se ejecute desde otra carpeta. También acepta variables de entorno, que tienen prioridad, o una ruta explícita mediante `--env-file /ruta/a/.env`.

Después de instalar, el comando del servidor es `mcp-moodle serve`. Un cliente MCP lo inicia y mantiene conectado; al ejecutarlo directamente en una terminal, espera mensajes del protocolo por la entrada estándar. La salida estándar está reservada para MCP. No confundas `mcp-moodle` con `moodle-mcp`: el segundo es el punto de entrada directo del servidor y no tiene el subcomando `setup`; para abrir el asistente usa `mcp-moodle setup`.

### Opciones avanzadas

| Variable | Dónde | Efecto |
|---|---|---|
| `MOODLE_SESSION_CACHE` | entorno o `credentials.env` | `false` (también `0`, `no` u `off`) desactiva la [sesión guardada](#sesión-de-moodle). |
| `SENTRY_DSN` | entorno o `credentials.env` | Activa el envío de errores a Sentry; vacío lo desactiva. |
| `SENTRY_ENVIRONMENT` | entorno o `credentials.env` | Entorno con el que se etiquetan los errores en Sentry. Por defecto, `production`. |
| `MOODLE_UPDATE_CHECK_HOURS` | solo entorno | Horas entre consultas a GitHub para avisar de una release nueva. Por defecto, `24`; `0` consulta en cada ejecución. Valores no numéricos o fuera de 0–8760 usan el valor por defecto. Tras un fallo se reintenta a los 5 minutos. |

## Herramientas disponibles

| Herramienta | Función |
| --- | --- |
| `configuration_status` | Comprueba si están completas las variables, sin devolver usuario ni contraseña. |
| `check_moodle_connection` | Comprueba el acceso a Moodle y devuelve el error si falla. |
| `list_assignments(mode="upcoming", limit=5, only_pending=true)` | Herramienta para «¿qué tareas pendientes tengo?». `upcoming` (predeterminado) muestra las cinco próximas tareas abiertas desde la línea de tiempo, con `response_markdown` listo para mostrar. `overdue` solo si se piden vencidas. `all` recorre los índices de todas las materias visibles, sin límite, y solo se usa si se pide un total o una revisión completa. No abre tareas ni lee anexos. |
| `get_assignment(assignment_id=null, url=null)` | Lee UNA tarea: `description`, fechas, estado, anexos y el texto de hasta cinco páginas enlazadas en `linked_resources` (30.000 caracteres en total). Si la tarea está calificada, `feedback` trae la nota con su máximo (`8,50 / 10,00`), `graded_at`, `graded_by`, los comentarios del docente (hasta 5.000 caracteres) y los archivos de retroalimentación. Con una prórroga, `due_at` es la fecha prorrogada y `original_due_at` el cierre anterior; `cutoff_at` es la fecha límite para entregas tardías. Ambos campos solo aparecen si Moodle los muestra. Las páginas del propio Moodle se leen con la sesión; los enlaces a archivos indican que se descarguen. Acepta el `id` o el enlace `.../mod/assign/view.php?id=...`, también en instalaciones dentro de una subcarpeta. No crea archivos. |
| `check_upload_availability(assignment_id=null, url=null)` | Con `assignment_id` o `url`, comprueba el formulario de archivos de esa tarea, incluso si ya venció: `upload_available` es `true` si se muestran controles habilitados, `false` si Moodle indica que está cerrada y `null` si no se puede confirmar; `reason` explica el resultado e incluye las fechas visibles y el estado de entrega. Sin argumentos responde «¿cuáles de mis tareas vencidas todavía permiten subir archivos?»: busca sin límite en los índices de los cursos visibles, consulta cada formulario y devuelve `assignments` con las abiertas, cerradas y no confirmadas; incluye las ya entregadas porque podrían permitir edición y excluye las tareas cuya prórroga aún no vence. `incomplete` y `errors` advierten sobre consultas incompletas; los cursos ocultos, las tareas sin fecha en el índice y otras actividades pueden quedar fuera. No sube ni guarda archivos; la disponibilidad puede cambiar y depende también de las restricciones de los archivos. Reemplaza a `check_assignment_upload_availability` y `list_overdue_upload_availability` (hasta la 0.6.0). |
| `download_assignment_attachments(assignment_id=null, url=null, destination_directory=null)` | Descarga los anexos de la descripción, los recursos enlazados (`/mod/resource`) y los archivos de retroalimentación del docente con la sesión de Moodle. La carpeta debe ser absoluta (o empezar por `~`); por defecto `~/Documentos` o `~/Documents`. Se valida antes de abrir el navegador, nunca sobrescribe y devuelve errores parciales. |
| `build_delivery_document(document, cover, destination_directory=null, file_name=null, open_pdf=true, pdf_engine="auto")` | Genera el entregable: el agente envía el contenido estructurado (títulos, párrafos, listas, tablas, figuras, código, citas y referencias) y los datos de portada; el servidor arma la portada ULEAM, aplica APA 7, crea el DOCX editable (Word o WPS) y su PDF, los verifica, los copia sin sobrescribir y abre el PDF. Si faltan datos de portada devuelve `missing_cover_fields` sin escribir nada. Ver [DOCUMENT_OUTPUT.md](DOCUMENT_OUTPUT.md). |
| `finish_delivery(docx_path, pdf_path, destination_directory, open_pdf=true)` | Solo para documentos hechos fuera de `build_delivery_document`: verifica el par (mismo nombre, sin campos `{{...}}`, PDF legible), lo copia sin sobrescribir y abre el PDF. |
| `upload_assignment_files(file_paths, assignment_id=null, url=null, replace_existing=false)` | Adjunta archivos a una tarea y guarda la entrega, solo si el usuario lo pidió. Valida tipo, contenido y ubicación antes de abrir Moodle; todo o nada; nunca envía para calificar. |
| `list_course_materials(course=null)` | Lista el material de estudio que el docente publicó en una materia: archivos, carpetas, páginas, libros y enlaces, con su sección (unidad), `url`, tipo de archivo (`file_type`) y descripción. `course` acepta el nombre o parte de él, sin importar tildes ni mayúsculas, o el `course_id`; sin `course`, o si varias materias coinciden, devuelve `courses` para elegir. Lee la página estándar `/course/resources.php`: no ve los enlaces escritos dentro de etiquetas o de la descripción de una sección. No descarga nada. |
| `read_course_material(url=null, course=null, offset=0)` | Con `course` («resume la última clase de Móviles») elige y lee en una llamada la última clase de esa materia y devuelve `materials[]`, `latest_basis` y `note`. La última clase es lo subido el día más reciente (`date`); si ese día se subieron más de tres temas, solo el último (`bulk_upload`); si todo se subió a la vez, el último material del curso (`course_order`). No cuenta la sección general (sílabo) ni los comprimidos. Fuera de `date`, `note` pide confirmar con el estudiante que esa fue su última clase. La fecha sale de `Last-Modified` de cada archivo: la primera consulta de una materia tarda unos 25 s (Moodle atiende una petición a la vez por sesión) y las siguientes, durante 10 minutos, alrededor de 1 s. Con `course` y `section` («guía de estudio de la unidad 2») lee todo el material legible de esa unidad (hasta 12 materiales); el número se compara completo, así que «Unidad 1» no incluye la «Unidad 10». Con `url` lee un material de `list_course_materials`. Un archivo se descarga en `~/Documentos/Moodle/Material de estudio/<materia>` y su texto llega en `content` (PDF, DOCX, PPTX, HTML y archivos de texto; un ZIP, una hoja de cálculo o un PDF escaneado devuelven `text_error` y la ruta en `files`). Una carpeta descarga hasta 20 archivos con su texto en `files[].text`. Páginas y libros se leen con la sesión; un enlace sigue su redirección y devuelve `target_url` y el texto de la página si es pública. Cada llamada trae hasta 40.000 caracteres; si queda texto, `next_offset` indica el `offset` de la siguiente llamada. Una tarea (`/mod/assign`) se rechaza: se lee con `get_assignment`. |
| `get_grades(course=null)` | Sin `course`, la nota total actual de cada materia (`grade=null`: todavía sin notas), del informe general del libro de calificaciones. Con `course`, cada actividad con categoría, peso, nota, rango, porcentaje y retroalimentación (`items`), y el progreso de entregas del índice de tareas (`progress`: total, entregadas, calificadas y pendientes). Moodle no registra qué material abrió el estudiante si el docente no activó la finalización. |
| `list_calendar_events(course=null)` | Próximos eventos del calendario (`core_calendar_get_calendar_upcoming_view`): tareas, cuestionarios, foros, sesiones de asistencia y eventos del docente, con hora local y materia. |
| `read_forum(course=null, url=null)` | Sin argumentos, los últimos avisos de cada materia. Con `course`, sus foros y el texto de los tres últimos avisos. Con `url`, las discusiones de un foro o los mensajes (`posts`, con `post_id`) de una discusión, y `can_reply`. Cada mensaje trae `mine=true` si lo escribió el estudiante (falta si Moodle no muestra el autor) y `truncated=true` si se recortó a 4.000 caracteres. `can_reply` solo mira los avisos de Moodle, no el texto de los mensajes. Si una materia no tiene avisos, `note` lo dice. |
| `reply_to_forum(url, message, confirmed=false, post_id=null, confirmation_token=null)` | Responde en una discusión con el nombre del estudiante, solo si lo pidió. Sin `confirmed` devuelve `status=preview` y un `confirmation_token`, y no publica nada. Para publicar, tras la aprobación del texto, se llama con `confirmed=true` y ese token: el token firma la discusión, el `post_id` y el texto exacto, así que no se puede publicar sin vista previa ni con un texto distinto del aprobado (`invalid_arguments`). La firma usa una clave del proceso: si el servidor se reinicia, hay que pedir otra vista previa. Publica con `mod_forum_add_discussion_post`. Devuelve `closed` si el foro ya no admite mensajes y `already_posted` si el estudiante ya publicó ese mismo texto completo en la discusión, así que repetir la llamada no publica dos veces; los mensajes de los compañeros no cuentan. |
| `list_quizzes(course)` | Cuestionarios de una materia: apertura, cierre, intentos permitidos, límite de tiempo, requisitos (por ejemplo, Safe Exam Browser) y los intentos del estudiante con su nota. Nunca abre ni responde un intento. |
| `get_my_group(course)` | Grupos del estudiante en la materia y sus integrantes, según la página de participantes. Solo nombres y roles: sin correos ni último acceso. Algunas materias no muestran a los docentes en esa lista. |
| `list_notifications(limit=10)` | Notificaciones de Moodle (calificaciones, comentarios, vencimientos, entregas) con su estado de lectura y el total sin leer, y las conversaciones con su último mensaje. |
| `get_document_template()` | Datos de portada guardados (`estudiantes`, materias), formato APA 7 y política de contenido. No genera archivos. |

### Sesión de Moodle

Cada herramienta abre su propio navegador, pero reutiliza la sesión: las cookies del dominio de Moodle (nunca las de Microsoft) se guardan en la carpeta de caché local del usuario (`~/.cache/moodle-homework-assignment/sessions/` en Linux, `~/Library/Caches/...` en macOS y `%LOCALAPPDATA%\moodle-homework-assignment\sessions\` en Windows, que no viaja con el perfil), con permisos `0600` y una vigencia de 12 horas. Si la sesión venció, se vuelve a iniciar una vez; si Moodle rechaza las credenciales, el archivo se borra. Para desactivarlo, define `MOODLE_SESSION_CACHE=false` (también `0`, `no` u `off`) en el entorno o en `credentials.env`; basta con que lo indique uno de los dos. Esa carpeta no se puede adjuntar a una entrega.

### Anexos y enlaces

Los enlaces `pluginfile.php` requieren una sesión de Moodle: un `curl` sin cookies puede recibir una página de acceso con HTTP 200 aunque el nombre termine en `.pdf`. La herramienta de descarga sigue solo redirecciones del mismo Moodle, renueva una sesión vencida una vez y no guarda HTML ni un PDF sin firma `%PDF-`. Los nombres se limpian (sin separadores, controles bidi ni nombres reservados de Windows) y se acortan a 200 bytes.

`description_found=false` indica que Moodle no expuso una descripción visible; no demuestra que la actividad carezca de consigna. Una descripción que solo contiene una URL se lee como instrucciones alojadas en ese enlace. Las páginas externas se leen sin JavaScript ni cookies, solo en direcciones públicas, con un máximo de 2 MB y seis redirecciones. Riesgo conocido: la dirección se comprueba resolviendo el nombre en Python y el navegador lo vuelve a resolver al pedir la página, así que un DNS malicioso podría cambiar la respuesta entre las dos consultas (*DNS rebinding*). El alcance es bajo: sin cookies ni JavaScript, solo se lee el texto de una página HTML o de texto plano.

El texto de los anexos se extrae de archivos de hasta 30 MB; un DOCX o PPTX, además, no puede ocupar más de 200 MB descomprimido, para que un archivo comprimido de forma maliciosa no agote la memoria.

### Subida

La subida exige una petición explícita del usuario. Antes de abrir Moodle rechaza credenciales, la carpeta de configuración, archivos o carpetas ocultas, rutas del sistema (`/proc`, `/etc`, `/dev`...), enlaces simbólicos hacia ellas, archivos vacíos, de más de 100 MB o de tipos no habituales, y PDF/DOCX con firma incorrecta. En Moodle:

- espera a que el área de archivos termine de cargar y cuenta como existentes los archivos visibles en la tarea;
- no reemplaza archivos sin `replace_existing=true`; si ya están exactamente los mismos nombres devuelve `already_uploaded`;
- si falla un archivo no guarda ninguno (`failed` o `replacement_cancelled`);
- detecta errores del formulario y la declaración de originalidad (`requires_statement`, nunca la marca sola);
- respeta el número y tamaño máximos configurados;
- devuelve `submission.state` (`draft`, `submitted`...), `requires_submit_for_grading` y una nota para el estudiante. Nunca pulsa «Enviar tarea».

Esta operación declara `read_only_hint=false`, `destructive_hint=true` e `idempotent_hint=false`.

### Listados

`submitted` vale `true`, `false` o `null` (desconocido); los desconocidos se incluyen al pedir pendientes. Una actividad calificada o que indica no subir documentos no cuenta como pendiente. `reviewed_count`, `incomplete`, `errors` y `coverage` indican el alcance: una lista vacía o con errores no prueba que no haya tareas pendientes.

La consulta `upcoming` pide la línea de tiempo al servicio AJAX de Moodle (`core_calendar_get_action_events_by_timesort`), con todas las entregas futuras y sin el filtro de días del panel. Si el servicio no está disponible, lee la línea de tiempo dibujada en el Área personal con su filtro actual y carga más actividades si hace falta. `all` y `overdue` obtienen la lista de cursos de `core_course_get_enrolled_courses_by_timeline_classification` con el filtro elegido en Mis cursos, o de sus tarjetas si ese servicio falla. Si la línea de tiempo no existe o falla, usa los índices de cada materia y marca `availability_confirmed=false`, porque los índices no muestran la apertura. Una línea de tiempo vacía se respeta: no dispara esa búsqueda y la respuesta es completa (`incomplete=false`, sin filas), tanto en el servidor MCP como en `mcp-moodle tasks`, que en ese caso informa de que no hay tareas próximas. El listado usa la fecha de cada actividad y no ve las prórrogas: una tarea prorrogada puede faltar en `upcoming` o salir en `overdue`, y `get_assignment` muestra su cierre real. Cada fila trae `assignment_id`, `title`, `course`, `due_at` y `submitted`; el enlace y el cierre legible van en la tabla de `response_markdown`.

Si Moodle devuelve un error del servidor (5xx), las herramientas responden:

> Por ahora no se pudieron consultar tus tareas porque Moodle tiene un error del servidor. Inténtalo de nuevo más tarde.

`check_moodle_connection` devuelve además `connected=false`, `error_code="server_error"` y `http_status`. Las respuestas incluyen su copia de texto en JSON compacto. Reinicia el servidor MCP en cada cliente después de actualizar para cargar las nuevas herramientas.

### Cambios de la versión 0.4.0

- `list_all_assignments` se integró en `list_assignments(mode="all")`; se quitaron `refresh` y `mode="recent"`, que no funcionaban.
- `get_assignment` ya no incluye `assignment_workflow` ni `document_template`; la consigna está en `description` (antes `instructions`) y `linked_resources`.
- `prepare_delivery_workspace` se reemplazó por `build_delivery_document`.
- `upload_assignment_files` devuelve `submission` en lugar de `sent_for_grading`.
- Los identificadores y `limit` son enteros estrictos: `true`, `"11"` o `11.0` se rechazan.
- El SDK de MCP ignora los argumentos desconocidos sin error: un cliente que aún envíe `refresh` o `complete_review` recibe el listado `upcoming`. Reinicia el cliente para que cargue la nueva lista de herramientas.


## Codex

Desde la carpeta del proyecto, registra el servidor para tu usuario:

```bash
codex mcp add moodle -- uv --directory "$PWD" run mcp-moodle serve
```

Abre una nueva sesión o reinicia la extensión para que cargue el servidor. Puedes comprobar su presencia con `/mcp` en Codex CLI. La configuración global permite usarlo desde otros proyectos. [Documentación de OpenAI](https://developers.openai.com/codex/mcp).

## Claude Code

Desde la carpeta del proyecto:

```bash
claude mcp add --transport stdio --scope user moodle -- uv --directory "$PWD" run mcp-moodle serve
```

Inicia una nueva sesión y comprueba `/mcp`. [Documentación de Claude Code](https://code.claude.com/docs/en/mcp).

## Cursor

El repositorio incluye `.cursor/mcp.json`, por lo que Cursor CLI detecta Moodle al ejecutar `agent` desde esta carpeta. Para registrarlo tambien en la configuracion personal, ejecuta `mcp-moodle setup` y selecciona **Cursor**. Comprueba el estado con:

```bash
agent mcp list
```

Cursor carga servidores MCP locales desde `.cursor/mcp.json` o `~/.cursor/mcp.json`. [Documentacion de Cursor](https://cursor.com/docs/cli/mcp).

## Copilot en VS Code

El repositorio incluye `.vscode/mcp.json` con la ruta `${workspaceFolder}`. Abre el proyecto, usa `MCP: List Servers` en la paleta de comandos e inicia `moodle`. Utiliza Copilot en modo agente con las herramientas de Moodle habilitadas.

Para usarlo desde otros proyectos, añade la misma entrada a la configuración MCP de usuario, cambiando `${workspaceFolder}` por la ruta absoluta de este proyecto. [Configuración MCP de VS Code](https://code.visualstudio.com/docs/agents/reference/mcp-configuration).

## Claude Desktop y otros clientes

Usa `examples/claude_desktop_config.json` como ejemplo. Sustituye `/RUTA/ABSOLUTA/Moodle_Homework_assignment` por la carpeta real e incorpora la entrada `moodle` a `mcpServers` en la configuración existente. Reinicia el cliente. [Guía de conexión de Claude Desktop](https://modelcontextprotocol.io/docs/develop/connect-local-servers).

Si el cliente no encuentra `uv`, usa la ruta completa al ejecutable; en Linux y macOS suele ser `~/.local/bin/uv`.

Un cliente que solo se ejecuta en la nube necesitaría un servidor remoto accesible por HTTP; esta implementación usa un proceso local `stdio`.

## Ejemplo de uso

Pide al agente: «Usa el MCP moodle para comprobar la conexión y consultar mis tareas pendientes. Si la consulta falla o queda incompleta, indícalo».

El cliente descubre las herramientas por MCP; tener el repositorio en GitHub por sí solo no conecta los agentes. Moodle también debe estar disponible para obtener datos actuales.

## Pruebas

```bash
uv run pytest -n auto
```

`pytest -n auto` reparte las pruebas entre los núcleos del equipo (en uno de 16 hilos, ~20 s frente a ~100 s en serie). También funcionan sin dependencias de desarrollo con `uv run python -m unittest discover -s tests -v`, que es lo que usa la verificación de la instalación.

La CI ejecuta la suite en Linux (Python 3.11 y 3.13), Windows y macOS. En Linux mide además la cobertura de líneas y falla si baja del mínimo de `fail_under` en `pyproject.toml` (88 %, el valor de diciembre de 2026):

```bash
uv run pytest -n auto --cov --cov-report=term
uv run ruff check src tests scripts
```

Las pruebas incluyen descubrimiento de herramientas por `stdio`, un Moodle local simulado con el flujo completo (listar, leer, descargar, generar el entregable y subirlo con un solo inicio de sesión), una batería de entradas fuera de rango, la seguridad de rutas, la verificación de DOCX y PDF y la ocultación de credenciales.
