"""Archivos del modo remoto: aislamiento por usuario, enlaces de descarga firmados y limpieza."""

import mimetypes
import os
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

import helpers  # noqa: F401 - aísla las pruebas de la configuración real
from fake_moodle import FakeMoodle
from moodle_tasks.remote_files import (
    FILE_MAX_AGE_SECONDS,
    cleanup_all,
    content_disposition,
    media_type,
    resolve_download,
)
from moodle_tasks.remote_store import user_folder
from test_remote import RemoteTestCase, rpc_result, tool_payload

COVER = {"materia": "Desarrollo Móvil", "nombre_docente": "Ing. Ana Pérez", "estudiantes": ["Carlos Mendoza"],
         "carrera": "Software", "curso": "Quinto A", "anio": "2026"}
DOCUMENT = {"title": "Práctica 3: App con Compose",
            "blocks": [{"type": "heading", "level": 1, "text": "Desarrollo"},
                       {"type": "paragraph", "text": "Se implementó la pantalla principal."}]}


class RemoteFilesTestCase(RemoteTestCase):
    def setUp(self):
        super().setUp()
        self.access = self.connect()["access_token"]
        self.folder = user_folder("estudiante")
        self.user_root = self.settings.data_dir / "users" / self.folder
        self.tool("configuration_status")      # crea la carpeta del usuario

    def tool(self, name: str, arguments: dict | None = None, token: str | None = None) -> dict:
        response = self.call(token or self.access, "tools/call", {"name": name, "arguments": arguments or {}})
        self.assertEqual(response.status_code, 200, response.text)
        return tool_payload(response)

    def fetch(self, url: str):
        return self.client.get(urlsplit(url).path)

    def other_user(self) -> str:
        self.remote.store.save_user("intruso", "mala-clave")
        return self.remote.store.issue_tokens(client_id="cliente-x", subject="intruso", scopes=[], resource=None)["access"]

    def download_attachments(self) -> dict:
        data = self.tool("download_assignment_attachments", {"assignment_id": FakeMoodle.ASSIGNMENT_ID})
        self.assertNotIn("error_code", data, data)
        return data

    def build(self, **extra) -> dict:
        data = self.tool("build_delivery_document", {"document": DOCUMENT, "cover": COVER, **extra})
        self.assertEqual(data.get("status"), "ok", data)
        return data


