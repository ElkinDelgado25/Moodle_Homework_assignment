"""Foros de una materia: avisos del docente, discusiones con sus mensajes y respuestas del estudiante.

Leer usa las páginas del foro (los servicios de lectura suelen estar deshabilitados). Responder usa
mod_forum_add_discussion_post, el mismo servicio del botón «Responder» de Moodle, y solo después de
que el estudiante apruebe el texto: la vista previa firma ese texto y publicar exige la firma.
"""

import hashlib
import hmac
import html
import re
import secrets
import unicodedata
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Page

from .auth import open_authenticated_page
from .config import Config
from .linked_content import clean_block_text
from .moodle_api import MoodleServiceError, current_user_id, service_data
from .urls import moodle_path, parse_id

ANNOUNCEMENTS = re.compile(r"\b(?:avisos?|anuncios?|novedades|news|announcements?)\b", re.I)
MAX_DISCUSSIONS = 20
MAX_POST_CHARS = 4_000
CLOSED = re.compile(r"ya no puede publicar|no puede responder|can no longer post|cannot reply", re.I)
# Clave de este proceso para firmar las vistas previas: un token solo sale de reply_to_discussion sin confirmar,
# así que publicar exige haber mostrado antes ese mismo texto. Al reiniciar el servidor hay que pedir otra vista previa.
TOKEN_KEY = secrets.token_bytes(32)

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
    author: ((node.querySelector("header a[href*='/user/view.php'], header a[href*='/user/profile.php']") || {})
             .href || ''),
    content: ((node.querySelector('.post-content-container') || node).innerText || '').trim(),
}))"""
# Avisos de Moodle sobre la discusión («ya no puede publicar»), sin el texto de los mensajes: una frase escrita
# por un compañero no debe cerrar el foro.
NOTICES = """main => {
    const copy = main.cloneNode(true);
    copy.querySelectorAll("[data-content='forum-post'], [data-region='post'], article, script, style")
        .forEach(node => node.remove());
    return copy.textContent || '';
}"""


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


def author_id(url: str | None) -> int | None:
    """Id del autor a partir del enlace a su perfil (/user/view.php?id=...)."""
    try:
        values = parse_qs(urlsplit(url or "").query).get("id", [])
    except ValueError:
        return None
    return parse_id(values[0]) if len(values) == 1 else None


def posts_from_nodes(nodes: list[dict], user_id: int | None = None) -> list[dict]:
    """Mensajes de la discusión. Con el usuario de la sesión, mine indica cuáles escribió el estudiante; falta si
    Moodle no muestra el autor."""
    posts = []
    for node in nodes:
        identifier = parse_id(str(node.get("id") or ""))
        if identifier is None:
            continue
        content = clean_block_text(node.get("content"))
        post = {"post_id": identifier, "header": clean_block_text(node.get("header")),
                "content": content[:MAX_POST_CHARS]}
        if len(content) > MAX_POST_CHARS:
            post["truncated"] = True
        author = author_id(node.get("author"))
        if user_id is not None and author is not None:
            post["mine"] = author == user_id
        posts.append(post)
    return posts


def reply_html(message: str) -> str:
    """El texto del estudiante como HTML seguro: cada párrafo escapado en su <p>."""
    paragraphs = [" ".join(part.split()) for part in re.split(r"\n\s*\n", message.strip())]
    return "".join(f"<p>{html.escape(part, quote=False)}</p>" for part in paragraphs if part)


def _comparable(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split()).casefold()


def already_posted(posts: list[dict], message: str) -> bool:
    """El estudiante ya publicó este mismo texto en la discusión: repetir la llamada no publica dos veces.

    Se compara el mensaje completo y solo con los mensajes propios: si un compañero ya escribió «Gracias», el
    «Gracias» del estudiante se publica igual. Un mensaje sin autor conocido cuenta como propio (es preferible no
    publicar a publicar dos veces), y uno recortado se compara por su comienzo.
    """
    wanted = _comparable(message)
    if not wanted:
        return False
    for post in posts:
        if post.get("mine") is False:
            continue
        content = _comparable(post["content"])
        if content == wanted or (post.get("truncated") and content and wanted.startswith(content)):
            return True
    return False


def confirmation_token(discussion: int, parent: int, body: str) -> str:
    """Firma de una vista previa: la discusión, el mensaje al que responde y el HTML exacto que se publicaría."""
    return hmac.new(TOKEN_KEY, f"{discussion}\n{parent}\n{body}".encode(), hashlib.sha256).hexdigest()[:32]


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
    try:
        user_id = current_user_id(page)
    except MoodleServiceError:
        user_id = None
    nodes = page.locator("[data-content='forum-post'][data-post-id]").evaluate_all(POST_NODES)
    posts = posts_from_nodes(nodes if isinstance(nodes, list) else [], user_id)
    main = page.locator("#region-main").first
    notice = main.evaluate(NOTICES) if main.count() else ""
    title = page.locator("#region-main h3, #region-main h2").first
    return {"url": target, "title": title.inner_text().strip() if title.count() else "", "posts": posts,
            "can_reply": bool(posts) and not CLOSED.search(notice if isinstance(notice, str) else "")}


def reply_to_discussion(page: Page, config: Config, url: str, message: str, confirmed: bool,
                        post_id: int | None = None, token: str | None = None) -> dict:
    """Vista previa de la respuesta (con su confirmation_token) o, con confirmed=True y ese token, su publicación
    como respuesta a post_id (por defecto, el mensaje que abrió la discusión)."""
    if not message.strip():
        raise ValueError("El mensaje está vacío.")
    identifier = discussion_id(url, config.base_url)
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
    body = reply_html(message)
    expected = confirmation_token(identifier, parent["post_id"], body)
    if not confirmed:
        return {**base, "status": "preview", "confirmation_token": expected,
                "note": ("No se publicó nada. Muestra el mensaje al estudiante y, solo si aprueba publicarlo tal cual, "
                         "llama de nuevo con el mismo url, message y post_id, confirmed=true y este "
                         "confirmation_token; Moodle lo mostrará a la clase con su nombre.")}
    if not token:
        raise ValueError("confirmed=true exige el confirmation_token de la vista previa: llama primero sin confirmed "
                         "y muestra el texto al estudiante.")
    if not hmac.compare_digest(token.encode(), expected.encode()):
        raise ValueError("confirmation_token no corresponde a este texto, a esta discusión o a este post_id (o el "
                         "servidor se reinició): pide una vista previa nueva y muéstrala al estudiante.")
    subject = f"Re: {discussion['title']}"[:255] if discussion["title"] else "Re:"
    data = service_data(page, config, "mod_forum_add_discussion_post",
                        {"postid": parent["post_id"], "subject": subject, "message": body, "messageformat": 1})
    new_id = parse_id(str((data or {}).get("postid") or "")) if isinstance(data, dict) else None
    if new_id is None:
        raise RuntimeError("Moodle no confirmó la respuesta; revisa la discusión antes de reintentar.")
    return {**base, "status": "posted", "post_id": new_id, "post_url": f"{discussion['url']}#p{new_id}",
            "note": "Publicado. Moodle permite editarlo durante unos minutos desde la discusión."}
