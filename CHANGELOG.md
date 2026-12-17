# Registro de cambios

Los cambios importantes de cada versión de Moodle MCP. El formato sigue [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y las versiones, [SemVer](https://semver.org/lang/es/).

`mcp-moodle update` solo instala versiones con release en GitHub. Una versión que aparece aquí sin release (0.4.5, 0.4.6 y 0.5.0) se publicó dentro de la siguiente que sí lo tuvo.

## [Sin publicar]

## [0.7.0] - 2026-12-16

Cambia el catálogo MCP: una herramienta reemplaza a dos de la 0.6.0. Un agente que las llamaba por su nombre debe usar `check_upload_availability`.

### Cambiado

- `check_upload_availability` reemplaza a `check_assignment_upload_availability` y `list_overdue_upload_availability`: con `assignment_id` o `url` revisa esa tarea; sin argumentos, todas las vencidas.
- El catálogo MCP que el agente lee en cada conversación pasa de ~30.100 a ~27.800 caracteres: los esquemas ya no publican los límites de tamaño (el servidor los sigue validando) y las instrucciones no repiten lo que dicen los parámetros.
- El texto extraído de un anexo o material se guarda en memoria: leerlo por tramos ya no vuelve a abrir el PDF entero (un PDF de 150 páginas en tres tramos pasa de 2,25 s a 0,78 s).
- `server.py` se divide por tema: `server_base`, `server_assignments`, `server_materials`, `server_course` y `server_documents`.
- La terminal usa un solo tema: texto gris claro, bordes discretos, un acento azul y el logo en degradado de grises. Verde y rojo quedan para «Conectado» y «Con problemas», y los avisos ya no salen en amarillo. `scripts/preview_theme.py` muestra el tema con cada acento propuesto.
- El encabezado y los banners del README siguen la misma paleta, y el README recupera las tildes que faltaban.

### Mantenimiento

- La CI mide la cobertura con `pytest-cov` (89 % de líneas) y falla si baja del 88 %.
- La suite de pruebas también se ejecuta en Windows y macOS, no solo la instalación.
- Ruff ordena los imports (regla `I`).
- Los títulos de Dependabot ya no repiten «(deps)».
- Informe de la [auditoría del 16 de diciembre de 2026](docs/informes/2026-12-16-auditoria.md).

## [0.6.0] - 2026-12-16

### Agregado

- **Material de estudio:** `list_course_materials` lista lo que el docente publicó en una materia y `read_course_material` lee un material, la última clase de una materia o una unidad entera para armar una guía de estudio, con el texto por tramos (`next_offset`).
- **Vida del curso:** `get_grades` (notas y progreso de entregas), `list_calendar_events` (agenda), `read_forum` y `reply_to_forum` (avisos, discusiones y respuestas), `list_quizzes` (cuestionarios, sin abrir intentos), `get_my_group` (integrantes del grupo, sin datos de contacto) y `list_notifications` (notificaciones y conversaciones).
- **Tareas vencidas:** `check_assignment_upload_availability` comprueba si una tarea todavía admite archivos y `list_overdue_upload_availability` revisa todas las vencidas.
- Cada mensaje de un foro indica con `mine` si lo escribió el estudiante y con `truncated` si se recortó.

### Cambiado

- `serve` mantiene Chromium y la sesión abiertos entre herramientas: una conversación arranca un solo navegador e inicia sesión una vez (#78).
- La línea de tiempo y la lista de cursos se piden a los servicios AJAX de Moodle en lugar de leer el Área personal, y las páginas de Moodle se cargan sin imágenes.
- `reply_to_forum` exige el `confirmation_token` de la vista previa para publicar: el token firma la discusión, el mensaje al que se responde y el texto exacto, así que no se puede publicar sin vista previa ni con un texto distinto del aprobado.
- Dependencias al día: Playwright 1.66, pypdf 7.3, sentry-sdk 2.78, tomlkit 0.15.3, pytest-xdist 3.9 y Ruff 0.17.7.

### Corregido

- `reply_to_forum` ya no da por publicado un texto porque otro mensaje termine igual o porque un compañero escribió lo mismo: compara el texto completo y solo con los mensajes del estudiante.
- `can_reply` ya no marca un foro como cerrado si un mensaje de un compañero dice «no puede responder»: solo lee los avisos de Moodle.
- La extracción de texto de un DOCX o PPTX se niega si el archivo ocupa más de 200 MB descomprimido, para que un ZIP malicioso no agote la memoria.
- La búsqueda omite los cursos con la matrícula suspendida, las subidas reconocen el área de entrega en vista de tabla y el cierre por inactividad del navegador se reprograma si el temporizador despierta antes.

### Seguridad

- Queda documentado un riesgo bajo de *DNS rebinding* al leer enlaces externos: la dirección se valida en Python y el navegador vuelve a resolver el nombre.

## [0.5.1] - 2026-11-17

Primera release desde la 0.4.4: reúne los cambios de 0.4.5, 0.4.6 y 0.5.0, que no tuvieron release propia. Las notas completas, commit por commit, están en la [release de GitHub](https://github.com/ElkinDelgado25/Moodle_Homework_assignment/releases/tag/v0.5.1).

## [0.5.0] - 2026-11-16 (sin release)

### Cambiado

- La CLI carga cada comando solo cuando se usa (de ~1,7 s a ~0,3 s en los comandos ligeros).
- La instalación usa Python 3.13 y compila el bytecode.
- Dependencias actualizadas a sus versiones estables, con el siguiente mayor como límite.
- CI en Python 3.11 y 3.13 con Chromium en caché, Ruff como análisis estático y Dependabot semanal.

## [0.4.6] - 2026-11-16 (sin release)

### Agregado

- `get_assignment` usa la prórroga del estudiante como cierre (`due_at`) y devuelve `original_due_at` y `cutoff_at` cuando Moodle los muestra (#77).

## [0.4.5] - 2026-11-15 (sin release)

### Agregado

- `get_assignment` devuelve la nota y la retroalimentación del docente de una tarea calificada, y `download_assignment_attachments` descarga sus archivos (#76).
- Auditoría del contrato de las herramientas entre el servidor y el agente.

### Cambiado

- `main.py` dividido en `core`, `assignment`, `listing` y el comando de terminal, y limpieza de código sin uso.

### Corregido

- Subidas, línea de tiempo, exportación con LibreOffice, figuras del PDF, protección de credenciales, Sentry, instalación desde el lockfile, configuración de agentes y nombres de curso.

## [0.4.4] - 2026-11-05

### Corregido

- `list_assignments` devolvía 0 tareas cuando la línea de tiempo se daba por vacía antes de que Moodle cargara las actividades.

## [0.4.3] - 2026-11-03

### Cambiado

- Mejoras internas.

## [0.4.2] - 2026-11-03

### Cambiado

- Reorganización interna de la arquitectura.

## [0.4.1] - 2026-11-03

### Corregido

- `mcp-moodle update` muestra el error real en Windows.

## [0.4.0] - 2026-11-02

### Agregado

- El servidor arma el entregable (portada, APA 7, DOCX y PDF), las subidas son más seguras, se reutiliza la sesión de Moodle y las herramientas devuelven respuestas más cortas.

## [0.3.4] - 2026-11-02

### Cambiado

- Guía de instalación simplificada y prueba de regresión de la lectura de la descripción.

## [0.3.3] - 2026-10-16

### Agregado

- Al verificar la cuenta se guardan el nombre visible y las materias de Mis cursos.
- `finish_delivery` copia el Word y el PDF al destino y abre el PDF.

## [0.3.2] - 2026-10-16

### Agregado

- El nombre verificado se guarda y el PDF terminado se abre al final.

## [0.3.1] - 2026-10-16

### Agregado

- `setup` actualiza a la release estable y sincroniza los agentes instalados.

## [0.2.0] - 2026-10-13

### Agregado

- `upload_assignment_files` adjunta entregables a una tarea, sin enviarla para calificar.
- `mcp-moodle update` instala la última release estable; `setup` y `status` avisan si hay una versión nueva.

## [0.1.1] - 2026-10-11

### Cambiado

- Aclaración de comandos: `mcp-moodle setup` abre el asistente y `moodle-mcp` arranca el servidor.

## [0.1.0] - 2026-10-09

Primera versión pública: consulta de tareas, fechas y estados, inicio de sesión con Microsoft, descarga de anexos, lectura de enlaces y servidor MCP.

[Sin publicar]: https://github.com/ElkinDelgado25/Moodle_Homework_assignment/compare/v0.7.0...HEAD
[0.7.0]: https://github.com/ElkinDelgado25/Moodle_Homework_assignment/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/ElkinDelgado25/Moodle_Homework_assignment/compare/v0.5.1...v0.6.0
[0.5.1]: https://github.com/ElkinDelgado25/Moodle_Homework_assignment/compare/v0.4.4...v0.5.1
[0.5.0]: https://github.com/ElkinDelgado25/Moodle_Homework_assignment/commit/92ef20f
[0.4.6]: https://github.com/ElkinDelgado25/Moodle_Homework_assignment/commit/a3212a3
[0.4.5]: https://github.com/ElkinDelgado25/Moodle_Homework_assignment/commit/f16f441
[0.4.4]: https://github.com/ElkinDelgado25/Moodle_Homework_assignment/compare/v0.4.3...v0.4.4
[0.4.3]: https://github.com/ElkinDelgado25/Moodle_Homework_assignment/compare/v0.4.2...v0.4.3
[0.4.2]: https://github.com/ElkinDelgado25/Moodle_Homework_assignment/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/ElkinDelgado25/Moodle_Homework_assignment/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/ElkinDelgado25/Moodle_Homework_assignment/compare/v0.3.4...v0.4.0
[0.3.4]: https://github.com/ElkinDelgado25/Moodle_Homework_assignment/compare/v0.3.3...v0.3.4
[0.3.3]: https://github.com/ElkinDelgado25/Moodle_Homework_assignment/compare/v0.3.2...v0.3.3
[0.3.2]: https://github.com/ElkinDelgado25/Moodle_Homework_assignment/compare/v0.3.1...v0.3.2
[0.3.1]: https://github.com/ElkinDelgado25/Moodle_Homework_assignment/compare/v0.2.0...v0.3.1
[0.2.0]: https://github.com/ElkinDelgado25/Moodle_Homework_assignment/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/ElkinDelgado25/Moodle_Homework_assignment/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/ElkinDelgado25/Moodle_Homework_assignment/releases/tag/v0.1.0