class IsolationTests(RemoteFilesTestCase):
    def test_downloads_land_in_the_users_folder_only(self):
        other = self.other_user()
        data = self.download_attachments()
        self.assertEqual(data["destination_directory"], "Moodle/Práctica 3_ App con Compose")
        item = data["files"][0]
        self.assertEqual(item["path"], "Moodle/Práctica 3_ App con Compose/guia.pdf")
        self.assertTrue((self.user_root / item["path"]).read_bytes().startswith(b"%PDF-"))
        self.assertNotIn(str(self.root), str(data))
        # El otro usuario tiene su carpeta y nada de lo del primero.
        self.tool("configuration_status", token=other)
        other_root = self.settings.data_dir / "users" / user_folder("intruso")
        self.assertFalse((other_root / "Moodle").exists())
        self.assertEqual([path for path in other_root.rglob("*.pdf")], [])

    def test_upload_accepts_only_paths_inside_the_users_folder(self):
        built = self.build()
        outside = self.root / "fuera.pdf"
        outside.write_bytes((self.user_root / built["pdf_path"]).read_bytes())
        for bad in (str(outside), "../../fuera.pdf", str(self.settings.data_dir / "remote.sqlite3"), "sessions/x.pdf"):
            with self.subTest(bad=bad):
                failed = self.tool("upload_assignment_files", {"assignment_id": FakeMoodle.ASSIGNMENT_ID, "file_paths": [bad]})
                self.assertEqual(failed["error_code"], "invalid_arguments", failed)
                self.assertIn("carpeta de archivos", failed["message"])
        self.assertEqual(self.moodle.saved_files, [])
        # Dentro (relativa o absoluta) sí se sube.
        done = self.tool("upload_assignment_files", {
            "assignment_id": FakeMoodle.ASSIGNMENT_ID,
            "file_paths": [built["docx_path"], str(self.user_root / built["pdf_path"])]})
        self.assertEqual(done["status"], "uploaded", done)
        self.assertEqual(len(self.moodle.saved_files), 2)

    def test_another_users_files_cannot_be_uploaded(self):
        built = self.build()
        other = self.other_user()
        failed = self.tool("upload_assignment_files", {
            "assignment_id": FakeMoodle.ASSIGNMENT_ID, "file_paths": [str(self.user_root / built["pdf_path"])]}, token=other)
        self.assertEqual(failed["error_code"], "invalid_arguments", failed)
        missing = self.tool("upload_assignment_files", {
            "assignment_id": FakeMoodle.ASSIGNMENT_ID, "file_paths": [built["pdf_path"]]}, token=other)
        self.assertEqual(missing["status"], "blocked", missing)     # relativa: se busca en SU carpeta y no existe

    def test_destinations_are_confined_too(self):
        failed = self.tool("download_assignment_attachments", {
            "assignment_id": FakeMoodle.ASSIGNMENT_ID, "destination_directory": str(self.root / "otro")})
        self.assertEqual(failed["error_code"], "invalid_arguments", failed)
        self.assertFalse((self.root / "otro").exists())
        ok = self.tool("download_assignment_attachments", {
            "assignment_id": FakeMoodle.ASSIGNMENT_ID, "destination_directory": "mis-anexos"})
        self.assertEqual(ok["destination_directory"], "mis-anexos")
        self.assertTrue((self.user_root / "mis-anexos" / "guia.pdf").is_file())

    @unittest.skipIf(os.name == "nt", "Crear enlaces simbólicos requiere privilegios en Windows")
    def test_a_symlink_cannot_leave_the_folder(self):
        secret = self.root / "secreto.pdf"
        secret.write_bytes(b"%PDF-1.4 secreto")
        (self.user_root / "enlace.pdf").symlink_to(secret)
        failed = self.tool("upload_assignment_files", {"assignment_id": FakeMoodle.ASSIGNMENT_ID, "file_paths": ["enlace.pdf"]})
        self.assertEqual(failed["error_code"], "invalid_arguments", failed)


