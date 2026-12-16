"""Material de estudio de los cursos: el índice de recursos de una materia y el texto de cada material.

El índice sale de /course/resources.php, la página estándar de Moodle que lista archivos, carpetas,
páginas, libros y enlaces de un curso con su sección y descripción, sin depender del tema del curso.
"""

import re
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qs, urldefrag, urljoin, urlsplit

from playwright.sync_api import Error as PlaywrightError, Page

from .auth import login, open_authenticated_page
from .config import Config
from .downloads import download_attachment
from .extract import MAX_FILE_CHARS, extract_text
from .linked_content import slice_text, fetch_link_texts, moodle_link_text
from .listing import course_name
from .profile import subject_key
from .urls import moodle_path, parse_id, same_origin

MAX_MATERIAL_CHARS = 40_000     # texto por llamada; el resto se pide con offset
MAX_FOLDER_FILES = 20
MAX_DESCRIPTION = 300
MATERIAL_PATH = re.compile(r"/mod/([a-z0-9_]+)/view\.php")
FILE_ICON = re.compile(r"/f/([a-z0-9_-]+)")
NO_TEXT = "Este formato no tiene texto extraíble aquí; ábrelo desde path."

RESOURCE_ROWS = """rows => rows.map(row => {
    const cells = Array.from(row.querySelectorAll('td'));
    const nameCell = cells.find(cell => cell.querySelector("a[href*='/mod/']"));
    if (!nameCell) return {section: cells.length ? (cells[0].innerText || '').trim() : '', url: ''};
    const link = nameCell.querySelector("a[href*='/mod/']");
    const icon = link.querySelector('img');
    const position = cells.indexOf(nameCell);
    return {
        section: position > 0 ? (cells[0].innerText || '').trim() : '',
        url: link.href, name: (link.innerText || '').trim(), icon: icon ? icon.src : '',
        description: cells.slice(position + 1).map(cell => (cell.innerText || '').trim()).join(' ').trim(),
    };
})"""


def material_reference(url: str, base_url: str) -> tuple[str, int]:
    """(tipo de actividad, id) de un enlace /mod/<tipo>/view.php?id=... del Moodle configurado."""
    try:
        path = moodle_path(urldefrag(url)[0], base_url)
        values = parse_qs(urlsplit(url).query).get("id", [])
    except ValueError:
        path, values = None, []
    match = MATERIAL_PATH.fullmatch(path or "")
    identifier = parse_id(values[0]) if len(values) == 1 else None
    if match is None or identifier is None:
        raise ValueError("La URL debe ser un material del Moodle configurado (/mod/<tipo>/view.php?id=...), "
                         "tal como la devuelve list_course_materials.")
    return match.group(1), identifier


def match_courses(courses: dict[str, str], query: str) -> list[tuple[str, str]]:
    """Cursos que corresponden al id o al nombre indicado, sin distinguir tildes ni mayúsculas.

    Un nombre de materia idéntico gana a las coincidencias parciales («Datos» frente a «Estructura de datos»).
    """
    named = [(course_id, course_name(name) or name) for course_id, name in courses.items()]
    wanted = query.strip()
    if wanted.isdigit():
        return [item for item in named if item[0] == wanted]
    key = subject_key(wanted)
    if not key:
        return []
    exact = [item for item in named if subject_key(item[1]) == key]
    if exact:
        return exact
    return [item for item, (_, raw) in zip(named, courses.items(), strict=True)
            if key in subject_key(item[1]) or key in subject_key(raw)]


def materials_from_rows(rows: list[dict], base_url: str) -> list[dict]:
    """Filas del índice de recursos: cada material con la sección en la que está (Moodle solo la escribe en la
    primera fila de cada sección)."""
    materials, section = [], ""
    for row in rows:
        if row.get("section"):
            section = " ".join(str(row["section"]).split())
        url = urldefrag(str(row.get("url") or ""))[0]
        try:
            kind, _ = material_reference(url, base_url)
        except ValueError:
            continue
        item = {"name": " ".join(str(row.get("name") or "").split()), "kind": kind, "section": section, "url": url}
        icon = FILE_ICON.search(str(row.get("icon") or ""))
        if kind == "resource" and icon:
            item["file_type"] = icon.group(1)
        description = " ".join(str(row.get("description") or "").split())
        if description:
            item["description"] = description[:MAX_DESCRIPTION]
        materials.append(item)
    return materials


def course_materials(page: Page, config: Config, course_id: str) -> list[dict]:
    open_authenticated_page(page, f"{config.base_url}/course/resources.php?id={course_id}", config)
    rows = page.locator("#region-main table tbody tr, [role='main'] table tbody tr").evaluate_all(RESOURCE_ROWS)
    return materials_from_rows(rows if isinstance(rows, list) else [], config.base_url)


