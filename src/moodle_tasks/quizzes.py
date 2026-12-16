"""Cuestionarios de una materia: fechas, intentos, límite de tiempo y notas, leídos de su página.

Solo lectura: nunca se abre ni se responde un intento (Moodle registra cada uno).
"""

from playwright.sync_api import Page

from .auth import open_authenticated_page
from .config import Config
from .linked_content import clean_block_text
from .moodle_api import course_activities

MAX_INFO = 1_500
ATTEMPT_ROWS = """rows => rows.map(row => Array.from(row.querySelectorAll('th, td'))
    .map(cell => (cell.innerText || '').trim()))"""


def quiz_details(page: Page, config: Config, quiz: dict) -> dict:
    open_authenticated_page(page, quiz["url"], config)
    main = page.locator("#region-main").first
    info = clean_block_text(main.inner_text()) if main.count() else ""
    table = page.locator("#region-main table.quizattemptsummary, #region-main table.generaltable").first
    attempts = []
    if table.count():
        headers = [" ".join(text.split()) for text in table.locator("thead th").all_inner_texts()]
        for cells in table.locator("tbody tr").evaluate_all(ATTEMPT_ROWS):
            if any(cells):
                attempts.append({header or f"columna {index + 1}": " ".join(value.split())
                                 for index, (header, value) in enumerate(zip(headers, cells, strict=False))})
    return {**quiz, "info": info[:MAX_INFO], "attempts": attempts}


def course_quizzes(page: Page, config: Config, course_id: str) -> list[dict]:
    quizzes = course_activities(page, config, course_id, "quiz")
    return [quiz_details(page, config, quiz) for quiz in quizzes]
