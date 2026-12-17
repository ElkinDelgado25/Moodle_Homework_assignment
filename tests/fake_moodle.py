"""Moodle mínimo en 127.0.0.1 para probar el flujo completo sin red externa."""

import html
import json
import secrets
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from helpers import make_pdf  # noqa: F401 - reutiliza el generador de PDF

MONTHS = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
          "octubre", "noviembre", "diciembre")


def moodle_date(moment: datetime) -> str:
    return f"{moment.day} de {MONTHS[moment.month - 1]} de {moment.year}, {moment:%H:%M}"


class FakeMoodle:
    USERNAME = "estudiante"
    PASSWORD = "clave-secreta-123"
    ASSIGNMENT_ID = 11
    NOTES = "Unidad 1: una lista enlazada guarda nodos con un valor y una referencia al siguiente nodo."
    OLD_NOTES = "Introducción: un arreglo guarda elementos contiguos en memoria."
    SESSKEY = "abc123XYZ"

    def __init__(self, pdf_bytes: bytes):
        self.pdf_bytes = pdf_bytes
        self.tokens: set[str] = set()
        self.logins = 0
        self.saved_files: list[str] = []
        self.requests: list[tuple[str, str]] = []
        self.forum_replies: list[dict] = []
        self.due = datetime.now().replace(second=0, microsecond=0) + timedelta(days=3)
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send_html(self, body: str, status: int = 200, headers: dict | None = None):
                data = body.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)

            def send_json(self, payload):
                data = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def redirect(self, location: str, headers: dict | None = None):
                self.send_response(303)
                self.send_header("Location", location)
                self.send_header("Content-Length", "0")
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()

            def authenticated(self) -> bool:
                cookie = self.headers.get("Cookie", "")
                return any(f"MoodleSession={token}" in cookie for token in server.tokens)

            def do_GET(self):
                parts = urlsplit(self.path)
                query = parse_qs(parts.query)
                server.requests.append(("GET", self.path))
                if parts.path == "/login/index.php":
                    return self.send_html(server.login_page())
                if not self.authenticated():
                    return self.redirect("/login/index.php")
                if parts.path == "/my/":
                    return self.send_html(server.dashboard())
                if parts.path == "/mod/assign/view.php":
                    if query.get("action") == ["editsubmission"]:
                        return self.send_html(server.edit_page())
                    return self.send_html(server.view_page())
                if parts.path == "/mod/page/view.php":
                    return self.send_html(server.linked_page())
                if parts.path == "/user/preferences.php":
                    return self.send_html(server.shell("<main id=\"region-main\"><h1>Preferencias</h1></main>"))
                page = server.course_life_page(parts.path, query)
                if page is not None:
                    return self.send_html(page)
                if parts.path == "/my/courses.php":
                    return self.send_html(server.courses_page())
                if parts.path == "/course/resources.php" and query.get("id") == ["7"]:
                    return self.send_html(server.resources_page())
                if parts.path == "/mod/resource/view.php" and query.get("id") == ["21"]:
                    return self.redirect("/pluginfile.php/9/mod_resource/content/1/apuntes.txt")
                if parts.path == "/mod/resource/view.php" and query.get("id") == ["24"]:
                    return self.redirect("/pluginfile.php/9/mod_resource/content/1/arreglos.txt")
                if parts.path == "/mod/folder/view.php" and query.get("id") == ["22"]:
                    return self.send_html(server.folder_page())
                if parts.path == "/mod/url/view.php" and query.get("id") == ["23"]:
                    return self.redirect("/mod/page/view.php?id=5")
                for name, text, modified in (("apuntes.txt", server.NOTES, "Wed, 09 Dec 2026 21:56:03 GMT"),
                                             ("arreglos.txt", server.OLD_NOTES, "Mon, 13 Apr 2026 22:41:19 GMT")):
                    if parts.path.startswith("/pluginfile.php/") and parts.path.endswith(name):
                        data = text.encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "text/plain; charset=utf-8")
                        self.send_header("Content-Length", str(len(data)))
                        self.send_header("Last-Modified", modified)
                        self.end_headers()
                        if self.command != "HEAD":
                            self.wfile.write(data)
                        return
                if parts.path.startswith("/pluginfile.php/") and parts.path.endswith("guia.pdf"):
                    self.send_response(200)
                    self.send_header("Content-Type", "application/pdf")
                    self.send_header("Content-Length", str(len(server.pdf_bytes)))
                    self.end_headers()
                    self.wfile.write(server.pdf_bytes)
                    return
                self.send_html("<h1>No encontrado</h1>", status=404)

            def do_HEAD(self):
                server.requests.append(("HEAD", self.path))
                self.do_GET()

            def do_POST(self):
                parts = urlsplit(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length).decode("utf-8")
                values = json.loads(body) if parts.path == "/lib/ajax/service.php" else parse_qs(body)
                server.requests.append(("POST", self.path))
                if parts.path == "/login/index.php":
                    if values.get("username") == [server.USERNAME] and values.get("password") == [server.PASSWORD]:
                        token = secrets.token_hex(8)
                        server.tokens.add(token)
                        server.logins += 1
                        return self.redirect("/my/", {"Set-Cookie": f"MoodleSession={token}; Path=/; HttpOnly"})
                    return self.send_html(server.login_page(error=True))
                if not self.authenticated():
                    return self.redirect("/login/index.php")
                if parts.path == "/lib/ajax/service.php":
                    return self.send_json(server.service(parse_qs(parts.query), values))
                if parts.path == "/mod/assign/view.php":
                    server.saved_files = values.get("filename", [])
                    return self.redirect(f"/mod/assign/view.php?id={server.ASSIGNMENT_ID}")
                if parts.path.endswith("/grade"):
                    raise AssertionError("La herramienta nunca debe enviar para calificar.")
                self.send_html("<h1>No encontrado</h1>", status=404)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()

    # ---------------------------------------------------------------- páginas

    def shell(self, body: str) -> str:
        # Como el Moodle real, cada página con sesión trae M.cfg con la clave de sesión y el usuario.
        return (f'<!doctype html><html><head><title>Moodle</title>'
                f'<script>window.M = {{cfg: {{sesskey: "{self.SESSKEY}", userId: 5}}}};</script></head><body>'
                f'<nav class="usermenu"><span class="usertext">Carlos Mendoza</span>'
                f'<a href="/login/logout.php">Salir</a></nav>{body}</body></html>')

    def login_page(self, error: bool = False) -> str:
        message = '<div class="alert alert-danger">Datos erróneos</div>' if error else ""
        return (f'<!doctype html><html><body>{message}<form id="login" action="/login/index.php" method="post">'
                '<input name="username"><input name="password" type="password">'
                '<button type="submit">Acceder</button></form></body></html>')

    def dashboard(self) -> str:
        identifier = self.ASSIGNMENT_ID
        action = "" if self.saved_files else f'<a href="/mod/assign/view.php?id={identifier}&action=editsubmission">Agregar entrega</a>'
        return self.shell(
            '<section class="block_timeline"><button>Próximos 30 días</button>'
            f'<div data-region="event-list-item"><div class="event-name-container">'
            f'<a aria-label="Pendiente para {moodle_date(self.due)}" href="/mod/assign/view.php?id={identifier}">Práctica 3: App con Compose</a>'
            f'<small>Vencimiento de Tarea · Desarrollo Móvil</small></div>{action}</div></section>')

    def view_page(self) -> str:
        opened = self.due - timedelta(days=7)
        links = "".join(f'<a href="/pluginfile.php/1/assignsubmission_file/submission_files/9/{html.escape(name)}">{html.escape(name)}</a>'
                        for name in self.saved_files)
        status = "Borrador (no enviado)" if self.saved_files else "No se ha enviado nada en esta tarea"
        grade = '<button type="button">Enviar tarea</button>' if self.saved_files else ""
        return self.shell(
            '<div class="breadcrumb"><a href="/course/view.php?id=7">Desarrollo Móvil</a></div>'
            '<main id="region-main"><h1>Práctica 3: App con Compose</h1>'
            f'<div class="activity-dates"><div>Apertura: {moodle_date(opened)}</div><div>Cierre: {moodle_date(self.due)}</div></div>'
            '<div id="intro"><p>Desarrolle la aplicación siguiendo la guía y entregue un informe en PDF y DOCX.</p>'
            '<p>Requisitos en <a href="/mod/page/view.php?id=5">la página de la práctica</a>.</p>'
            '<p><a href="/pluginfile.php/1/mod_assign/introattachment/0/guia.pdf">guia.pdf</a></p></div>'
            f'<table class="submissionstatustable"><tr><th>Estado de la entrega</th><td>{status}</td></tr>'
            f'<tr><th>Archivos enviados</th><td>{links}</td></tr></table>{grade}</main>')

    def linked_page(self) -> str:
        return self.shell('<main id="region-main"><h1>Requisitos</h1><p>Requisitos: pantalla principal con Compose, '
                          'lista de elementos y repositorio público en GitHub.</p></main>')

    # ------------------------------------------------------- vida del curso

    def service(self, query: dict, calls: list) -> list:
        """Servicios AJAX: los que el Moodle real permite a un estudiante; el resto, deshabilitados."""
        if query.get("sesskey") != [self.SESSKEY]:
            return [{"error": True, "exception": {"errorcode": "invalidsesskey"}}]
        call = calls[0]
        method, args = call["methodname"], call["args"]
        due = int(self.due.timestamp())
        if method == "core_course_get_enrolled_courses_by_timeline_classification":
            data = {"courses": [{"id": 7, "fullname": "A -- DESARROLLO MÓVIL / SOFTWARE 2024"},
                                {"id": 8, "fullname": "B -- ESTRUCTURA DE DATOS / SOFTWARE 2024"}]}
        elif method == "core_courseformat_get_state" and args.get("courseid") == 7:
            data = json.dumps({"course": {"id": 7}, "section": [{"id": "1", "title": "General"},
                                                                  {"id": "2", "title": "Unidad 1"}],
                               "cm": [{"id": "31", "name": "Avisos", "module": "forum", "sectionid": "1",
                                       "uservisible": True, "url": "/mod/forum/view.php?id=31"},
                                      {"id": "41", "name": "Evaluación de la Unidad 1", "module": "quiz", "sectionid": "2",
                                       "uservisible": True, "url": "/mod/quiz/view.php?id=41"}]})
        elif method == "core_calendar_get_calendar_upcoming_view":
            data = {"events": [{"name": "Práctica 3: App con Compose vence", "modulename": "assign", "timestart": due,
                                "timeduration": 0, "url": "/mod/assign/view.php?id=11",
                                "course": {"fullname": "A -- DESARROLLO MÓVIL / SOFTWARE 2024"}}]}
        elif method == "mod_forum_add_discussion_post":
            self.forum_replies.append(args)
            data = {"postid": 502, "warnings": []}
        elif method == "message_popup_get_popup_notifications":
            data = {"notifications": [{"subject": "Tu tarea fue calificada", "text": "<p>Nota: <b>9</b></p>",
                                       "timecreated": due, "read": False, "contexturl": "/mod/assign/view.php?id=11"}],
                    "unreadcount": 1}
        elif method == "core_message_get_conversations":
            data = {"conversations": [{"name": "", "unreadcount": 1,
                                       "members": [{"id": 5, "fullname": "Carlos Mendoza"}, {"id": 9, "fullname": "Ana Pérez"}],
                                       "messages": [{"text": "<p>Revisen el foro</p>", "timecreated": due}]}]}
        else:
            return [{"error": True, "exception": {"errorcode": "servicenotavailable"}}]
        return [{"error": False, "data": data}]

    def course_life_page(self, path: str, query: dict) -> str | None:
        if path == "/grade/report/overview/index.php":
            return self.shell('<main id="region-main"><table><thead><tr><th>Nombre del curso</th><th>Calificación</th></tr></thead><tbody>'
                              '<tr><td><a href="/course/user.php?mode=grade&id=7&user=5">A -- DESARROLLO MÓVIL / SOFTWARE 2024</a></td><td>8,50</td></tr>'
                              '<tr><td><a href="/course/user.php?mode=grade&id=8&user=5">B -- ESTRUCTURA DE DATOS / SOFTWARE 2024</a></td><td>-</td></tr>'
                              '</tbody></table></main>')
        if path == "/grade/report/user/index.php" and query.get("id") == ["7"]:
            return self.shell('<main id="region-main"><table><tbody>'
                              '<tr><th class="level1 category column-itemname">A -- DESARROLLO MÓVIL</th></tr>'
                              '<tr><th class="level2 category column-itemname">P1</th></tr>'
                              '<tr><th class="level3 item column-itemname"><span>TAREA</span><br><a href="/mod/assign/view.php?id=11">Práctica 3: App con Compose</a></th>'
                              '<td class="level3 column-weight">50,00 %</td><td class="level3 gradepass column-grade">8,50</td>'
                              '<td class="level3 column-range">0–10</td></tr></tbody></table></main>')
        if path == "/mod/assign/index.php" and query.get("id") == ["7"]:
            return self.shell('<main id="region-main"><table><thead><tr><th>Sección</th><th>Tareas</th><th>Fecha de entrega</th>'
                              '<th>Entrega</th><th>Calificación</th></tr></thead><tbody>'
                              f'<tr><td>Unidad 1</td><td><a href="/mod/assign/view.php?id=11">Práctica 3: App con Compose</a></td>'
                              f'<td>{moodle_date(self.due)}</td><td>No entregado</td><td>-</td></tr></tbody></table></main>')
        if path == "/mod/forum/view.php" and query.get("id") == ["31"]:
            return self.shell('<main id="region-main"><h2>Avisos</h2><table><tbody>'
                              '<tr data-region="discussion-list-item"><td><a href="/mod/forum/discuss.php?d=900">Cambio de horario</a></td>'
                              '<td>Ana Pérez</td><td>14 dic 2026</td></tr></tbody></table></main>')
        if path == "/mod/forum/discuss.php" and query.get("d") == ["900"]:
            # Como en Moodle 4, el autor de cada mensaje enlaza a su perfil. Luisa (id 6) es una compañera; Carlos
            # (id 5) es el estudiante con sesión.
            replies = "".join(f'<article data-content="forum-post" data-post-id="{502 + index}"><header>Re: Cambio de horario de '
                              f'<a href="/user/view.php?id=5&course=7">Carlos Mendoza</a></header>'
                              f'<div class="post-content-container">{reply["message"]}</div></article>'
                              for index, reply in enumerate(self.forum_replies))
            return self.shell('<main id="region-main"><h3>Cambio de horario</h3>'
                              '<article data-content="forum-post" data-post-id="501"><header>Cambio de horario de '
                              '<a href="/user/view.php?id=9&course=7">Ana Pérez</a></header>'
                              '<div class="post-content-container"><p>La clase del miércoles pasa a las 10:00.</p></div></article>'
                              '<article data-content="forum-post" data-post-id="490"><header>Re: Cambio de horario de '
                              '<a href="/user/view.php?id=6&course=7">Luisa Vera</a></header>'
                              '<div class="post-content-container"><p>Gracias, profe &lt;3</p></div></article>'
                              '<article data-content="forum-post" data-post-id="491"><header>Re: Cambio de horario de '
                              '<a href="/user/view.php?id=6&course=7">Luisa Vera</a></header>'
                              '<div class="post-content-container"><p>¿Alguien sabe por qué en el foro de la unidad 1 '
                              'ya no puede responder nadie?</p></div></article>'
                              f'{replies}</main>')
        if path == "/mod/quiz/view.php" and query.get("id") == ["41"]:
            return self.shell('<main id="region-main"><h2>Evaluación de la Unidad 1</h2><p>Intentos permitidos: 1</p>'
                              '<p>Límite de tiempo: 15 minutos</p><table class="quizattemptsummary"><thead><tr><th>Intento</th>'
                              '<th>Estado</th><th>Calificación / 10,00</th></tr></thead><tbody><tr><td>1</td><td>Finalizado</td>'
                              '<td>8,00</td></tr></tbody></table></main>')
        if path == "/user/index.php" and query.get("id") == ["7"]:
            def row(user_id: int, name: str, role: str, groups: str) -> str:
                return (f'<tr><td class="cell c0"></td><th class="cell c1"><a href="/user/view.php?id={user_id}&course=7">'
                        f'<span class="userinitials">XX</span>{name}</a></th><td class="cell c2">{role}</td>'
                        f'<td class="cell c3">{groups}</td><td class="cell c4">1 hora</td></tr>')
            return self.shell('<main id="region-main"><table><tbody>' + row(5, "Carlos Mendoza", "Estudiante", "Grupo 8")
                              + row(6, "Luisa Vera", "Estudiante", "Grupo 8") + row(7, "Pedro Mora", "Estudiante", "Grupo 2")
                              + row(9, "Ana Pérez", "Profesor", "No hay grupos") + '</tbody></table></main>')
        return None

    def courses_page(self) -> str:
        return self.shell('<main id="region-main"><a href="/course/view.php?id=7">A -- DESARROLLO MÓVIL / SOFTWARE 2024</a>'
                          '<a href="/course/view.php?id=8">B -- ESTRUCTURA DE DATOS / SOFTWARE 2024</a></main>')

    def resources_page(self) -> str:
        icon = '<img class="activityicon" alt="Archivo" src="/theme/image.php/boost/core/1/f/text">'
        return self.shell(
            '<main id="region-main"><table class="generaltable"><thead><tr><th>Sección</th><th>Nombre</th>'
            '<th>Descripción</th></tr></thead><tbody>'
            '<tr><td>Unidad 1</td><td><a href="/mod/resource/view.php?id=24">Arreglos</a></td><td></td></tr>'
            f'<tr><td></td><td><a href="/mod/resource/view.php?id=21">{icon} Apuntes de listas</a></td>'
            '<td><p>Material de la unidad 1</p></td></tr>'
            '<tr><td>Unidad 2</td><td><a href="/mod/folder/view.php?id=22">Lecturas</a></td><td></td></tr>'
            '<tr><td></td><td><a href="/mod/url/view.php?id=23">Requisitos</a></td>'
            '<td><a href="/mod/assign/view.php?id=11">Ver la práctica</a></td></tr>'
            '</tbody></table></main>')

    def folder_page(self) -> str:
        return self.shell('<main id="region-main"><h1>Lecturas</h1>'
                          '<a href="/pluginfile.php/9/mod_folder/content/0/apuntes.txt?forcedownload=1">apuntes.txt</a>'
                          '<a href="/pluginfile.php/9/mod_folder/content/0/guia.pdf?forcedownload=1">guia.pdf</a></main>')

    def edit_page(self) -> str:
        current = "".join(f'<div class="fp-file"><div class="fp-filename">{html.escape(name)}</div></div>' for name in self.saved_files)
        return self.shell(f'''<main id="region-main"><h1>Práctica 3: App con Compose</h1>
          <form id="editform" method="post" action="/mod/assign/view.php">
            <div class="filemanager fm-loading" data-maxfiles="5" data-maxbytes="10485760">
              <button type="button" class="fp-btn-add">Agregar</button><div class="fp-content">{current}</div></div>
            <input type="submit" id="id_submitbutton" name="submitbutton" value="Guardar cambios">
            <input type="submit" name="cancel" value="Cancelar">
          </form>
          <script>
          const form = document.querySelector('#editform');
          form.addEventListener('submit', (event) => {{
            if (event.submitter && event.submitter.name === 'cancel') return;
            document.querySelectorAll('.fp-filename').forEach((el) => {{
              const input = document.createElement('input'); input.type = 'hidden'; input.name = 'filename'; input.value = el.textContent;
              form.appendChild(input);
            }});
          }});
          const fm = document.querySelector('.filemanager');
          setTimeout(() => {{
            fm.classList.remove('fm-loading'); fm.classList.add('fm-loaded');
            if (!fm.querySelector('.fp-file')) fm.classList.add('fm-nofiles');
          }}, 150);
          fm.querySelector('.fp-btn-add').onclick = () => {{
            const dialog = document.createElement('div'); dialog.className = 'moodle-dialogue'; dialog.setAttribute('role', 'dialog');
            dialog.innerHTML = '<button type="button" id="repo">Subir un archivo</button>'; document.body.appendChild(dialog);
            dialog.querySelector('#repo').onclick = () => {{
              dialog.innerHTML = '<div class="fp-file"><input type="file" id="up"></div><button type="button" class="fp-upload-btn">Subir este archivo</button>';
              dialog.querySelector('.fp-upload-btn').onclick = () => {{
                const file = dialog.querySelector('#up').files[0];
                const item = document.createElement('div'); item.className = 'fp-file';
                const name = document.createElement('div'); name.className = 'fp-filename';
                name.textContent = file.name.replace(/[&<>"`|':\\\\/]/g, '').replace(/\\s+/g, ' ').trim();
                item.appendChild(name); fm.querySelector('.fp-content').appendChild(item);
                fm.classList.remove('fm-nofiles'); dialog.remove();
              }};
            }};
          }};
          </script></main>''')
