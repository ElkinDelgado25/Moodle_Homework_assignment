<p align="center">
  <img src="docs/assets/readme/header.svg" width="1000" alt="Moodle MCP · Aula Moodle. Encabezado inspirado en mcp-moodle setup.">
</p>

<h1 align="center">Moodle MCP</h1>

<p align="center">
  Conecta tu cuenta de Moodle con tu agente y trabaja desde una sola conversación.
</p>

<p align="center">
  <a href="#instalacion">Instalación</a> ·
  <a href="#opciones-extras">Opciones extras</a> ·
  <a href="#entregables">Entregables</a> ·
  <a href="docs/MCP.md">Guía MCP</a> ·
  <a href="docs/DOCUMENT_OUTPUT.md">Documentos</a>
</p>

| Consulta tus tareas | Descarga los anexos | Prepara tus documentos |
| :--- | :--- | :--- |
| Próximas cinco pendientes, materia y tiempo restante. | Descarga autenticada con la misma sesión de Moodle. | DOCX y PDF con portada ULEAM, APA 7 y Times New Roman. |

Compatible con **Codex, Claude Code, Cursor, Google Antigravity y Copilot**. Usa Python, `uv` y Playwright. Las instrucciones y los anexos se consultan cuando eliges una tarea para trabajar en ella.

<p align="center">
  <a href="https://openai.com/codex" title="Codex"><img src="docs/assets/readme/agents/codex-reference.png" width="38" height="38" style="border-radius: 50%;" alt="Codex"></a>
  &nbsp;&nbsp;
  <a href="https://www.anthropic.com/claude-code" title="Claude Code"><img src="docs/assets/readme/agents/claude-code.svg" width="38" height="38" style="border-radius: 50%;" alt="Claude Code"></a>
  &nbsp;&nbsp;
  <a href="https://cursor.com/" title="Cursor"><img src="docs/assets/readme/agents/cursor-reference.png" width="38" height="38" style="border-radius: 50%;" alt="Cursor"></a>
  &nbsp;&nbsp;
  <a href="https://antigravity.google/" title="Google Antigravity"><img src="docs/assets/readme/agents/antigravity-reference.png" width="38" height="38" style="border-radius: 50%;" alt="Google Antigravity"></a>
  &nbsp;&nbsp;
  <a href="https://github.com/features/copilot" title="GitHub Copilot"><img src="docs/assets/readme/agents/copilot.svg" width="38" height="38" style="border-radius: 50%;" alt="GitHub Copilot"></a>
</p>

<p align="center"><sub>Codex &nbsp;·&nbsp; Claude Code &nbsp;·&nbsp; Cursor &nbsp;·&nbsp; Google Antigravity &nbsp;·&nbsp; Copilot</sub></p>

---

## Requisitos

- Windows 11 o Windows Server 2019+, macOS 14+, o Linux con las bibliotecas necesarias para Chromium. El CI comprueba Windows Server 2025, Ubuntu 24.04, Arch Linux y macOS 15 en Intel y Apple Silicon.
- `uv`; obtiene Python 3.13 automáticamente si hace falta (se acepta 3.11 o posterior).
- Una cuenta activa en Moodle, acceso a Internet y un agente compatible instalado.