class DownloadLinkTests(RemoteFilesTestCase):
    def test_attachment_link_serves_the_bytes_with_download_headers(self):
        item = self.download_attachments()["files"][0]
        self.assertTrue(item["download_url"].startswith("http://localhost:8000/files/"))
        response = self.fetch(item["download_url"])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, (self.user_root / item["path"]).read_bytes())
        self.assertEqual(response.headers["content-type"], "application/pdf")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertIn("attachment;", response.headers["content-disposition"])
        self.assertIn("filename*=UTF-8''guia.pdf", response.headers["content-disposition"])

    def test_built_documents_come_with_links_and_stay_under_the_user_root(self):
        built = self.build()
        self.assertFalse(built["opened"])
        self.assertEqual(built["pdf_path"], "entregas/Práctica 3 App con Compose.pdf")
        by_name = {item["name"]: item for item in built["files"]}
        self.assertEqual(set(by_name), {"Práctica 3 App con Compose.docx", "Práctica 3 App con Compose.pdf"})
        for item in by_name.values():
            self.assertTrue((self.user_root / item["path"]).is_file())
        pdf = self.fetch(by_name["Práctica 3 App con Compose.pdf"]["download_url"])
        self.assertEqual((pdf.status_code, pdf.headers["content-type"]), (200, "application/pdf"))
        self.assertTrue(pdf.content.startswith(b"%PDF-"))
        self.assertIn("filename*=UTF-8''Pr%C3%A1ctica%203%20App%20con%20Compose.pdf", pdf.headers["content-disposition"])
        docx = self.fetch(by_name["Práctica 3 App con Compose.docx"]["download_url"])
        self.assertIn("wordprocessingml", docx.headers["content-type"])
        self.assertEqual(list((self.user_root / "workspaces").glob("moodle-doc-*")), [])
        self.assertEqual(list(self.user_root.glob("**/*.docx"))[0].parent.name, "entregas")

    def test_finish_delivery_copies_inside_and_never_opens(self):
        built = self.build()
        finished = self.tool("finish_delivery", {
            "docx_path": built["docx_path"], "pdf_path": built["pdf_path"], "destination_directory": "final"})
        self.assertNotIn("error_code", finished, finished)
        self.assertFalse(finished["opened"])
        self.assertEqual(finished["pdf_path"], "final/Práctica 3 App con Compose.pdf")
        self.assertEqual(self.fetch(finished["files"][1]["download_url"]).status_code, 200)
        outside = self.tool("finish_delivery", {
            "docx_path": built["docx_path"], "pdf_path": built["pdf_path"], "destination_directory": str(self.root / "x")})
        self.assertEqual(outside["error_code"], "invalid_arguments", outside)

    def test_template_has_a_link(self):
        data = self.tool("get_document_template")
        self.assertTrue((self.user_root / data["template_path"]).is_file())
        self.assertEqual(self.fetch(data["download_url"]).status_code, 200)
        self.assertNotIn(str(Path(__file__).resolve().parents[1]), data["template_path"])

    def test_study_material_files_have_links(self):
        data = self.tool("read_course_material", {"url": f"{self.moodle.base_url}/mod/resource/view.php?id=21"})
        self.assertNotIn("error_code", data, data)
        item = data["files"][0]
        self.assertTrue(item["path"].startswith("Moodle/Material de estudio/"))
        self.assertEqual(self.fetch(item["download_url"]).status_code, 200)

    def test_forged_expired_and_foreign_tokens_are_a_plain_404(self):
        url = self.download_attachments()["files"][0]["download_url"]
        token = urlsplit(url).path.rsplit("/", 1)[1]
        links, relative = self.remote.registry.links, "Moodle/Práctica 3_ App con Compose/guia.pdf"
        flipped = token[:-2] + ("AA" if token[-2:] != "AA" else "BB")
        payload, _, mac = token.partition(".")
        other_user = links.sign(user_folder("intruso"), relative)
        cases = {
            "firma alterada": flipped,
            "carga con otra firma": payload + "." + links.sign("0" * 32, relative).split(".")[1],
            "caducado": links.sign(self.folder, relative, now=time.time() - 25 * 3600),
            "otro usuario": other_user,
            "sin firma": payload, "vacío": "x", "basura": "!!!.???",
            "escapa con ..": links.sign(self.folder, "../" + user_folder("intruso") + "/x.pdf"),
            "absoluta": links.sign(self.folder, str(self.settings.data_dir / "remote.sqlite3")),
            "sesiones": links.sign(self.folder, "sessions/x"),
            "base de datos": links.sign(self.folder, "../../remote.sqlite3"),
        }
        for label, bad in cases.items():
            with self.subTest(label=label):
                response = self.client.get(f"/files/{bad}")
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.text, "No encontrado")
        self.assertEqual(self.client.get(f"/files/{token}").status_code, 200)
        self.assertEqual(self.client.get("/files/" + links.sign(self.folder, "Moodle/inexistente.pdf")).status_code, 404)

    @unittest.skipIf(os.name == "nt", "Crear enlaces simbólicos requiere privilegios en Windows")
    def test_a_symlink_inside_the_folder_cannot_serve_outside_files(self):
        secret = self.root / "secreto.txt"
        secret.write_text("privado")
        (self.user_root / "entregas").mkdir(exist_ok=True)
        (self.user_root / "entregas" / "enlace.txt").symlink_to(secret)
        token = self.remote.registry.links.sign(self.folder, "entregas/enlace.txt")
        self.assertEqual(self.client.get(f"/files/{token}").status_code, 404)

    def test_the_link_key_is_not_the_encryption_key_and_depends_on_the_secret(self):
        links = self.remote.registry.links
        from moodle_tasks.remote_files import FileLinks
        self.assertNotEqual(links.key, self.remote.store.keys.signing)
        token = links.sign(self.folder, "a.pdf")
        self.assertIsNone(FileLinks("otro-secreto", links.public_url).verify(token))
        self.assertEqual(links.verify(token), (self.folder, "a.pdf"))

    def test_local_mode_responses_stay_the_same(self):
        from moodle_tasks.server import MoodleTools
        tools = MoodleTools(self.root / "env")
        self.assertIsNone(tools.files_root)
        self.assertEqual(tools.expose_files({"name": "a", "path": "/tmp/a"}), {"name": "a", "path": "/tmp/a"})
        # En local es la ruta nativa del sistema (con barras invertidas en Windows).
        self.assertEqual(tools.shown_path(Path("/tmp/a")), str(Path("/tmp/a")))
        tools.close()

    def test_tools_listing_documents_the_links(self):
        listing = rpc_result(self.call(self.access, "tools/list"))["result"]["tools"]
        schemas = {tool["name"]: tool["outputSchema"]["properties"] for tool in listing}
        self.assertIn("download_url", schemas["download_assignment_attachments"]["files"]["items"]["properties"])
        self.assertIn("download_url", schemas["build_delivery_document"]["files"]["items"]["properties"])
        self.assertIn("download_url", schemas["get_document_template"])
        initialized = self.call(self.access, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                            "clientInfo": {"name": "t", "version": "1"}})
        self.assertIn("download_url", rpc_result(initialized)["result"]["instructions"])

    def test_media_types_do_not_depend_on_the_system_mime_database(self):
        # Simula Arch/contenedores/Windows sin base MIME: mimetypes vacío; el mapa propio debe bastar.
        with mock.patch.object(mimetypes, "guess_type", lambda *args, **kwargs: (None, None)):
            self.assertIsNone(mimetypes.guess_type("a.docx")[0])
            self.assertEqual(media_type("a.DOCX"),
                             "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
            self.assertEqual(media_type("a.pdf"), "application/pdf")
            self.assertEqual(media_type("a.desconocido"), "application/octet-stream")

    def test_content_disposition_is_safe(self):
        header = content_disposition('a"b\r\nÑ.pdf')
        self.assertNotIn("\n", header)
        self.assertNotIn('b"', header)
        self.assertIn("filename*=UTF-8''a%22b%0D%0A%C3%91.pdf", header)

    def test_resolve_download_rejects_bad_folder_names(self):
        links = self.remote.registry.links
        self.assertIsNone(resolve_download(links, self.settings.data_dir, links.sign("../x", "a.pdf")))


class CleanupTests(RemoteFilesTestCase):
    def test_old_files_and_workspaces_are_deleted_and_recent_or_private_ones_stay(self):
        self.download_attachments()
        built = self.build()
        old_time = time.time() - FILE_MAX_AGE_SECONDS - 3600
        old_download = next((self.user_root / "Moodle").rglob("guia.pdf"))
        workspace = self.user_root / "workspaces" / "moodle-doc-viejo"
        workspace.mkdir(parents=True)
        (workspace / "x.docx").write_bytes(b"x")
        session_file = self.user_root / "sessions" / "estado.json"
        session_file.parent.mkdir(exist_ok=True)
        session_file.write_text("{}")
        for path in (old_download, workspace, session_file):
            os.utime(path, (old_time, old_time))
        removed = cleanup_all(self.settings.data_dir)
        self.assertGreaterEqual(removed, 2)
        self.assertFalse(old_download.exists())
        self.assertFalse(old_download.parent.exists())          # la carpeta vacía también se va
        self.assertFalse(workspace.exists())
        self.assertTrue(session_file.exists())                  # las cookies no caducan por esta vía
        self.assertTrue((self.user_root / built["pdf_path"]).exists())     # lo reciente se queda

    def test_old_deliveries_expire_and_a_missing_root_is_fine(self):
        built = self.build()
        for item in built["files"]:
            os.utime(self.user_root / item["path"], (1, 1))
        cleanup_all(self.settings.data_dir)
        self.assertFalse(any(self.user_root.glob("entregas/*.pdf")))
        self.assertEqual(cleanup_all(self.root / "no-existe"), 0)


if __name__ == "__main__":
    unittest.main()