MAX_CLASS_MATERIALS = 3         # más archivos subidos el mismo día son una publicación en bloque, no una clase
DATE_REQUESTS = 6               # fechas pedidas a la vez
UNREADABLE_TYPES = frozenset({"archive"})
# HEAD sigue la redirección del recurso hasta pluginfile, que da la fecha del archivo en Last-Modified.
FILE_DATES = """async ([urls, limit, timeout]) => {
    const dates = new Array(urls.length).fill(null);
    let next = 0;
    async function worker() {
        while (next < urls.length) {
            const index = next++;
            const controller = new AbortController();
            const timer = setTimeout(() => controller.abort(), timeout);
            try {
                const response = await fetch(urls[index], {method: 'HEAD', credentials: 'same-origin',
                                                           redirect: 'follow', signal: controller.signal});
                if (response.ok && response.url.includes('/pluginfile.php/')) {
                    dates[index] = response.headers.get('last-modified');
                }
            } catch (error) {
                dates[index] = null;
            } finally {
                clearTimeout(timer);
            }
        }
    }
    await Promise.all(Array.from({length: Math.min(limit, urls.length)}, worker));
    return dates;
}"""


def material_dates(page: Page, materials: list[dict]) -> list[str | None]:
    """Fecha local de subida del archivo de cada recurso, o None si Moodle no la da.

    La página abierta debe ser del mismo Moodle: las peticiones salen de ella con su sesión.
    """
    urls = [f"{item['url']}&redirect=1" for item in materials]
    if not urls:
        return []
    try:
        values = page.evaluate(FILE_DATES, [urls, DATE_REQUESTS, 15_000])
    except PlaywrightError:
        return [None] * len(urls)
    dates: list[str | None] = []
    for value in values if isinstance(values, list) and len(values) == len(urls) else [None] * len(urls):
        try:
            dates.append(parsedate_to_datetime(value).astimezone().replace(tzinfo=None).isoformat() if value else None)
        except (TypeError, ValueError):
            dates.append(None)
    return dates


def latest_class_candidates(materials: list[dict]) -> list[dict]:
    """Materiales que pueden ser una clase: sin la sección general ni comprimidos, salvo que no haya otros."""
    readable = [item for item in materials if item.get("file_type") not in UNREADABLE_TYPES] or list(materials)
    return [item for item in readable if item.get("section")] or readable


def section_materials(materials: list[dict], section: str) -> list[dict]:
    """Materiales legibles de una unidad, buscada por su nombre o su número («unidad 2», «pilas y colas»).

    El número se compara completo: «Unidad 1» no incluye la «Unidad 10».
    """
    wanted = subject_key(section)
    if not wanted:
        return []
    pattern = re.compile(r"(?<![0-9])" + re.escape(wanted) + r"(?![0-9])")
    return [item for item in materials
            if item.get("file_type") not in UNREADABLE_TYPES and pattern.search(subject_key(item.get("section")))]


def latest_class(materials: list[dict]) -> tuple[list[dict], str]:
    """Material de la última clase y en qué se basa la elección: «date», «bulk_upload», «course_order» o «none».

    La sección general (sin nombre: sílabo, presentación) y los comprimidos no son una clase, salvo que no
    haya otra cosa. Si los archivos se subieron en días distintos, la última clase es lo subido el día más
    reciente; si ese día se subieron muchos (una unidad entera de golpe), solo el último. Si todo llegó a la
    vez (un curso importado o publicado por adelantado), la fecha no distingue nada y se toma el último
    material en el orden del curso.
    """
    candidates = latest_class_candidates(materials)
    if not candidates:
        return [], "none"
    days = {item["uploaded_at"][:10] for item in candidates if item.get("uploaded_at")}
    if len(days) > 1:
        newest = max(days)
        group = [item for item in candidates if (item.get("uploaded_at") or "")[:10] == newest]
        if len(group) <= MAX_CLASS_MATERIALS:
            return group, "date"
        # max() devuelve el primero de un empate; reversed hace que gane el que va después en el curso.
        return [max(reversed(group), key=lambda item: item["uploaded_at"])], "bulk_upload"
    return [candidates[-1]], "course_order"


def _with_text(item: dict, max_chars: int, offset: int = 0) -> dict:
    extracted = extract_text(Path(item["path"]), max_chars, offset)
    return {**item, **(extracted or {"text_error": NO_TEXT})}


def _read_file(page: Page, config: Config, url: str, directory: Path, offset: int, limit: int) -> dict:
    saved = download_attachment(page, config, url, directory)
    extracted = extract_text(Path(saved["path"]), limit, offset)
    result = {"files": [saved]}
    if "text" not in extracted:
        result["text_error"] = extracted.get("text_error", NO_TEXT)
        return result
    result.update(content=extracted["text"], total_chars=extracted["text_chars"],
                  truncated=bool(extracted.get("text_truncated")))
    if offset:
        result["offset"] = offset
    if result["truncated"]:
        result["next_offset"] = offset + len(extracted["text"])
    return result


