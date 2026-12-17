# Auditoría de diciembre: escrituras en Moodle, CI, coste del catálogo y diseño del CLI

**Fecha:** 16 de diciembre de 2026
**Versión auditada:** `origin/main` (v0.5.1 más 26 commits) → 0.6.0
**Alcance:** publicación de versiones, herramientas que escriben en Moodle, extracción de anexos, calidad y CI, coste del catálogo MCP, diseño de la terminal y documentación.
**Método:** lectura del código, ejecución completa de la suite, medición de la cobertura y del catálogo publicado, pruebas en el Moodle local simulado y ejecución de la CI en Linux, Windows y macOS.

## Resumen

- El proyecto estaba sano: 403 pruebas en ~22 s y Ruff sin hallazgos. El hueco principal de noviembre, mantener Chromium abierto entre llamadas, ya estaba mergeado (#78).
- Lo más urgente era **publicar**: desde la v0.5.1 había 11 herramientas nuevas y el Chromium persistente, pero `mcp-moodle update` solo instala releases de GitHub. Se preparó la 0.6.0 con un `CHANGELOG.md`.
- `reply_to_forum` podía publicar sin vista previa y tenía dos falsos positivos. Ahora exige un token firmado de la vista previa y compara el texto completo, solo con los mensajes propios.
- Un DOCX o PPTX de pocos MB podía descomprimirse a varios GB al extraer su texto; ahora se rechaza si pasa de 200 MB descomprimido.
- La CI mide la cobertura (88,7 %, mínimo 88 %) y ejecuta la suite en Windows y macOS.
- El catálogo que el agente lee en cada conversación baja un 11,7 % y leer un PDF por tramos es ~3 veces más rápido.
- La terminal usa un solo tema: grises, un acento azul y verde/rojo solo para el estado de la conexión.

El trabajo quedó en tres PR apiladas: #86 (Fases 0 y 1), #87 (Fases 2 y 3) y #88 (Fases 4 y 5).

## 1. Versiones y publicación

| Hallazgo | Acción |
| --- | --- |
| El `main` local iba 26 commits por detrás de GitHub. | `git pull --ff-only`, sin conflictos. |
| La PR #84 de Dependabot (solo `uv.lock`) seguía abierta con la CI en verde. | Mergeada. |
| 0.4.5, 0.4.6 y 0.5.0 se subieron en `pyproject.toml` pero nunca tuvieron tag ni release. | `CHANGELOG.md` con todas las versiones; las que no tuvieron release están marcadas. |
| Los usuarios no recibían nada desde la v0.5.1. | Versión 0.6.0 en `pyproject.toml` y `uv.lock`. La release se crea al mergear #86 (el comando está en la PR). |

## 2. Herramientas que escriben en Moodle

### `reply_to_forum`

- **Antes:** el agente podía mandar `confirmed=true` en la primera llamada y saltarse la vista previa.
- **Ahora:** la vista previa devuelve un `confirmation_token`: un HMAC-SHA256 de la discusión, el mensaje al que se responde y el HTML exacto que se publicaría, con una clave que vive solo en el proceso del servidor. Publicar sin token, con el de otro texto o con el de otra discusión devuelve `invalid_arguments`. Si el servidor se reinicia, el token deja de valer y hay que repetir la vista previa.

### `already_posted`

- **Antes:** comparaba con `endswith` contra los mensajes de cualquier autor. Si un compañero ya había escrito «Gracias», la respuesta del estudiante no se publicaba.
- **Ahora:** cada mensaje lleva su autor y `mine` dice si es del estudiante (por el id de usuario de la sesión). Solo cuenta un mensaje propio con el mismo texto completo; si Moodle lo mostró recortado (`truncated`), basta con que coincida el inicio.

### `can_reply`

- **Antes:** buscaba «no puede responder» en toda la página, mensajes de compañeros incluidos.
- **Ahora:** busca solo en los avisos de Moodle, quitando los mensajes de la página antes de leerla.

### Extracción de anexos

- **Antes:** el límite de 30 MB se aplicaba al archivo comprimido. Un DOCX o PPTX puede descomprimirse a varios GB.
- **Ahora:** antes de abrirlo se suman los tamaños que declara `infolist()` y se rechaza por encima de 200 MB. Ese número basta, porque `zipfile` no lee más allá del tamaño declarado.

### Enlaces externos (riesgo bajo, documentado)

La dirección de un enlace se valida resolviendo el DNS en Python, pero Chromium lo resuelve otra vez al pedir la página. Un dominio que cambie de respuesta entre ambas consultas (*DNS rebinding*) podría apuntar a la red local. Para aprovecharlo, el atacante tendría que controlar el DNS de un enlace que el docente publicó en el curso. Queda descrito en `linked_content.validate_public_url` y en [MCP.md](../MCP.md).

## 3. Calidad y CI

| Tema | Antes | Después |
| --- | --- | --- |
| Cobertura | Sin medir | `pytest-cov` en la CI: 88,7 % de líneas al activarla (89,0 % al cerrar la auditoría), con `fail_under = 88` |
| Windows y macOS | Solo se probaba la instalación | La suite completa: Windows ~50 s, macOS arm64 ~86 s, macOS Intel ~94 s |
| Lógica propia de Windows | Ninguna prueba ejecutaba `os.startfile` ni los nombres reservados en Windows | Pruebas de `os.startfile`, de `open` en macOS y de archivos guardados con nombres de dispositivo ya limpiados (`_CON.pdf`) |
| Orden de imports | 66 hallazgos de la regla `I` | Regla activa, con `combine-as-imports`, en un commit aparte |
| Títulos de Dependabot | `chore(deps)(deps)` | Prefijos `chore` y `ci`; `include: "scope"` agrega «(deps)» |
| `server.py` | 1.251 líneas, 20 herramientas | ~130 líneas más cinco módulos por tema (`server_base`, `server_assignments`, `server_materials`, `server_course`, `server_documents`) |

La división de `server.py` no cambia el catálogo: se comparó el catálogo publicado antes y después, y solo cambió el orden de `upload_assignment_files`. Una prueba de arquitectura impide que los módulos de tema se importen entre sí.

## 4. Coste del catálogo para el agente

El agente lee el catálogo completo (descripciones, esquemas e instrucciones) al empezar cada conversación.

| Medida | Antes | Después |
| --- | --- | --- |
| Herramientas | 20 | 19 |
| Catálogo publicado (caracteres) | 30.144 | 27.823 |
| Lo que lee el modelo: descripciones, esquemas de entrada e instrucciones | 17.136 | 15.133 (−11,7 %) |

Cambios:

- `check_upload_availability` reemplaza a `check_assignment_upload_availability` y `list_overdue_upload_availability`: con `assignment_id` o `url` revisa esa tarea; sin argumentos, todas las vencidas.
- Los esquemas publicados ya no llevan `maxLength`, `maxItems`, `minLength` ni `minItems`. Pydantic los sigue validando en el servidor; hay una prueba de que un mensaje de 10.001 caracteres devuelve `invalid_arguments`.
- Las instrucciones y la descripción de `build_delivery_document` ya no repiten lo que dicen los parámetros.

No se unió la agenda con las notificaciones: responden preguntas distintas y juntarlas haría que cada consulta pidiera tres servicios a Moodle en lugar de uno o dos.

**Lectura por tramos.** `extract_text` volvía a abrir el archivo completo por cada tramo. Ahora el texto extraído se guarda en memoria con la ruta, la fecha de modificación y el tamaño como clave (hasta 16 archivos y 8 millones de caracteres). Un PDF de 150 páginas leído en tres tramos pasa de 2,25 s a 0,78 s.

## 5. Diseño del CLI

El tono amarillo salía del degradado rojo-naranja del logo (de `#ff9d62` a `#d6374b`) y de los avisos `[yellow]` del actualizador. Además, había colores sueltos en `setup.py`, `updates.py` y `scripts/install.py`.

| Función | Color |
| --- | --- |
| Texto | `#E6E8EB` |
| Secundario | `#8B9099` |
| Bordes | `#3A3F47` |
| Acento (títulos, opciones, avisos) | `#5B9CF5` |
| «Conectado» | `#3FB950` |
| «Con problemas» y fallos | `#F85149` |
| Logo | Degradado de grises, de `#F2F3F5` a `#7E848E` |

- Todos los colores salen de `ui.THEME`, con nombres por función. El resto del código escribe `[warning]…[/warning]` o `style="muted"`; una prueba falla si vuelve a aparecer un color suelto.
- `scripts/preview_theme.py` dibuja el panel, el menú y los avisos con cada acento propuesto (azul, verde menta y violeta). Se eligió el azul.
- `header.svg` y los banners del README siguen la misma paleta; cada logo de sistema conserva el color de su marca.

## 6. Documentación

- Se agregaron las tildes que faltaban en el README («única», «instalación», «contraseña», «más», «después», «opción», «configuración», «también», «están» y «próximas»).
- [MCP.md](../MCP.md) explica el token de `reply_to_forum`, el límite de los DOCX y PPTX, el riesgo de DNS rebinding y cómo medir la cobertura.

## Pendiente

- Crear la release v0.6.0 al mergear #86 (el comando está en la descripción de la PR) y, después de #87 y #88, una 0.7.0. Quitar dos herramientas cambia el catálogo que conocen los agentes.
- Instalar `uv` en el equipo de desarrollo: la auditoría usó el `.venv` del repo y una copia temporal de `uv`.
- Subir `fail_under` a medida que suba la cobertura.
- `scripts/install.py` y los `INSTALAR-*` también escriben sin tildes. No se cambiaron porque la auditoría solo cubría el README. Antes de corregirlos hay que probarlos en Windows: PowerShell 5.1 lee un `.ps1` sin BOM con la codificación local.
