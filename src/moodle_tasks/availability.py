"""Consulta del formulario de entrega sin modificar ni enviar archivos."""

from playwright.sync_api import Page

from .assignment import read_assignment
from .auth import open_authenticated_page
from .config import Config
from .errors import MoodleHTTPError
from .uploads import CLOSED, _add_control, _is_save_control, _limit, _wait_for_filemanager_ready


def check_upload_availability(page: Page, config: Config, assignment_id: int) -> dict:
    url = f"{config.base_url}/mod/assign/view.php?id={assignment_id}"
    task = read_assignment(page, url, config)
    result = {"assignment_id": assignment_id, "title": task.title, "due_at": task.due_at,
              "original_due_at": task.original_due_at, "cutoff_at": task.cutoff_at,
              "submitted": task.submitted, "upload_available": None}
    region = page.locator("#region-main, main").first
    text = region.inner_text() if region.count() else ""
    # La consigna puede mencionar cierres sin que la actividad esté cerrada.
    flatten = lambda value: " ".join(value.replace("\xa0", " ").split())  # noqa: E731
    text = flatten(text).replace(flatten(task.content), " ") if task.content else flatten(text)
    if CLOSED.search(text):
        return {**result, "upload_available": False, "reason": "Moodle indica que la actividad está cerrada para entregas."}

    try:
        open_authenticated_page(page, f"{url}&action=editsubmission", config)
    except MoodleHTTPError as error:
        region = page.locator("#region-main, main").first
        error_text = region.inner_text() if region.count() else ""
        if error.status in (403, 404) and "error/nopermission" in error_text.lower():
            return {**result, "upload_available": False,
                    "reason": "Moodle deniega el acceso al formulario de entrega para esta cuenta."}
        raise
    managers = page.locator(".filemanager")
    if not managers.count():
        region = page.locator("#region-main, main").first
        edit_text = region.inner_text() if region.count() else ""
        if CLOSED.search(edit_text):
            return {**result, "upload_available": False, "reason": "Moodle indica que la actividad está cerrada para entregas."}
        return {**result, "reason": "Moodle no mostró un formulario de archivos; no se puede confirmar la disponibilidad."}
    manager = managers.first
    try:
        _wait_for_filemanager_ready(page, manager)
    except RuntimeError:
        return {**result, "reason": "El formulario de archivos no terminó de cargar; no se puede confirmar la disponibilidad."}
    add = _add_control(manager)
    controls = page.locator("form button, form input[type='submit']")
    save = any(control.is_visible() and control.is_enabled() and _is_save_control(control)
               for control in controls.all())
    maxfiles = _limit(page, manager, "maxfiles")
    if add is not None and add.is_enabled() and save and maxfiles != 0:
        return {**result, "upload_available": True,
                "reason": "Moodle muestra un formulario habilitado para adjuntar y guardar archivos."}
    return {**result, "reason": "El formulario no muestra todos los controles habilitados; no se puede confirmar la disponibilidad."}