Los requisitos del navegador se basan en la [documentación oficial de Playwright](https://playwright.dev/python/docs/intro).

<a id="instalacion"></a>

## Elige tu sistema

La única instalación soportada consiste en clonar este repositorio con Git. Consulta [INSTALL.md](docs/INSTALL.md).

<table>
  <tr>
    <td align="center"><a href="#windows"><img src="docs/assets/readme/windows.svg" width="42" height="42" alt="Windows"><br><strong>Windows</strong></a><br>PowerShell</td>
    <td align="center"><a href="#debian"><img src="docs/assets/readme/debian.svg" width="42" height="42" alt="Debian"><br><strong>Debian y derivados</strong></a><br>apt</td>
    <td align="center"><a href="#arch"><img src="docs/assets/readme/archlinux.svg" width="42" height="42" alt="Arch Linux"><br><strong>Arch y derivados</strong></a><br>pacman</td>
    <td align="center"><a href="#macos"><img src="docs/assets/readme/apple.svg" width="42" height="42" alt="Apple"><br><strong>macOS</strong></a><br>Intel / Apple Silicon</td>
  </tr>
</table>

Instala `uv` siguiendo el bloque de tu sistema y abre una terminal nueva. Los comandos de instalación de `uv` proceden de su [guía oficial](https://docs.astral.sh/uv/getting-started/installation/).

---

<a id="windows"></a>

<img src="docs/assets/readme/windows-section.svg" width="1000" alt="Windows — PowerShell">

### Windows — PowerShell

Clona el repositorio y entra en su carpeta:

```powershell
git clone https://github.com/ElkinDelgado25/Moodle_Homework_assignment.git
cd .\Moodle_Homework_assignment
```

Luego ejecuta el instalador incluido:

```powershell
powershell -ExecutionPolicy Bypass -File .\INSTALAR-WINDOWS.ps1
```

El instalador prepara `uv`, deja `mcp-moodle` en el PATH, descarga Chromium y abre el asistente para configurar Moodle y conectar un agente. Cierra las terminales que ya estaban abiertas y abre una nueva para usar el comando desde cualquier carpeta.

### Configurar otra cuenta o más agentes

```powershell
mcp-moodle setup
```

El asistente permite cambiar las credenciales o conectar otro agente.

---


<a id="debian"></a>

<img src="docs/assets/readme/debian-section.svg" width="1000" alt="Debian y derivados">

### Debian y derivados

1. Clona el repositorio:

   ```bash
   git clone https://github.com/ElkinDelgado25/Moodle_Homework_assignment.git
   ```

2. Entra en la carpeta del repositorio:

   ```bash
   cd Moodle_Homework_assignment
   ```

3. Ejecuta el instalador:

   ```bash
   bash ./INSTALAR-DEBIAN.sh
   ```

El instalador muestra tres secciones con Rich y tiempos estimados. Deja `mcp-moodle` en el PATH, pregunta antes de instalar las bibliotecas de Chromium y solicita la contraseña de `sudo` una sola vez si aceptas. Abre una terminal nueva para usar el comando desde cualquier carpeta.

Para configurar otra cuenta o conectar más agentes:

```bash
mcp-moodle setup
```

---

<a id="arch"></a>

<img src="docs/assets/readme/archlinux-section.svg" width="1000" alt="Arch Linux y derivados">

### Arch Linux y derivados

1. Clona el repositorio:

   ```bash
   git clone https://github.com/ElkinDelgado25/Moodle_Homework_assignment.git
   ```

2. Entra en la carpeta del repositorio:

   ```bash
   cd Moodle_Homework_assignment
   ```

3. Ejecuta el instalador:

   ```bash
   bash ./INSTALAR-ARCH.sh
   ```

El instalador prepara `uv`, deja `mcp-moodle` en el PATH, instala el paquete `chromium` y abre el asistente de Moodle. Puede pedir la contraseña de `sudo`. Abre una terminal nueva para usar el comando desde cualquier carpeta.

Para configurar otra cuenta o conectar más agentes:

```bash
mcp-moodle setup
```

---

<a id="macos"></a>

<img src="docs/assets/readme/apple-section.svg" width="1000" alt="macOS — Intel y Apple Silicon">

### macOS — Intel y Apple Silicon

1. Clona el repositorio:

   ```bash
   git clone https://github.com/ElkinDelgado25/Moodle_Homework_assignment.git
   ```

2. Entra en la carpeta del repositorio:

   ```bash
   cd Moodle_Homework_assignment
   ```

3. Ejecuta el instalador:

   ```bash
   bash ./INSTALAR-MACOS.sh
   ```

El instalador prepara `uv`, deja `mcp-moodle` en el PATH y abre el asistente. Usa una terminal nativa de tu Mac; `uv` y Playwright descargan Python y Chromium para su arquitectura. El asistente guarda la cuenta en `~/Library/Application Support/moodle-homework-assignment/`. Abre una terminal nueva para usar el comando desde cualquier carpeta.

Para configurar otra cuenta o conectar más agentes:

```bash
mcp-moodle setup
```

`mcp-moodle run` muestra el panel de Aula Moodle. Si ya tienes una cuenta guardada, elige **3. Validar cuenta** para comprobar el acceso. También puedes usar `mcp-moodle status`. Sigue [los pasos completos de instalación](docs/INSTALL.md).

---

<a id="opciones-extras"></a>

## Opciones extras

Después de instalar, abre una terminal nueva y usa estos comandos desde cualquier carpeta:

| Opción | Comando |
| --- | --- |
| Ver el estado de la cuenta | `mcp-moodle status` |
| Buscar e instalar una release estable | `mcp-moodle update` |
| Actualizar a la última release, configurar la cuenta y sincronizar agentes | `mcp-moodle setup` |
| Actualizar y sincronizar agentes sin preguntas de cuenta | `mcp-moodle setup --sync-only` |
| Consultar las próximas tareas pendientes | `mcp-moodle tasks` |
| Consultar tareas vencidas | `mcp-moodle tasks --mode overdue` |
| Revisar todas las materias | `mcp-moodle tasks --mode all` |
| Abrir de nuevo el panel de configuración | `mcp-moodle run` |

Para integrar Moodle con Codex, Claude, Cursor, Antigravity o Copilot, usa el asistente con `setup`. Cursor también detecta la configuración incluida en [.cursor/mcp.json](.cursor/mcp.json) al abrir este repositorio. Los comandos manuales y las herramientas MCP están explicados en [MCP.md](docs/MCP.md).

`setup` instala automáticamente una release estable más nueva y continúa con el código actualizado. Al conectar un agente, sincroniza también los agentes instalados y las conexiones existentes de Moodle, conservando la cuenta de cada conexión y las otras entradas MCP. Usa `--skip-update` para configurar sin buscar releases. Recarga el MCP en los clientes abiertos al terminar.

Actualiza con `mcp-moodle update`; las instrucciones están en [INSTALL.md](docs/INSTALL.md).

## Entregables

Al pedir resolver una tarea, el agente lee la consigna con `get_assignment()`, descarga los anexos y redacta el contenido. El entregable lo genera el servidor con `build_delivery_document()`: arma la portada ULEAM, aplica APA 7 y crea dos archivos con el mismo nombre:

- Un DOCX editable en Word o WPS Office.
- Su PDF, exportado con LibreOffice si está instalado o con el renderizador integrado, que no necesita programas externos.

Antes de copiarlos, el servidor los verifica: campos de portada completos, PDF legible y enlaces presentes. Nunca sobrescribe archivos y después abre el PDF. La portada ULEAM y el logo están en [academic-cover.docx](src/moodle_tasks/assets/academic-cover.docx) y [uleam-logo.png](src/moodle_tasks/assets/uleam-logo.png). Consulta los [entregables](docs/DOCUMENT_OUTPUT.md) para el formato del contenido y la [referencia del MCP](docs/MCP.md) para todas las herramientas.

## Notas

- Si Moodle responde con un error como `HTTP 502`, la consulta no se completó. Vuelve a intentarlo cuando el servidor esté disponible.
- La búsqueda rápida pide a Moodle todas las entregas futuras de la línea de tiempo (si ese servicio no está disponible, lee la línea de tiempo con su filtro); la completa consulta los índices de las materias visibles en Mis cursos, con el filtro que tengas elegido en esa vista. Ambas muestran su alcance. Si no encuentra resultados, no puede descartar tareas fuera de esa cobertura.
- Para identificar pendientes comprueba los datos de entrega y nota disponibles en los listados: una actividad ya calificada o que indique no subir documentos no se cuenta como pendiente solo por figurar sin entrega.
- Las cuentas institucionales de ULEAM usan Microsoft 365 y la selección del mismo perfil cuando aparece «Use a different account». Si Microsoft exige CAPTCHA, códigos o verificación adicional, el programa no los resuelve ni afirma que la sesión esté validada.
- Si tienes una prórroga, `get_assignment()` usa la fecha prorrogada como cierre y devuelve aparte el cierre original y la fecha límite para entregas tardías.
- Cuando una tarea ya está calificada, `get_assignment()` devuelve la nota, quién calificó y cuándo, y los comentarios del docente; `download_assignment_attachments()` descarga también los archivos corregidos. Consultarlos no modifica nada en Moodle.
- Puedes pedir «resume la última clase de Aplicaciones Móviles»: `read_course_material(course=...)` elige el material más reciente de esa materia y devuelve su texto en una sola llamada. Para estudiar o resolver una tarea con el material de clase, `list_course_materials()` lista lo que el docente publicó en una materia (diapositivas, guías, lecturas, enlaces) y `read_course_material()` devuelve su texto; los archivos quedan en `Documentos/Moodle/Material de estudio/<materia>`. Leer el material no modifica nada en Moodle.
- También puedes preguntar por tus notas y el progreso de cada materia (`get_grades`), lo que viene en el calendario (`list_calendar_events`), los avisos y foros (`read_forum`), los cuestionarios (`list_quizzes`), tu grupo (`get_my_group`) y tus notificaciones (`list_notifications`), o pedir una guía de estudio de una unidad (`read_course_material` con `course` y `section`). Responder en un foro (`reply_to_forum`) siempre muestra antes el texto y solo publica cuando lo apruebas. Nunca responde cuestionarios.
- El programa nunca envía una tarea para calificar. Solo cambia algo en Moodle cuando le pides subir archivos: entonces `upload_assignment_files` adjunta los archivos y guarda la entrega (como borrador si la tarea exige pulsar «Enviar tarea»; si no lo exige, Moodle puede mostrarla ya como enviada) y, si autorizas reemplazarlos (`replace_existing=true`), sustituye los archivos que ya estaban en esa entrega. Consultar tareas, descargar adjuntos y preparar documentos no modifica nada en Moodle.
- Cada comando carga solo lo que necesita y el instalador deja el bytecode compilado, así que `status` o `tasks` responden en menos de medio segundo. Las mediciones y los ajustes por plataforma están en [Rendimiento](docs/RENDIMIENTO.md).

---

<p align="center">
  <a href="docs/INSTALL.md">Instalación completa</a> ·
  <a href="docs/MCP.md">Conexión de agentes</a> ·
  <a href="docs/RENDIMIENTO.md">Rendimiento</a> ·
  <a href="docs/assets/readme/SOURCES.md">Créditos visuales</a>
</p>
