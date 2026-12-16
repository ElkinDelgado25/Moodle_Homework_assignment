"""Foros de una materia: avisos del docente, discusiones con sus mensajes y respuestas del estudiante.

Leer usa las páginas del foro (los servicios de lectura suelen estar deshabilitados). Responder usa
mod_forum_add_discussion_post, el mismo servicio del botón «Responder» de Moodle, y solo después de
que el estudiante apruebe el texto.
"""

import html
import re
import unicodedata
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Page

from .auth import open_authenticated_page
from .config import Config
from .linked_content import clean_block_text
from .moodle_api import service_data
from .urls import moodle_path, parse_id

ANNOUNCEMENTS = re.compile(r"\b(?:avisos?|anuncios?|novedades|news|announcements?)\b", re.I)
MAX_DISCUSSIONS = 20
MAX_POST_CHARS = 4_000
CLOSED = re.compile(r"ya no puede publicar|no puede responder|can no longer post|cannot reply", re.I)

DISCUSSION_ROWS = """rows => rows.map(row => {
    const link = Array.from(row.querySelectorAll("a[href*='discuss.php?d=']"))
        .find(a => !a.href.includes('parent='));
    return {title: link ? (link.innerText || '').trim() : '', url: link ? link.href : '',
            cells: Array.from(row.querySelectorAll('th, td')).map(cell => (cell.innerText || '').trim())
                .filter(text => text)};
})"""
POST_NODES = """nodes => nodes.map(node => ({
    id: node.getAttribute('data-post-id') || '',
    header: ((node.querySelector('header') || {}).innerText || '').trim(),
    content: ((node.querySelector('.post-content-container') || node).innerText || '').trim(),
}))"""


def is_announcements(name: str) -> bool:
    return bool(ANNOUNCEMENTS.search(name))


def discussion_id(url: str, base_url: str) -> int:
    """Id de una discusión (/mod/forum/discuss.php?d=...) del Moodle configurado."""
    try:
        path = moodle_path(url, base_url)
        values = parse_qs(urlsplit(url).query).get("d", [])
    except ValueError:
        path, values = None, []
    identifier = parse_id(values[0]) if path == "/mod/forum/discuss.php" and len(values) == 1 else None
    if identifier is None:
        raise ValueError("La URL debe ser una discusión de un foro del Moodle configurado (/mod/forum/discuss.php?d=...).")
    return identifier


def posts_from_nodes(nodes: list[dict]) -> list[dict]:
    posts = []
    for node in nodes:
        identifier = parse_id(str(node.get("id") or ""))
        if identifier is None:
            continue
        posts.append({"post_id": identifier, "header": clean_block_text(node.get("header")),
                      "content": clean_block_text(node.get("content"))[:MAX_POST_CHARS]})
    return posts


def reply_html(message: str) -> str:
    """El texto del estudiante como HTML seguro: cada párrafo escapado en su <p>."""
    paragraphs = [" ".join(part.split()) for part in re.split(r"\n\s*\n", message.strip())]
    return "".join(f"<p>{html.escape(part, quote=False)}</p>" for part in paragraphs if part)


def _comparable(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split()).casefold()


def already_posted(posts: list[dict], message: str) -> bool:
    """Un mensaje idéntico ya está en la discusión: repetir la llamada no publica dos veces."""
    wanted = _comparable(message)
    return any(_comparable(post["content"]).endswith(wanted) for post in posts if wanted)


def forum_discussions(page: Page, config: Config, url: str) -> dict:
    open_authenticated_page(page, url, config)
    rows = page.locator("[data-region='discussion-list-item'], tr.discussion").evaluate_all(DISCUSSION_ROWS)
    discussions = []
    for row in rows if isinstance(rows, list) else []:
        if row.get("url") and row.get("title"):
            details = [cell for cell in row.get("cells", []) if cell != row["title"]]
            discussions.append({"title": row["title"], "url": row["url"].split("#", 1)[0],
                                "details": " · ".join(" ".join(cell.split()) for cell in details)})
    intro = page.locator("#intro, .activity-description").first
    result = {"url": url, "title": page.locator("#region-main h2, #region-main h1").first.inner_text().strip()
              if page.locator("#region-main h2, #region-main h1").count() else "",
              "discussions": discussions[:MAX_DISCUSSIONS], "discussion_count": len(discussions)}
    if intro.count():
        result["description"] = clean_block_text(intro.inner_text())[:MAX_POST_CHARS]
    return result


def read_discussion(page: Page, config: Config, url: str) -> dict:
    identifier = discussion_id(url, config.base_url)
    target = f"{config.base_url}/mod/forum/discuss.php?d={identifier}"
    open_authenticated_page(page, target, config)
    nodes = page.locator("[data-content='forum-post'][data-post-id]").evaluate_all(POST_NODES)
    posts = posts_from_nodes(nodes if isinstance(nodes, list) else [])
    notice = page.locator("#region-main").inner_text() if page.locator("#region-main").count() else ""
    title = page.locator("#region-main h3, #region-main h2").first
    return {"url": target, "title": title.inner_text().strip() if title.count() else "", "posts": posts,
            "can_reply": bool(posts) and not CLOSED.search(notice)}


def reply_to_discussion(page: Page, config: Config, url: str, message: str, confirmed: bool,
                        post_id: int | None = None) -> dict:
    """Vista previa de la respuesta o, con confirmed=True, su publicación como respuesta a post_id
    (por defecto, el mensaje que abrió la discusión)."""
    if not message.strip():
        raise ValueError("El mensaje está vacío.")
    discussion = read_discussion(page, config, url)
    posts = discussion["posts"]
    if not posts:
        raise ValueError("No se encontraron mensajes en esa discusión; ábrela en Moodle.")
    parent = next((post for post in posts if post["post_id"] == post_id), None) if post_id else posts[0]
    if parent is None:
        raise ValueError("post_id no es un mensaje de esa discusión; usa uno de posts[].post_id.")
    base = {"url": discussion["url"], "discussion": discussion["title"], "reply_to": parent["header"],
            "message": message.strip()}
    if already_posted(posts, message):
        return {**base, "status": "already_posted", "note": "Ese texto ya está publicado en la discusión."}
    if not discussion["can_reply"]:
        return {**base, "status": "closed", "note": "Moodle indica que ya no se puede publicar en este foro."}
    if not confirmed:
        return {**base, "status": "preview",
                "note": ("No se publicó nada. Muestra el mensaje al estudiante y llama de nuevo con confirmed=true "
                         "solo si aprueba publicarlo tal cual; Moodle lo mostrará a la clase con su nombre.")}
    subject = f"Re: {discussion['title']}"[:255] if discussion["title"] else "Re:"
    data = service_data(page, config, "mod_forum_add_discussion_post",
                        {"postid": parent["post_id"], "subject": subject, "message": reply_html(message),
                         "messageformat": 1})
    new_id = parse_id(str((data or {}).get("postid") or "")) if isinstance(data, dict) else None
    if new_id is None:
        raise RuntimeError("Moodle no confirmó la respuesta; revisa la discusión antes de reintentar.")
    return {**base, "status": "posted", "post_id": new_id, "post_url": f"{discussion['url']}#p{new_id}",
            "note": "Publicado. Moodle permite editarlo durante unos minutos desde la discusión."}
