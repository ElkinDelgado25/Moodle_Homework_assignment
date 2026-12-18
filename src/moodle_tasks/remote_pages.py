"""Páginas HTML del acceso remoto: autocontenidas (CSS en línea, sin JavaScript ni recursos externos)."""

from html import escape

STYLE = """
:root { color-scheme: light dark; --bg:#f4f6fb; --card:#ffffff; --text:#1b2330; --muted:#5d6878; --line:#d5dbe6;
        --accent:#1f5fbf; --accent-text:#ffffff; --error-bg:#fdecec; --error:#a31d1d; --ok:#17794a; }
@media (prefers-color-scheme: dark) {
  :root { --bg:#10141c; --card:#1a202b; --text:#e8ecf3; --muted:#9aa5b8; --line:#2f3847;
          --accent:#6aa3ff; --accent-text:#0b1220; --error-bg:#3a1b1d; --error:#ff9b9b; --ok:#5fd39b; } }
* { box-sizing: border-box; }
body { margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center; padding:24px;
       background:var(--bg); color:var(--text); font:16px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif; }
main { width:100%; max-width:420px; background:var(--card); border:1px solid var(--line); border-radius:14px;
       padding:32px 28px; box-shadow:0 6px 24px rgba(0,0,0,.08); }
img.logo { display:block; border-radius:11px; margin:0 0 14px; }
h1 { font-size:1.35rem; line-height:1.3; margin:0 0 6px; }
p { margin:0 0 16px; }
.muted { color:var(--muted); font-size:.9rem; }
label { display:block; font-weight:600; margin:16px 0 6px; font-size:.95rem; }
input[type=text], input[type=password] { width:100%; padding:11px 12px; font:inherit; color:var(--text);
       background:transparent; border:1px solid var(--line); border-radius:8px; }
input:focus { outline:2px solid var(--accent); outline-offset:1px; }
button, .button { display:block; width:100%; margin-top:22px; padding:12px; font:inherit; font-weight:600; text-align:center;
       color:var(--accent-text); background:var(--accent); border:0; border-radius:8px; cursor:pointer; text-decoration:none; }
.error { background:var(--error-bg); color:var(--error); border-radius:8px; padding:10px 12px; margin:16px 0 0; font-size:.95rem; }
.ok { color:var(--ok); font-size:1.15rem; font-weight:700; }
.notice { margin-top:20px; padding-top:16px; border-top:1px solid var(--line); }
"""

HEADERS = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; form-action 'self'; "
                               "base-uri 'none'; frame-ancestors 'none'",
}


ICONS = ('<link rel="icon" href="/favicon.svg" type="image/svg+xml"><link rel="icon" href="/icon.png" type="image/png">'
         '<link rel="apple-touch-icon" href="/apple-touch-icon.png">')


def _page(title: str, body: str, head: str = "") -> str:
    return (f'<!doctype html><html lang="es"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<meta name="robots" content="noindex">{ICONS}<title>{escape(title)}</title>{head}'
            f"<style>{STYLE}</style></head><body><main>{body}</main></body></html>")


def login_page(request_id: str, csrf: str, error: str | None = None, username: str = "") -> str:
    message = f'<div class="error" role="alert">{escape(error)}</div>' if error else ""
    body = f"""
<img class="logo" src="/icon.png" width="48" height="48" alt="">
<h1>Conectar Moodle ULEAM con Claude</h1>
<p class="muted">Escribe tu usuario y contraseña de Moodle para que Claude pueda consultar tus tareas.</p>
<form method="post" action="/login" autocomplete="on">
  <input type="hidden" name="request" value="{escape(request_id, quote=True)}">
  <input type="hidden" name="csrf" value="{escape(csrf, quote=True)}">
  <label for="username">Usuario o correo de Moodle</label>
  <input id="username" name="username" type="text" value="{escape(username, quote=True)}" autocomplete="username"
         autocapitalize="none" spellcheck="false" required autofocus>
  <label for="password">Contraseña</label>
  <input id="password" name="password" type="password" autocomplete="current-password" required>
  {message}
  <button type="submit">Conectar</button>
</form>
<p class="muted notice">Tu contraseña se guarda cifrada en este servidor y solo se usa para entrar a Moodle en tu
nombre cuando Claude te lo pide. Tu sesión y tus datos están separados de los de los demás usuarios.</p>"""
    return _page("Conectar Moodle ULEAM con Claude", body)


def success_page(username: str, redirect_url: str, seconds: int = 2) -> str:
    url = escape(redirect_url, quote=True)
    body = f"""
<p class="ok">✅ Conectado como {escape(username)}</p>
<h1>Moodle quedó conectado</h1>
<p class="muted">Volverás a Claude automáticamente en unos segundos.</p>
<a class="button" href="{url}">Volver a Claude</a>"""
    return _page("Moodle conectado", body, head=f'<meta http-equiv="refresh" content="{seconds};url={url}">')


def message_page(title: str, text: str) -> str:
    return _page(title, f"<h1>{escape(title)}</h1><p>{escape(text)}</p>")


def home_page() -> str:
    """Portada pública: identifica el servicio y declara sus íconos (los servicios de favicon leen esta página)."""
    return _page("Moodle MCP", '<img class="logo" src="/icon.png" width="48" height="48" alt="">'
                 "<h1>Moodle MCP</h1><p>Servidor MCP de Moodle ULEAM para Claude. "
                 "Añádelo en claude.ai como conector personalizado con la dirección <code>/mcp</code> de este sitio.</p>")