def _folder_files(page: Page, config: Config, view: str) -> list[str]:
    open_authenticated_page(page, view, config)
    links = page.locator("#region-main a[href*='pluginfile.php'], [role='main'] a[href*='pluginfile.php']") \
        .evaluate_all("aa => aa.map(a => a.href)")
    files = []
    for link in links if isinstance(links, list) else []:
        # forcedownload y el fragmento no cambian el archivo: sin ellos no se repite.
        url = urldefrag(str(link))[0].split("?", 1)[0]
        if same_origin(url, config.base_url) and "/pluginfile.php/" in (moodle_path(url, config.base_url) or ""):
            files.append(url)
    return list(dict.fromkeys(files))


def _url_target(page: Page, config: Config, view: str) -> str:
    """Destino de una actividad URL: Moodle redirige a él con redirect=1."""
    for attempt in range(2):
        response = page.context.request.get(f"{view}&redirect=1", max_redirects=0, timeout=15_000)
        try:
            location = response.headers.get("location") if response.status in (301, 302, 303, 307, 308) else None
        finally:
            response.dispose()
        if location:
            target = urljoin(view, location)
            if "/login/" not in urlsplit(target).path or not same_origin(target, config.base_url):
                return target
            if attempt == 0:
                login(page, config)
                continue
        break
    # Sin redirección (p. ej. la URL se muestra incrustada): el enlace visible de la actividad.
    open_authenticated_page(page, view, config)
    link = page.locator(".urlworkaround a[href], #region-main .box a[href]").first
    if link.count():
        return link.get_attribute("href") or view
    raise ValueError("Moodle no mostró el destino de este enlace; ábrelo en Moodle.")


def read_material(browser, page: Page, config: Config, url: str, directory: Path, offset: int = 0,
                  progress=None, max_chars: int | None = None) -> dict:
    """Texto de un material: archivo, carpeta, página, libro o enlace. Los archivos quedan en directory.

    max_chars reparte el texto cuando se leen varios materiales en una llamada.
    """
    limit = max_chars or MAX_MATERIAL_CHARS
    kind, identifier = material_reference(url, config.base_url)
    view = f"{config.base_url}/mod/{kind}/view.php?id={identifier}"
    if kind == "assign":
        raise ValueError("Es una tarea, no un material: léela con get_assignment.")
    result: dict = {"url": view, "kind": kind}
    if kind == "folder":
        if offset:
            raise ValueError("offset solo sirve para un archivo o una página; en una carpeta abre path de cada archivo.")
        files = _folder_files(page, config, view)
        result.update(file_count=len(files), files=[], errors=[])
        remaining = limit
        for index, file_url in enumerate(files[:MAX_FOLDER_FILES]):
            if progress is not None:
                progress(index, min(len(files), MAX_FOLDER_FILES), f"Descargando archivo {index + 1} de la carpeta")
            try:
                saved = download_attachment(page, config, file_url, directory)
            except Exception as error:
                result["errors"].append({"url": file_url, "error": str(error).splitlines()[0][:300]})
                continue
            item = _with_text(saved, max(0, min(MAX_FILE_CHARS, remaining)))
            remaining -= len(item.get("text", ""))
            result["files"].append(item)
        result["incomplete"] = bool(result["errors"]) or len(files) > MAX_FOLDER_FILES
        return result
    if kind == "resource":
        return {**result, **_read_file(page, config, f"{view}&redirect=1", directory, offset, limit)}
    if kind == "url":
        target = _url_target(page, config, view)
        result["target_url"] = target
        path = moodle_path(target, config.base_url)
        if path is not None and "/pluginfile.php/" in path:
            return {**result, **_read_file(page, config, target, directory, offset, limit)}
        if path is not None:
            text = moodle_link_text(page, config, {"url": target})["text"]
        else:
            fetched = fetch_link_texts(browser, [{"name": "", "url": target}])[0]
            if isinstance(fetched, Exception):
                # El destino queda en el resultado: el estudiante puede abrirlo aunque no se pueda leer aquí.
                return {**result, "error": str(fetched).splitlines()[0][:300]}
            text = fetched["text"]
        slice_text(result, text, offset, limit)
        return result
    # Páginas, libros y otras actividades de Moodle: su texto con la sesión. Un libro se lee completo
    # desde su vista de impresión, no capítulo por capítulo.
    target = f"{config.base_url}/mod/book/tool/print/index.php?id={identifier}" if kind == "book" else view
    slice_text(result, moodle_link_text(page, config, {"url": target})["text"], offset, limit)
    return result
