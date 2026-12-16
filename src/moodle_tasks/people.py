"""Tu grupo en una materia: compañeros y docentes según la página de participantes.

Solo nombres, roles y grupos: los correos y el último acceso de otras personas no salen de Moodle.
"""

import re

from playwright.sync_api import Page

from .auth import open_authenticated_page
from .config import Config
from .urls import parse_id

NO_GROUP = re.compile(r"^(?:no hay grupos|ninguno|no groups|none|-)$", re.I)
TEACHER = re.compile(r"profesor|docente|teacher|tutor", re.I)
PARTICIPANT_ROWS = """rows => rows.map(row => {
    const link = row.querySelector("a[href*='/user/view.php']");
    if (!link) return null;
    const copy = link.cloneNode(true);
    copy.querySelectorAll('.userinitials, img, .sr-only, .visually-hidden').forEach(node => node.remove());
    const cells = Array.from(row.querySelectorAll('th, td'));
    const column = name => cells.find(cell => (cell.className || '').includes(name));
    return {
        user_id: new URL(link.href).searchParams.get('id'),
        name: (copy.innerText || copy.textContent || '').trim(),
        roles: ((column('c2') || {}).innerText || '').trim(),
        groups: ((column('c3') || {}).innerText || '').trim(),
    };
}).filter(Boolean)"""


def _groups(value: str) -> list[str]:
    parts = [" ".join(part.split()) for part in re.split(r",|\n", value or "")]
    return [part for part in parts if part and not NO_GROUP.match(part)]


def group_from_rows(rows: list[dict], user_id: int) -> dict:
    """Mis grupos, sus integrantes (yo incluido) y los docentes de la materia."""
    mine = next((row for row in rows if parse_id(str(row.get("user_id") or "")) == user_id), None)
    groups = _groups(mine["groups"]) if mine else []
    members = [row["name"] for row in rows
               if groups and set(_groups(row.get("groups", ""))) & set(groups) and not TEACHER.search(row.get("roles", ""))]
    teachers = [row["name"] for row in rows if TEACHER.search(row.get("roles", ""))]
    return {"groups": groups, "members": members, "teachers": teachers}


def my_group(page: Page, config: Config, course_id: str, user_id: int) -> dict:
    open_authenticated_page(page, f"{config.base_url}/user/index.php?id={course_id}&perpage=5000", config)
    rows = page.locator("#region-main table tbody tr").evaluate_all(PARTICIPANT_ROWS)
    return group_from_rows(rows if isinstance(rows, list) else [], user_id)
