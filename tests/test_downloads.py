import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch

from playwright.sync_api import sync_playwright

import helpers  # noqa: F401 - aísla las pruebas de la configuración real
from moodle_tasks.config import Config
from moodle_tasks.downloads import attachment_name, download_attachment
from moodle_tasks.errors import MoodleAuthenticationError, MoodleHTTPError


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.page = MagicMock()
        self.settings = Config("https://moodle.test", "test", "test")
        self.url = "https://moodle.test/pluginfile.php/7/mod_assign/introattachment/0/Taller%20Semana%206.pdf"

    def response(self, body=b"%PDF-1.7\nexample", status=200, content_type="application/pdf", location=None):
        result = MagicMock()
        result.status = status
        result.headers = {"content-type": content_type}
        if location:
            result.headers["location"] = location
        result.body.return_value = body
        return result

    def test_decoded_filename_and_existing_file_are_preserved(self):
        self.page.context.request.get.return_value = self.response()
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory)
            original = destination / "Taller Semana 6.pdf"
            original.write_bytes(b"existing")
            result = download_attachment(self.page, self.settings, self.url, destination)
            self.assertEqual(original.read_bytes(), b"existing")
            self.assertEqual(result["name"], "Taller Semana 6 (1).pdf")
            self.assertTrue(Path(result["path"]).read_bytes().startswith(b"%PDF-"))
        self.page.context.request.get.return_value.dispose.assert_called_once()

    def test_login_redirect_and_html_retry_once_before_saving(self):
        for first in (self.response(status=302, location="/login/index.php"), self.response(
            body=b"<!DOCTYPE html><html>Login</html>", content_type="application/octet-stream"
        ), self.response(status=401), self.response(status=403)):
            with self.subTest(first=first):
                self.page.context.request.get.side_effect = [first, self.response()]
                with tempfile.TemporaryDirectory() as directory, patch("moodle_tasks.downloads.login") as renew:
                    result = download_attachment(self.page, self.settings, self.url, Path(directory))
                    self.assertEqual(result["name"], "Taller Semana 6.pdf")
                    renew.assert_called_once_with(self.page, self.settings)

    def test_a_resource_is_saved_with_the_name_of_the_file_it_redirects_to(self):
        from moodle_tasks.downloads import authenticated_content

        resource = "https://moodle.test/mod/resource/view.php?id=9"
        self.page.context.request.get.side_effect = [self.response(status=303, location=self.url), self.response()]
        body, content_type, final_url = authenticated_content(self.page, self.settings, resource)
        self.assertTrue(body.startswith(b"%PDF-"))
        self.assertEqual((content_type, final_url), ("application/pdf", self.url))
        self.assertIn("redirecciones de Moodle", authenticated_content.__doc__)
        self.page.context.request.get.side_effect = [self.response(status=303, location=self.url), self.response()]
        with tempfile.TemporaryDirectory() as directory:
            result = download_attachment(self.page, self.settings, resource, Path(directory))
        self.assertEqual(result["name"], "Taller Semana 6.pdf")

    def test_persistent_login_page_is_never_saved(self):
        self.page.context.request.get.return_value = self.response(body=b"<html>Login</html>", content_type="text/html")
        with tempfile.TemporaryDirectory() as directory, patch("moodle_tasks.downloads.login") as renew:
            with self.assertRaises(MoodleAuthenticationError):
                download_attachment(self.page, self.settings, self.url, Path(directory))
            renew.assert_called_once()
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_invalid_pdf_empty_file_and_server_error_are_not_saved_or_retried(self):
        for response, expected in ((self.response(body=b"not a pdf"), RuntimeError),
                                   (self.response(body=b""), RuntimeError),
                                   (self.response(status=502), MoodleHTTPError)):
            with self.subTest(response=response):
                self.page.context.request.get.return_value = response
                with tempfile.TemporaryDirectory() as directory, patch("moodle_tasks.downloads.login") as renew:
                    with self.assertRaises(expected):
                        download_attachment(self.page, self.settings, self.url, Path(directory))
                    renew.assert_not_called()
                    self.assertEqual(list(Path(directory).iterdir()), [])

    def test_external_links_are_rejected_and_redirects_never_requested(self):
        with tempfile.TemporaryDirectory() as directory:
            for url in ("https://other.test/pluginfile.php/a.pdf", "https://moodle.test/not-an-attachment"):
                with self.assertRaises(ValueError):
                    download_attachment(self.page, self.settings, url, Path(directory))
            self.page.context.request.get.assert_not_called()
            self.page.context.request.get.return_value = self.response(status=302, location="https://other.test/login")
            with patch("moodle_tasks.downloads.login"):
                with self.assertRaises(MoodleAuthenticationError):
                    download_attachment(self.page, self.settings, self.url, Path(directory))
            self.assertTrue(all(call.args[0] == self.url for call in self.page.context.request.get.call_args_list))

    def test_filename_cannot_escape_the_destination(self):
        self.assertEqual(attachment_name("https://moodle.test/pluginfile.php/%2E%2E%2Fsecret.pdf"), "_secret.pdf")
        self.assertEqual(attachment_name("https://moodle.test/pluginfile.php/CON.pdf"), "_CON.pdf")

    def test_attachments_and_deliveries_reject_the_same_windows_device_names(self):
        from moodle_tasks.document import safe_file_name

        for name in ("con", "PRN", "Aux", "nul", "COM1", "lpt9", "COM\u00b9", "LPT\u00b3"):
            with self.subTest(name=name):
                self.assertEqual(attachment_name(f"https://moodle.test/pluginfile.php/{name}.pdf"), f"_{name}.pdf")
                self.assertEqual(safe_file_name(name), f"_{name}")
        for name in ("CONSOLA", "COM10"):
            with self.subTest(name=name):
                self.assertEqual(attachment_name(f"https://moodle.test/pluginfile.php/{name}.pdf"), f"{name}.pdf")
                self.assertEqual(safe_file_name(name), name)

    def test_device_names_are_saved_as_real_files_on_every_system(self):
        # En Windows, «CON.pdf» abriría la consola en lugar de crear un archivo; el nombre limpio sí se guarda.
        with tempfile.TemporaryDirectory() as directory:
            for name in ("CON", "nul", "COM1", "LPT9"):
                with self.subTest(name=name):
                    path = Path(directory) / attachment_name(f"https://moodle.test/pluginfile.php/{name}.pdf")
                    path.write_bytes(b"%PDF-1.4")
                    self.assertIn(path.name, os.listdir(directory))
                    self.assertEqual(path.read_bytes(), b"%PDF-1.4")

    def test_real_playwright_download_uses_browser_session_cookies(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/start":
                    self.send_response(200)
                    self.send_header("Set-Cookie", "MoodleSession=test-session; Path=/; HttpOnly")
                    self.end_headers()
                    self.wfile.write(b"<html>Session</html>")
                elif self.headers.get("Cookie") == "MoodleSession=test-session":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/pdf")
                    self.end_headers()
                    self.wfile.write(b"%PDF-1.7\nauthenticated attachment")
                else:
                    self.send_response(302)
                    self.send_header("Location", "/login/index.php")
                    self.end_headers()

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            with sync_playwright() as playwright, tempfile.TemporaryDirectory() as directory:
                browser = playwright.chromium.launch(headless=True)
                try:
                    page = browser.new_page()
                    page.goto(base + "/start")
                    result = download_attachment(page, Config(base, "test", "test"), base + "/pluginfile.php/Taller.pdf", Path(directory))
                    self.assertEqual(Path(result["path"]).read_bytes(), b"%PDF-1.7\nauthenticated attachment")
                finally:
                    browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


class AttachmentNameTests(unittest.TestCase):
    def test_bidi_controls_and_long_names(self):
        from moodle_tasks.downloads import attachment_name
        self.assertEqual(attachment_name("https://m.test/pluginfile.php/1/factura\u202efdp.exe"), "facturafdp.exe")
        long_name = attachment_name("https://m.test/pluginfile.php/1/" + "á" * 300 + ".pdf")
        self.assertLessEqual(len(long_name.encode("utf-8")), 200)
        self.assertTrue(long_name.endswith(".pdf"))
        self.assertEqual(attachment_name("https://m.test/pluginfile.php/1/.bashrc"), "bashrc")
        self.assertEqual(attachment_name("https://m.test/pluginfile.php/1/%2e%2e%2fsecreto.txt"), "_secreto.txt")
        name = attachment_name("https://m.test/pluginfile.php/1/Gu%C3%ADa%20final.pdf")
        self.assertEqual(name, attachment_name("https://m.test/pluginfile.php/1/" + name))


class LinkedBudgetTests(unittest.TestCase):
    def test_total_text_budget_is_shared_between_links(self):
        from unittest.mock import patch

        from moodle_tasks import linked_content

        def fake_fetch(browser, links):
            return [{"resolved_url": link["url"], "title": "", "text": "x" * 20_000} for link in links]

        links = [{"name": "", "url": f"https://example.com/{index}"} for index in range(4)]
        with patch("moodle_tasks.linked_content.fetch_link_texts", side_effect=fake_fetch):
            result = linked_content.read_linked_resources(None, links)
        sizes = [len(item.get("content", "")) for item in result["linked_resources"]]
        self.assertEqual(sum(sizes), linked_content.MAX_CONTENT)
        self.assertTrue(result["linked_content_incomplete"])
        self.assertIn("límite total", result["linked_resources"][-1]["error"])

    def test_external_links_follow_up_to_six_redirects(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        from playwright.sync_api import sync_playwright

        from moodle_tasks import linked_content

        class Redirects(BaseHTTPRequestHandler):
            def do_GET(self):
                remaining = int(self.path.strip("/"))
                if remaining:
                    self.send_response(302)
                    self.send_header("Location", f"/{remaining - 1}")
                    self.end_headers()
                    return
                body = b"<html><body><p>Consigna final</p></body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Redirects)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        self.assertEqual(linked_content.MAX_REDIRECTS, 6)
        # El servidor de prueba es local: se omite solo la comprobación de dirección pública.
        with patch("moodle_tasks.linked_content.validate_public_url"), sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                result = linked_content.read_link(browser, {"name": "", "url": f"{base}/6"})
                self.assertIn("Consigna final", result["content"])
                with self.assertRaisesRegex(ValueError, "límite de redirecciones"):
                    linked_content.read_link(browser, {"name": "", "url": f"{base}/7"})
            finally:
                browser.close()

    def slow_server(self, delay: float):
        import threading
        import time
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        # Peticiones en curso a la vez: prueban la concurrencia sin depender de la velocidad del equipo.
        self.in_flight = 0
        self.max_in_flight = 0
        lock = threading.Lock()
        test = self

        class Slow(BaseHTTPRequestHandler):
            def do_GET(self):
                with lock:
                    test.in_flight += 1
                    test.max_in_flight = max(test.max_in_flight, test.in_flight)
                try:
                    time.sleep(delay)
                finally:
                    with lock:
                        test.in_flight -= 1
                if self.path == "/archivo":
                    body = b"%PDF-1.7"
                    self.send_response(200)
                    self.send_header("Content-Type", "application/pdf")
                else:
                    body = f"<html><body><p>Consigna {self.path}</p></body></html>".encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def test_external_links_load_at_the_same_time_and_keep_their_order(self):
        from playwright.sync_api import sync_playwright

        from moodle_tasks import linked_content

        base = self.slow_server(1.0)
        links = [{"name": "", "url": f"{base}/{index}"} for index in range(4)]
        with patch("moodle_tasks.linked_content.validate_public_url"), sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                result = linked_content.read_linked_resources(browser, links)
            finally:
                browser.close()
        self.assertEqual([item["content"] for item in result["linked_resources"]],
                         [f"Consigna /{index}" for index in range(4)])
        # Leídos uno tras otro, el servidor nunca tendría dos peticiones abiertas a la vez. Se cuenta la
        # concurrencia y no el tiempo total, que en un runner lento de CI no prueba nada.
        self.assertGreaterEqual(self.max_in_flight, 2)

    def test_a_file_link_is_rejected_without_waiting_for_a_download(self):
        from playwright.sync_api import sync_playwright

        from moodle_tasks import linked_content

        base = self.slow_server(0)
        with patch("moodle_tasks.linked_content.validate_public_url"), sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                result = linked_content.read_linked_resources(
                    browser, [{"name": "", "url": f"{base}/archivo"}, {"name": "", "url": f"{base}/guia"}])
            finally:
                browser.close()
        file, page = result["linked_resources"]
        self.assertIn("descargar un archivo", file["error"])
        self.assertEqual(page["content"], "Consigna /guia")

    def test_moodle_file_links_point_to_the_download_tool(self):
        from moodle_tasks import linked_content
        from moodle_tasks.config import Config
        config = Config("https://moodle.test", "u", "p")
        result = linked_content.read_linked_resources(None, [{"name": "", "url": "https://moodle.test/mod/resource/view.php?id=3"}],
                                                      config=config)
        self.assertEqual(result["linked_resources"][0]["kind"], "file")
        self.assertIn("download_assignment_attachments", result["linked_resources"][0]["error"])
