"""Flujo completo contra un Moodle local: listar, leer, descargar, generar el entregable y subirlo."""

import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp import Client

from helpers import make_pdf
from fake_moodle import FakeMoodle
from moodle_tasks import session
from moodle_tasks.server import create_server


class EndToEndTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        pdf = make_pdf(self.root / "guia.pdf")
        self.moodle = FakeMoodle(pdf.read_bytes()).__enter__()
        self.env_file = self.root / "credentials.env"
        self.env_file.write_text(f"MOODLE_URL={self.moodle.base_url}\nMOODLE_USERNAME={FakeMoodle.USERNAME}\n"
                                 f"MOODLE_PASSWORD={FakeMoodle.PASSWORD}\n")
        self.config_dir = self.root / "config"
        self.deliveries = self.root / "Entregas"
        self.opened = []
        environment = {key: value for key, value in os.environ.items() if not key.startswith("MOODLE_")}
        environment["MOODLE_SESSION_CACHE"] = "true"
        self.patchers = [
            patch.dict(os.environ, environment, clear=True),
            *(patch(target, return_value=self.config_dir) for target in (
                "moodle_tasks.server_documents.user_config_dir", "moodle_tasks.session.user_config_dir",
                "moodle_tasks.paths.user_config_dir")),
            *(patch(target, return_value=self.root / "cache" / "sessions") for target in (
                "moodle_tasks.session.sessions_dir", "moodle_tasks.paths.sessions_dir")),
            *(patch(target, return_value=self.root / "cache") for target in (
                "moodle_tasks.paths.user_cache_dir", "moodle_tasks.delivery.user_cache_dir")),
            patch("moodle_tasks.paths.default_env_file", return_value=self.env_file),
            patch("moodle_tasks.downloads.documents_directory", return_value=self.root / "Documentos"),
            patch("moodle_tasks.document.find_soffice", return_value=None),
            patch("moodle_tasks.server_documents.open_file", side_effect=lambda path: self.opened.append(path) or True),
        ]
        for patcher in self.patchers:
            patcher.start()

    async def asyncTearDown(self):
        for patcher in reversed(self.patchers):
            patcher.stop()
        self.moodle.__exit__(None, None, None)
        self.temporary.cleanup()

    async def test_full_flow_with_one_login(self):
        async with Client(create_server(self.env_file)) as client:
            listing = await client.call_tool("list_assignments")
            self.assertFalse(listing.is_error, listing)
            data = listing.structured_content
            self.assertEqual(data["returned_count"], 1)
            row = data["assignments"][0]
            self.assertEqual(row["assignment_id"], FakeMoodle.ASSIGNMENT_ID)
            self.assertIn("Práctica 3", data["response_markdown"])

            detail = await client.call_tool("get_assignment", {"assignment_id": row["assignment_id"]})
            self.assertFalse(detail.is_error, detail)
            task = detail.structured_content
            self.assertIn("Desarrolle la aplicación", task["description"])
            self.assertEqual(task["course"], "Desarrollo Móvil")
            pages = [item for item in task["linked_resources"] if item.get("content")]
            self.assertEqual(len(pages), 1, task["linked_resources"])
            self.assertIn("repositorio público en GitHub", pages[0]["content"])

            download = await client.call_tool("download_assignment_attachments", {
                "assignment_id": row["assignment_id"], "destination_directory": str(self.root / "Material")})
            files = download.structured_content["files"]
            self.assertEqual([item["name"] for item in files], ["guia.pdf"])
            self.assertTrue(Path(files[0]["path"]).read_bytes().startswith(b"%PDF-"))

            build = await client.call_tool("build_delivery_document", {
                "document": {"title": "Práctica 3: App con Compose",
                             "blocks": [{"type": "heading", "level": 1, "text": "Desarrollo"},
                                        {"type": "paragraph", "text": "Se implementó la pantalla principal. Repositorio: https://github.com/estudiante/practica-3"}]},
                "cover": {"materia": "Desarrollo Móvil", "nombre_docente": "Ing. Ana Pérez", "estudiantes": ["Carlos Mendoza"],
                          "carrera": "Software", "curso": "Quinto A", "anio": "2026"},
                "destination_directory": str(self.deliveries)})
            self.assertFalse(build.is_error, build)
            built = build.structured_content
            self.assertEqual(built["status"], "ok")
            self.assertIn("https://github.com/estudiante/practica-3", built["hyperlinks"])
            self.assertEqual(self.opened, [Path(built["pdf_path"])])

            upload = await client.call_tool("upload_assignment_files", {
                "assignment_id": row["assignment_id"], "file_paths": [built["docx_path"], built["pdf_path"]]})
            self.assertFalse(upload.is_error, upload)
            result = upload.structured_content
            self.assertEqual(result["status"], "uploaded", result)
            self.assertEqual(sorted(self.moodle.saved_files), ["Práctica 3 App con Compose.docx", "Práctica 3 App con Compose.pdf"])
            self.assertEqual(result["submission"]["state"], "draft")
            self.assertTrue(result["submission"]["requires_submit_for_grading"])

            retry = await client.call_tool("upload_assignment_files", {
                "assignment_id": row["assignment_id"], "file_paths": [built["docx_path"], built["pdf_path"]]})
            self.assertEqual(retry.structured_content["status"], "already_uploaded")

            secret_leak = await client.call_tool("upload_assignment_files", {
                "assignment_id": row["assignment_id"], "file_paths": [str(self.env_file)]})
            self.assertEqual(secret_leak.structured_content["status"], "blocked")

        # Una sola sesión para todo el flujo y ninguna credencial en las respuestas.
        self.assertEqual(self.moodle.logins, 1)
        for result in (listing, detail, download, build, upload, retry, secret_leak):
            self.assertNotIn(FakeMoodle.PASSWORD, json.dumps(result.structured_content, ensure_ascii=False))
        self.assertFalse(any(path.endswith("/grade") for _, path in self.moodle.requests))

    async def test_study_material_is_listed_by_subject_and_read_with_its_text(self):
        async with Client(create_server(self.env_file)) as client:
            courses = await client.call_tool("list_course_materials")
            self.assertFalse(courses.is_error, courses)
            self.assertEqual([item["name"] for item in courses.structured_content["courses"]],
                             ["DESARROLLO MÓVIL", "ESTRUCTURA DE DATOS"])
            self.assertEqual(courses.structured_content["materials"], [])

            listing = await client.call_tool("list_course_materials", {"course": "desarrollo movil"})
            self.assertFalse(listing.is_error, listing)
            data = listing.structured_content
            self.assertEqual((data["course_id"], data["course"]), (7, "DESARROLLO MÓVIL"))
            self.assertEqual([(item["name"], item["kind"], item["section"]) for item in data["materials"]],
                             [("Arreglos", "resource", "Unidad 1"), ("Apuntes de listas", "resource", "Unidad 1"),
                              ("Lecturas", "folder", "Unidad 2"), ("Requisitos", "url", "Unidad 2")])
            _, notes, folder, link = (item["url"] for item in data["materials"])

            # «Resume la última clase de Desarrollo Móvil»: una llamada elige el material más reciente y lo lee.
            latest = await client.call_tool("read_course_material", {"course": "desarrollo movil"})
            self.assertFalse(latest.is_error, latest)
            last = latest.structured_content
            self.assertEqual((last["course"], last["latest_basis"]), ("DESARROLLO MÓVIL", "date"))
            self.assertEqual([item["name"] for item in last["materials"]], ["Apuntes de listas"])
            self.assertEqual(last["materials"][0]["content"], FakeMoodle.NOTES)
            self.assertTrue(last["materials"][0]["uploaded_at"].startswith("2026-12-09"))
            again = await client.call_tool("read_course_material", {"course": "desarrollo movil"})
            self.assertEqual(again.structured_content["materials"][0]["name"], "Apuntes de listas")
            # El índice y las fechas de la materia se reutilizan durante la sesión: Moodle es lento.
            self.assertEqual(sum(path.startswith("/course/resources.php") for _, path in self.moodle.requests), 1)
            self.assertEqual(sum(method == "HEAD" for method, _ in self.moodle.requests), 4)
            both = await client.call_tool("read_course_material", {"course": "desarrollo movil", "url": notes})
            self.assertEqual(both.structured_content["error_code"], "invalid_arguments")

            with patch("moodle_tasks.materials.MAX_MATERIAL_CHARS", 40):
                first = await client.call_tool("read_course_material", {"url": notes})
                self.assertFalse(first.is_error, first)
                part = first.structured_content
                self.assertEqual(part["content"], FakeMoodle.NOTES[:40])
                self.assertEqual((part["truncated"], part["next_offset"]), (True, 40))
                saved = Path(part["files"][0]["path"])
                self.assertEqual(saved.parent.name, "DESARROLLO MÓVIL")
                rest = await client.call_tool("read_course_material", {"url": notes, "offset": part["next_offset"]})
                self.assertEqual(rest.structured_content["content"], FakeMoodle.NOTES[40:80])

            lecturas = await client.call_tool("read_course_material", {"url": folder})
            self.assertFalse(lecturas.is_error, lecturas)
            files = {item["name"]: item for item in lecturas.structured_content["files"]}
            self.assertEqual(sorted(files), ["apuntes.txt", "guia.pdf"])
            self.assertEqual(files["apuntes.txt"]["text"], FakeMoodle.NOTES)
            self.assertIn("text_error", files["guia.pdf"])

            web = await client.call_tool("read_course_material", {"url": link})
            self.assertFalse(web.is_error, web)
            self.assertIn("repositorio público en GitHub", web.structured_content["content"])

            assignment = await client.call_tool("read_course_material", {
                "url": f"{self.moodle.base_url}/mod/assign/view.php?id=11"})
            self.assertEqual(assignment.structured_content["error_code"], "invalid_arguments")

        for result in (courses, listing, first, lecturas, web):
            self.assertNotIn(FakeMoodle.PASSWORD, json.dumps(result.structured_content, ensure_ascii=False))

    async def test_course_life_grades_agenda_forums_quizzes_group_and_messages(self):
        async with Client(create_server(self.env_file)) as client:
            async def call(tool: str, arguments: dict | None = None) -> dict:
                result = await client.call_tool(tool, arguments or {})
                self.assertFalse(result.is_error, result)
                self.assertNotIn(FakeMoodle.PASSWORD, json.dumps(result.structured_content, ensure_ascii=False))
                return result.structured_content

            overview = await call("get_grades")
            self.assertEqual(overview["courses"], [
                {"course_id": 7, "course": "DESARROLLO MÓVIL", "grade": "8,50"},
                {"course_id": 8, "course": "ESTRUCTURA DE DATOS", "grade": None}])
            detail = await call("get_grades", {"course": "desarrollo movil"})
            self.assertEqual([(item["name"], item["category"], item["grade"]) for item in detail["items"]],
                             [("Práctica 3: App con Compose", "P1", "8,50")])
            self.assertEqual((detail["progress"]["total"], detail["progress"]["submitted"]), (1, 0))
            self.assertEqual(detail["progress"]["pending"][0]["assignment_id"], FakeMoodle.ASSIGNMENT_ID)

            agenda = await call("list_calendar_events")
            self.assertEqual([(event["name"], event["course"]) for event in agenda["events"]],
                             [("Práctica 3: App con Compose vence", "DESARROLLO MÓVIL")])

            news = await call("read_forum", {"course": "desarrollo movil"})
            course = news["courses"][0]
            self.assertEqual([item["title"] for item in course["announcements"]], ["Cambio de horario"])
            self.assertIn("miércoles pasa a las 10:00", course["latest"][0]["posts"][0]["content"])
            discussion = course["announcements"][0]["url"]

            thread = await call("read_forum", {"url": discussion})
            # Una compañera escribió «ya no puede responder» en su mensaje: eso no cierra el foro.
            self.assertTrue(thread["can_reply"])
            self.assertEqual([(post["post_id"], post["mine"]) for post in thread["posts"]],
                             [(501, False), (490, False), (491, False)])

            # Una compañera ya escribió el mismo texto: el del estudiante se publica igual, tras la vista previa.
            preview = await call("reply_to_forum", {"url": discussion, "message": "Gracias, profe <3"})
            self.assertEqual(preview["status"], "preview")
            self.assertRegex(preview["confirmation_token"], r"^[0-9a-f]{32}$")
            self.assertEqual(self.moodle.forum_replies, [])
            for arguments in ({"message": "Gracias, profe <3", "confirmed": True},
                              {"message": "Gracias, profe <3", "confirmed": True, "confirmation_token": "0" * 32},
                              {"message": "Gracias a todos", "confirmed": True,
                               "confirmation_token": preview["confirmation_token"]},
                              {"message": "Gracias, profe <3", "confirmed": True, "post_id": 490,
                               "confirmation_token": preview["confirmation_token"]}):
                refused = await client.call_tool("reply_to_forum", {"url": discussion, **arguments})
                self.assertEqual(refused.structured_content["error_code"], "invalid_arguments", arguments)
                self.assertIn("confirmation_token", refused.structured_content["message"])
            self.assertEqual(self.moodle.forum_replies, [])
            posted = await call("reply_to_forum", {"url": discussion, "message": "Gracias, profe <3", "confirmed": True,
                                                   "confirmation_token": preview["confirmation_token"]})
            self.assertEqual((posted["status"], posted["post_id"]), ("posted", 502))
            self.assertEqual(self.moodle.forum_replies, [
                {"postid": 501, "subject": "Re: Cambio de horario", "message": "<p>Gracias, profe &lt;3</p>",
                 "messageformat": 1}])
            repeated = await call("reply_to_forum", {"url": discussion, "message": "Gracias, profe <3", "confirmed": True,
                                                     "confirmation_token": preview["confirmation_token"]})
            self.assertEqual(repeated["status"], "already_posted")
            self.assertEqual(len(self.moodle.forum_replies), 1)
            self.assertTrue((await call("read_forum", {"url": discussion}))["posts"][-1]["mine"])

            quizzes = await call("list_quizzes", {"course": "desarrollo movil"})
            quiz = quizzes["quizzes"][0]
            self.assertEqual((quiz["name"], quiz["section"]), ("Evaluación de la Unidad 1", "Unidad 1"))
            self.assertIn("Intentos permitidos: 1", quiz["info"])
            self.assertEqual(quiz["attempts"], [{"Intento": "1", "Estado": "Finalizado", "Calificación / 10,00": "8,00"}])
            self.assertFalse(any("/mod/quiz/attempt.php" in path or "startattempt" in path for _, path in self.moodle.requests))

            group = await call("get_my_group", {"course": "desarrollo movil"})
            self.assertEqual((group["groups"], group["members"], group["teachers"]),
                             (["Grupo 8"], ["Carlos Mendoza", "Luisa Vera"], ["Ana Pérez"]))

            inbox = await call("list_notifications")
            self.assertEqual(inbox["notifications"][0]["text"], "Nota: 9")
            self.assertEqual((inbox["conversations"][0]["with"], inbox["conversations"][0]["last_message"]),
                             ("Ana Pérez", "Revisen el foro"))

            unit = await call("read_course_material", {"course": "desarrollo movil", "section": "unidad 1"})
            self.assertEqual((unit["latest_basis"], [item["name"] for item in unit["materials"]]),
                             ("section", ["Arreglos", "Apuntes de listas"]))
            self.assertEqual(unit["materials"][1]["content"], FakeMoodle.NOTES)

    async def test_one_chromium_serves_the_whole_conversation_and_closes_with_the_client(self):
        with patch("moodle_tasks.session.sync_playwright", wraps=session.sync_playwright) as playwright:
            async with Client(create_server(self.env_file)) as client:
                for _ in range(2):
                    listing = await client.call_tool("list_assignments")
                    self.assertFalse(listing.is_error, listing)
                # Cada consulta lee el Área personal una sola vez: la que carga la comprobación de sesión.
                self.assertEqual(sum(path == "/my/" for method, path in self.moodle.requests if method == "GET"), 2)
                detail = await client.call_tool("get_assignment", {"assignment_id": FakeMoodle.ASSIGNMENT_ID})
                self.assertFalse(detail.is_error, detail)
                connection = await client.call_tool("check_moodle_connection")
                self.assertTrue(connection.structured_content["connected"])
        # Un solo arranque de Chromium y un solo inicio de sesión para cuatro herramientas de Moodle.
        self.assertEqual(playwright.call_count, 1)
        self.assertEqual(self.moodle.logins, 1)
        # Al desconectarse el cliente no queda el hilo del navegador.
        self.assertEqual([thread.name for thread in threading.enumerate() if thread.name.startswith("moodle-browser")], [])

    async def test_without_the_session_cache_only_the_browser_is_reused(self):
        os.environ["MOODLE_SESSION_CACHE"] = "false"
        with patch("moodle_tasks.session.sync_playwright", wraps=session.sync_playwright) as playwright:
            async with Client(create_server(self.env_file)) as client:
                for _ in range(2):
                    result = await client.call_tool("get_assignment", {"assignment_id": FakeMoodle.ASSIGNMENT_ID})
                    self.assertFalse(result.is_error, result)
        self.assertEqual(playwright.call_count, 1)
        # Las cookies no pasan de una herramienta a otra: cada llamada inicia sesión.
        self.assertEqual(self.moodle.logins, 2)
        sessions = self.root / "cache" / "sessions"
        self.assertFalse(sessions.exists() and any(sessions.iterdir()))

    async def test_wrong_password_reports_an_error_and_keeps_no_session(self):
        self.env_file.write_text(f"MOODLE_URL={self.moodle.base_url}\nMOODLE_USERNAME={FakeMoodle.USERNAME}\nMOODLE_PASSWORD=incorrecta\n")
        async with Client(create_server(self.env_file)) as client:
            result = await client.call_tool("get_assignment", {"assignment_id": FakeMoodle.ASSIGNMENT_ID})
        self.assertTrue(result.is_error)
        self.assertNotIn("incorrecta", str(result))
        sessions = self.root / "cache" / "sessions"
        self.assertFalse(sessions.exists() and any(sessions.iterdir()))


if __name__ == "__main__":
    unittest.main()
