"""Notas del estudiante y progreso de entregas, leídos del libro de calificaciones y del índice de tareas.

Los servicios de calificaciones suelen estar deshabilitados para los estudiantes: las páginas del
informe general (/grade/report/overview) y del informe de usuario (/grade/report/user) siempre existen.
"""

import re
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Page

from .auth import open_authenticated_page
from .config import Config
from .core import submission_state
from .listing import course_name
from .urls import assignment_view_id, moodle_path, parse_id

EMPTY_GRADE = frozenset({"", "-", "–"})
LEVEL = re.compile(r"\blevel(\d+)\b")
GRADE_COLUMNS = {"column-weight": "weight", "column-grade": "grade", "column-range": "range",
                 "column-percentage": "percentage", "column-feedback": "feedback",
                 "column-contributiontocoursetotal": "contribution"}

TABLE_ROWS = """rows => rows.map(row => ({
    cells: Array.from(row.querySelectorAll('th, td')).map(cell => (cell.innerText || '').trim()),
    url: (row.querySelector('a[href]') || {}).href || null,
}))"""
REPORT_ROWS = """rows => rows.map(row => Array.from(row.querySelectorAll('th, td')).map(cell => ({
    cls: cell.className || '', text: (cell.innerText || '').trim(),
})))"""


def _grade(value: str) -> str | None:
    value = " ".join(value.split())
    return None if value in EMPTY_GRADE else value


def overview_from_rows(rows: list[dict], base_url: str) -> list[dict]:
    """Filas del informe general: cada curso con su nota total (None si todavía no tiene)."""
    courses = []
    for row in rows:
        url = row.get("url") or ""
        cells = row.get("cells") or []
        if not url or len(cells) < 2 or moodle_path(url, base_url) not in ("/course/user.php", "/grade/report/user/index.php"):
            continue
        values = parse_qs(urlsplit(url).query).get("id", [])
        course_id = parse_id(values[0]) if len(values) == 1 else None
        if course_id:
            courses.append({"course_id": course_id, "course": course_name(cells[0]), "grade": _grade(cells[-1])})
    return courses


def grade_items_from_rows(rows: list[list[dict]]) -> list[dict]:
    """Ítems del informe de usuario con la categoría a la que pertenecen (P1 › Actuación...).

    Moodle escribe la categoría en su propia fila con un nivel (levelN); los ítems y los totales de
    categoría van debajo con un nivel mayor. La categoría raíz (el nombre del curso) se omite.
    """
    categories: dict[int, str] = {}
    items = []
    for row in rows:
        name_cell = next((cell for cell in row if "column-itemname" in cell.get("cls", "")), None)
        if name_cell is None:
            continue
        match = LEVEL.search(name_cell["cls"])
        level = int(match.group(1)) if match else 0
        text = name_cell["text"].strip()
        if "category" in name_cell["cls"].split():
            categories = {key: value for key, value in categories.items() if key < level}
            if level > 1:
                categories[level] = " ".join(text.split())
            continue
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        kind, name = (lines[0], " ".join(lines[1:])) if len(lines) > 1 else ("", " ".join(lines))
        item = {"name": name, "type": kind,
                "category": " › ".join(value for key, value in sorted(categories.items()) if key < level)}
        for cell in row:
            for column, field in GRADE_COLUMNS.items():
                if column in cell.get("cls", "").split():
                    value = " ".join(cell["text"].split())
                    if field == "grade":
                        item["grade"] = _grade(value)
                    elif value and value not in EMPTY_GRADE:
                        item[field] = value
        item.setdefault("grade", None)
        items.append(item)
    return items


def _cell(cells: list[str], index: int | None) -> str:
    return " ".join(cells[index].split()) if index is not None and index < len(cells) else ""


def assignment_progress(headers: list[str], rows: list[dict], base_url: str) -> dict:
    """Entregas de una materia según su índice de tareas: total, entregadas, calificadas y pendientes."""
    columns = {re.sub(r"\s+", " ", header).strip().lower(): index for index, header in enumerate(headers)}

    def column(*names: str) -> int | None:
        return next((columns[name] for name in names if name in columns), None)

    title_at = column("tareas", "assignments", "nombre", "name")
    due_at = column("fecha de entrega", "due date")
    status_at = column("entrega", "submission", "submissions")
    grade_at = column("calificación", "grade")
    total = submitted = graded = 0
    pending = []
    for row in rows:
        cells = row.get("cells") or []
        identifier = assignment_view_id(row.get("url") or "", base_url)
        if identifier is None:
            continue
        total += 1
        status = _cell(cells, status_at)
        state = submission_state(status)
        is_graded = _grade(_cell(cells, grade_at)) is not None
        submitted += state is True
        graded += is_graded
        if state is False and not is_graded:
            pending.append({"assignment_id": identifier, "title": _cell(cells, title_at), "due": _cell(cells, due_at),
                            "status": status})
    return {"total": total, "submitted": submitted, "graded": graded, "pending": pending}


def grades_overview(page: Page, config: Config) -> list[dict]:
    open_authenticated_page(page, f"{config.base_url}/grade/report/overview/index.php", config)
    rows = page.locator("#region-main table").first.locator("tbody tr").evaluate_all(TABLE_ROWS)
    return overview_from_rows(rows if isinstance(rows, list) else [], config.base_url)


def course_grade_items(page: Page, config: Config, course_id: str) -> list[dict]:
    open_authenticated_page(page, f"{config.base_url}/grade/report/user/index.php?id={course_id}", config)
    rows = page.locator("#region-main table").first.locator("tbody tr").evaluate_all(REPORT_ROWS)
    return grade_items_from_rows(rows if isinstance(rows, list) else [])


def course_assignment_progress(page: Page, config: Config, course_id: str) -> dict:
    open_authenticated_page(page, f"{config.base_url}/mod/assign/index.php?id={course_id}", config)
    table = page.locator("#region-main table").first
    if not table.count():
        return {"total": 0, "submitted": 0, "graded": 0, "pending": []}
    headers = table.locator("thead th").all_inner_texts()
    rows = table.locator("tbody tr").evaluate_all(
        """rows => rows.map(row => ({
            cells: Array.from(row.querySelectorAll('th, td')).map(cell => (cell.innerText || '').trim()),
            url: (row.querySelector("a[href*='/mod/assign/view.php']") || {}).href || null,
        }))""")
    return assignment_progress(headers, rows if isinstance(rows, list) else [], config.base_url)
