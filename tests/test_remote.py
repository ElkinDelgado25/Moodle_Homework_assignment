"""Servidor remoto: OAuth completo (registro, /login, código, token) y herramientas por usuario, contra el Moodle falso."""

import base64
import hashlib
import json
import os
import re
import secrets
import tempfile
import unittest
from html import unescape
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from starlette.testclient import TestClient

import helpers
from fake_moodle import FakeMoodle
from moodle_tasks.remote import RemoteConfigError, RemoteSettings, build_app
from moodle_tasks.remote_auth import RateLimiter
from moodle_tasks.remote_store import Keys, SecretKeyError, normalize_user

REDIRECT = "https://claude.ai/api/mcp/auth_callback"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def rpc(method: str, params: dict | None = None, identifier: int = 1) -> dict:
    return {"jsonrpc": "2.0", "id": identifier, "method": method, "params": params or {}}


def rpc_result(response) -> dict:
    """El cuerpo de una respuesta MCP, sea JSON o un evento SSE."""
    text = response.text
    if response.headers.get("content-type", "").startswith("text/event-stream"):
        text = "".join(line[5:].strip() for line in text.splitlines() if line.startswith("data:"))
    return json.loads(text)


def tool_payload(response) -> dict:
    return rpc_result(response)["result"]["structuredContent"]


class RemoteTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.moodle = FakeMoodle(helpers.make_pdf(self.root / "guia.pdf").read_bytes()).__enter__()
        self.settings = RemoteSettings(self.moodle.base_url, "http://localhost:8000", "secreto-de-prueba-largo",
                                       self.root / "data")
        self.remote = build_app(self.settings, host="0.0.0.0", limiter=RateLimiter())
        self.client = TestClient(self.remote.app, base_url="http://localhost:8000")
        self.client.__enter__()
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.client.__exit__(None, None, None)
        # En Windows un SQLite abierto impide borrar la carpeta temporal: se cierra antes (cerrar dos veces es inocuo).
        self.remote.store.close()
        self.moodle.__exit__(None, None, None)
        self.temporary.cleanup()

    # ------------------------------------------------------------- flujo OAuth

    def register(self) -> str:
        response = self.client.post("/register", json={
            "redirect_uris": [REDIRECT], "token_endpoint_auth_method": "none", "client_name": "claude.ai",
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"]})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["client_id"]

    def authorize(self, client_id: str, verifier: str, redirect: str = REDIRECT, state: str = "estado-1"):
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        return self.client.get("/authorize", params={
            "response_type": "code", "client_id": client_id, "redirect_uri": redirect, "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256"}, follow_redirects=False)

    def open_login(self, client_id: str, verifier: str) -> tuple[str, str]:
        """(identificador de la petición, campo csrf) del formulario de /login."""
        redirect = self.authorize(client_id, verifier)
        self.assertEqual(redirect.status_code, 302, redirect.text)
        location = urlsplit(redirect.headers["location"])
        self.assertEqual(location.path, "/login")
        page = self.client.get(f"/login?{location.query}")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Conectar Moodle ULEAM con Claude", page.text)
        self.assertIn("cifrada", page.text)
        csrf = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
        return parse_qs(location.query)["request"][0], csrf

    def submit_login(self, request_id: str, csrf: str, username: str, password: str):
        return self.client.post("/login", data={"request": request_id, "csrf": csrf, "username": username,
                                                "password": password})

    def connect(self, username: str = FakeMoodle.USERNAME, password: str = FakeMoodle.PASSWORD) -> dict:
        """Recorre el flujo entero y devuelve la respuesta del /token."""
        client_id = self.register()
        verifier = secrets.token_urlsafe(48)
        request_id, csrf = self.open_login(client_id, verifier)
        done = self.submit_login(request_id, csrf, username, password)
        self.assertEqual(done.status_code, 200, done.text)
        self.assertIn(f"Conectado como {username}", done.text)
        self.assertIn("Volver a Claude", done.text)
        self.assertIn('http-equiv="refresh"', done.text)
        link = unescape(re.search(r'class="button" href="([^"]+)"', done.text).group(1))
        self.assertTrue(link.startswith(REDIRECT + "?"))
        query = parse_qs(urlsplit(link).query)
        self.assertEqual(query["state"], ["estado-1"])
        token = self.client.post("/token", data={
            "grant_type": "authorization_code", "code": query["code"][0], "code_verifier": verifier,
            "client_id": client_id, "redirect_uri": REDIRECT})
        self.assertEqual(token.status_code, 200, token.text)
        return {**token.json(), "client_id": client_id, "code": query["code"][0], "verifier": verifier}

    def call(self, token: str, method: str, params: dict | None = None):
        return self.client.post("/mcp", headers={**MCP_HEADERS, "Authorization": f"Bearer {token}"},
                                json=rpc(method, params))


class OAuthFlowTests(RemoteTestCase):
    def test_version_reports_commit_without_login(self):
        with patch.dict(os.environ, {"MOODLE_GIT_SHA": "abc123"}):
            response = self.client.get("/version")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json()["commit"], "abc123")
        self.assertTrue(isinstance(response.json()["version"], str) and response.json()["version"])

    def test_version_without_commit_is_unknown(self):
        for valor in (None, ""):
            environment = {k: v for k, v in os.environ.items() if k != "MOODLE_GIT_SHA"}
            if valor is not None:
                environment["MOODLE_GIT_SHA"] = valor
            with patch.dict(os.environ, environment, clear=True):
                self.assertEqual(self.client.get("/version").json()["commit"], "desconocido")

    def test_health_and_metadata_need_no_login(self):
        self.assertEqual((self.client.get("/healthz").status_code, self.client.get("/healthz").text), (200, "ok"))
        server = self.client.get("/.well-known/oauth-authorization-server").json()
        self.assertEqual(server["issuer"], "http://localhost:8000")
        self.assertEqual(server["registration_endpoint"], "http://localhost:8000/register")
        self.assertEqual(server["code_challenge_methods_supported"], ["S256"])
        for path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
            resource = self.client.get(path).json()
            self.assertEqual(resource["resource"], "http://localhost:8000/mcp")
            self.assertEqual(resource["authorization_servers"], ["http://localhost:8000"])

    def test_icons_are_public_with_their_content_type(self):
        for path, kind in (("/favicon.ico", "image/x-icon"), ("/favicon.svg", "image/svg+xml"),
                           ("/icon.png", "image/png"), ("/apple-touch-icon.png", "image/png")):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertEqual(response.headers["content-type"].split(";")[0], kind, path)
            self.assertEqual(response.headers["cache-control"], "public, max-age=86400", path)
            self.assertTrue(response.content, path)
        self.assertTrue(self.client.get("/icon.png").content.startswith(b"\x89PNG"))

    def test_home_page_is_public_and_declares_the_icons(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn('rel="icon" href="/favicon.svg"', response.text)
        self.assertIn("Moodle MCP", response.text)

    def test_initialize_declares_the_icons(self):
        access = self.connect()["access_token"]
        response = self.call(access, "initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
        info = rpc_result(response)["result"]["serverInfo"]
        self.assertEqual(info["websiteUrl"], "http://localhost:8000")
        sources = {icon["src"]: icon["mimeType"] for icon in info["icons"]}
        self.assertEqual(sources, {"http://localhost:8000/icon.png": "image/png",
                                   "http://localhost:8000/favicon.svg": "image/svg+xml"})

    def test_full_flow_then_mcp_tools_with_the_bearer(self):
        tokens = self.connect()
        self.assertEqual(tokens["token_type"], "Bearer")
        self.assertEqual(tokens["expires_in"], 3600)
        access = tokens["access_token"]
        listing = self.call(access, "tools/list")
        self.assertEqual(listing.status_code, 200, listing.text)
        names = {tool["name"] for tool in rpc_result(listing)["result"]["tools"]}
        self.assertTrue({"list_assignments", "check_moodle_connection", "configuration_status"} <= names)
        checked = self.call(access, "tools/call", {"name": "check_moodle_connection", "arguments": {}})
        self.assertEqual(tool_payload(checked), {"connected": True})
        self.assertGreaterEqual(self.moodle.logins, 2)  # una al validar el formulario y otra de la herramienta, o su sesión

    def test_configuration_status_reveals_nothing_of_the_server(self):
        access = self.connect()["access_token"]
        status = self.call(access, "tools/call", {"name": "configuration_status", "arguments": {}})
        self.assertEqual(tool_payload(status), {"configured": True, "missing_variables": []})
        self.assertNotIn(str(self.root), status.text)

    def test_bad_password_shows_the_form_again_without_a_code(self):
        client_id, verifier = self.register(), secrets.token_urlsafe(48)
        request_id, csrf = self.open_login(client_id, verifier)
        failed = self.submit_login(request_id, csrf, FakeMoodle.USERNAME, "otra-clave")
        self.assertEqual(failed.status_code, 200)
        self.assertIn("Moodle no aceptó el usuario o la contraseña.", failed.text)
        self.assertNotIn("code=", failed.text)
        self.assertNotIn("Conectado como", failed.text)
        self.assertIn(FakeMoodle.USERNAME, failed.text)          # conserva el usuario escrito
        self.assertNotIn("otra-clave", failed.text)              # nunca devuelve la contraseña
        self.assertIsNone(self.remote.store.get_user(FakeMoodle.USERNAME))

    def test_login_attempts_are_limited(self):
        client_id, verifier = self.register(), secrets.token_urlsafe(48)
        request_id, csrf = self.open_login(client_id, verifier)
        for _ in range(5):
            failed = self.submit_login(request_id, csrf, "estudiante", "mala")
            self.assertEqual(failed.status_code, 200)
            csrf = re.search(r'name="csrf" value="([^"]+)"', failed.text).group(1)   # cada formulario trae el suyo
        blocked = self.submit_login(request_id, csrf, "estudiante", FakeMoodle.PASSWORD)
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Demasiados intentos", blocked.text)
        self.assertIsNone(self.remote.store.get_user(FakeMoodle.USERNAME))

    def test_the_form_needs_its_csrf_token_and_cookie(self):
        client_id, verifier = self.register(), secrets.token_urlsafe(48)
        request_id, csrf = self.open_login(client_id, verifier)
        forged = self.submit_login(request_id, "falso.firma", FakeMoodle.USERNAME, FakeMoodle.PASSWORD)
        self.assertEqual(forged.status_code, 400)
        self.client.cookies.clear()
        without_cookie = self.submit_login(request_id, csrf, FakeMoodle.USERNAME, FakeMoodle.PASSWORD)
        self.assertEqual(without_cookie.status_code, 400)
        self.assertIsNone(self.remote.store.get_user(FakeMoodle.USERNAME))

    def test_an_unknown_or_used_request_is_expired(self):
        self.assertEqual(self.client.get("/login?request=inventada").status_code, 400)
        client_id, verifier = self.register(), secrets.token_urlsafe(48)
        request_id, csrf = self.open_login(client_id, verifier)
        self.assertEqual(self.submit_login(request_id, csrf, FakeMoodle.USERNAME, FakeMoodle.PASSWORD).status_code, 200)
        again = self.submit_login(request_id, csrf, FakeMoodle.USERNAME, FakeMoodle.PASSWORD)
        self.assertEqual(again.status_code, 400)

    def test_redirect_uri_must_be_registered(self):
        client_id = self.register()
        response = self.authorize(client_id, secrets.token_urlsafe(48), redirect="https://malo.example/cb")
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("location", response.headers)

    def test_a_code_works_once_and_needs_its_pkce_verifier(self):
        client_id, verifier = self.register(), secrets.token_urlsafe(48)
        request_id, csrf = self.open_login(client_id, verifier)
        done = self.submit_login(request_id, csrf, FakeMoodle.USERNAME, FakeMoodle.PASSWORD)
        code = parse_qs(urlsplit(unescape(re.search(r'class="button" href="([^"]+)"', done.text).group(1))).query)["code"][0]
        form = {"grant_type": "authorization_code", "code": code, "client_id": client_id, "redirect_uri": REDIRECT}
        self.assertEqual(self.client.post("/token", data={**form, "code_verifier": "x" * 50}).status_code, 400)
        self.assertEqual(self.client.post("/token", data={**form, "code_verifier": verifier}).status_code, 200)
        self.assertEqual(self.client.post("/token", data={**form, "code_verifier": verifier}).status_code, 400)

    def test_refresh_rotates_and_revoke_ends_the_session(self):
        tokens = self.connect()
        form = {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"], "client_id": tokens["client_id"]}
        renewed = self.client.post("/token", data=form)
        self.assertEqual(renewed.status_code, 200, renewed.text)
        self.assertNotEqual(renewed.json()["access_token"], tokens["access_token"])
        self.assertEqual(self.call(tokens["access_token"], "tools/list").status_code, 401)   # el par anterior murió
        self.assertEqual(self.client.post("/token", data=form).status_code, 400)             # y no se reutiliza
        new_access = renewed.json()["access_token"]
        self.assertEqual(self.call(new_access, "tools/list").status_code, 200)
        revoked = self.client.post("/revoke", data={"token": new_access, "client_id": tokens["client_id"],
                                                           "client_secret": ""})   # el SDK exige el campo aunque el cliente sea público
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertEqual(self.call(new_access, "tools/list").status_code, 401)

    def test_expired_access_token_is_refused(self):
        tokens = self.connect()
        self.remote.store._execute("UPDATE tokens SET expires_at = 1 WHERE kind = 'access'")
        self.assertEqual(self.call(tokens["access_token"], "tools/list").status_code, 401)

    def test_invalid_bearer_gets_401_with_www_authenticate(self):
        for headers in ({}, {"Authorization": "Bearer inventado"}):
            response = self.client.post("/mcp", headers={**MCP_HEADERS, **headers}, json=rpc("tools/list"))
            self.assertEqual(response.status_code, 401)
            challenge = response.headers["www-authenticate"]
            self.assertTrue(challenge.startswith("Bearer"))
            self.assertIn("http://localhost:8000/.well-known/oauth-protected-resource/mcp", challenge)


class PerUserTests(RemoteTestCase):
    def test_each_user_gets_their_own_tools_and_session_folder(self):
        store, registry = self.remote.store, self.remote.registry
        first, second = store.save_user("Estudiante ", "clave-1"), store.save_user("otra.persona@uleam.edu.ec", "clave-2")
        self.assertEqual(first, "estudiante")
        tools_a, tools_b = registry.tools_for(first), registry.tools_for(second)
        self.assertIsNot(tools_a, tools_b)
        self.assertIs(registry.tools_for(first), tools_a)
        self.assertIsNot(tools_a.moodle_lock, tools_b.moodle_lock)
        self.assertIsNot(tools_a.browser, tools_b.browser)
        self.assertIsNot(tools_a.drafts, tools_b.drafts)
        self.assertEqual((tools_a.config().username, tools_b.config().username), ("Estudiante", "otra.persona@uleam.edu.ec"))
        self.assertNotEqual(tools_a.user_root, tools_b.user_root)
        self.assertEqual(tools_a.user_root.parent, self.settings.data_dir / "users")
        self.assertEqual(tools_a.config().session_dir, tools_a.user_root / "sessions")
        self.assertNotIn("otra.persona", str(tools_b.user_root))     # la carpeta es un hash, no el correo

    def test_the_bearer_decides_which_user_answers(self):
        mine = self.connect()["access_token"]
        store = self.remote.store
        store.save_user("intruso", "mala-clave")
        other = store.issue_tokens(client_id="cliente-x", subject="intruso", scopes=[], resource=None)
        mine_result = self.call(mine, "tools/call", {"name": "check_moodle_connection", "arguments": {}})
        other_result = self.call(other["access"], "tools/call", {"name": "check_moodle_connection", "arguments": {}})
        self.assertTrue(tool_payload(mine_result)["connected"])
        failed = tool_payload(other_result)
        self.assertFalse(failed["connected"])
        self.assertNotIn("mala-clave", json.dumps(failed))
        self.assertEqual(set(self.remote.registry._tools), {"estudiante", "intruso"})

    def test_logging_in_again_replaces_the_instance(self):
        self.connect()
        before = self.remote.registry.tools_for("estudiante")
        self.connect()
        self.assertIsNot(self.remote.registry.tools_for("estudiante"), before)

    def test_a_deleted_account_cannot_use_its_tokens(self):
        access = self.connect()["access_token"]
        self.remote.store.delete_user("estudiante")
        self.assertEqual(self.call(access, "tools/list").status_code, 401)


class StoreTests(RemoteTestCase):
    def test_the_password_is_not_in_the_database_in_plain_text(self):
        self.connect()
        found = b""
        for path in self.settings.data_dir.iterdir():
            found += path.read_bytes()
        self.assertNotIn(FakeMoodle.PASSWORD.encode(), found)
        self.assertIsNotNone(self.remote.store.get_user("estudiante"))
        self.assertEqual(self.remote.store.get_user("estudiante"), ("estudiante", FakeMoodle.PASSWORD))

    def test_tokens_are_stored_only_as_hashes_and_survive_a_restart(self):
        tokens = self.connect()
        content = b"".join(path.read_bytes() for path in self.settings.data_dir.iterdir())
        self.assertNotIn(tokens["access_token"].encode(), content)
        self.assertNotIn(tokens["refresh_token"].encode(), content)
        restarted = build_app(self.settings, host="0.0.0.0")
        self.addCleanup(restarted.store.close)
        with TestClient(restarted.app, base_url="http://localhost:8000") as other:
            response = other.post("/mcp", headers={**MCP_HEADERS, "Authorization": f"Bearer {tokens['access_token']}"},
                                  json=rpc("tools/list"))
            self.assertEqual(response.status_code, 200, response.text)

    def test_a_different_secret_cannot_read_the_passwords(self):
        self.connect()
        other = RemoteSettings(self.settings.moodle_url, self.settings.public_url, "otro-secreto", self.settings.data_dir)
        store = build_app(other).store
        self.addCleanup(store.close)
        self.assertIsNone(store.get_user("estudiante"))

    @unittest.skipIf(os.name == "nt", "Los permisos POSIX no existen en Windows")
    def test_the_data_folder_is_private(self):
        self.connect()
        self.assertEqual(self.settings.data_dir.stat().st_mode & 0o077, 0)
        self.assertEqual((self.settings.data_dir / "remote.sqlite3").stat().st_mode & 0o077, 0)


class SettingsTests(unittest.TestCase):
    VALUES = {"MOODLE_URL": "https://moodle.test/", "MOODLE_PUBLIC_URL": "https://mcp.ejemplo.com/",
              "MOODLE_SERVER_SECRET_KEY": "x", "MOODLE_DATA_DIR": "/data"}

    def test_valid_values(self):
        settings = RemoteSettings.from_values(self.VALUES)
        self.assertEqual((settings.moodle_url, settings.public_url, settings.data_dir),
                         ("https://moodle.test", "https://mcp.ejemplo.com", Path("/data")))

    def test_each_missing_variable_is_named(self):
        for name in self.VALUES:
            with self.subTest(name=name), self.assertRaisesRegex(RemoteConfigError, name):
                RemoteSettings.from_values({key: value for key, value in self.VALUES.items() if key != name})

    def test_the_public_url_must_be_an_https_origin(self):
        for bad in ("http://mcp.ejemplo.com", "https://mcp.ejemplo.com/mcp", "mcp.ejemplo.com"):
            with self.subTest(bad=bad), self.assertRaises(RemoteConfigError):
                RemoteSettings.from_values({**self.VALUES, "MOODLE_PUBLIC_URL": bad})
        RemoteSettings.from_values({**self.VALUES, "MOODLE_PUBLIC_URL": "http://localhost:8000"})

    def test_an_empty_secret_is_refused(self):
        with self.assertRaises(SecretKeyError):
            Keys.derive("  ")

    def test_users_are_normalized(self):
        self.assertEqual(normalize_user("  Ana.Perez@LIVE.uleam.edu.ec "), "ana.perez@live.uleam.edu.ec")


class RateLimiterTests(unittest.TestCase):
    def test_blocks_after_the_allowed_failures_and_clears(self):
        limiter = RateLimiter(attempts=2, window=600)
        limiter.fail("ip:1")
        self.assertFalse(limiter.blocked("ip:1"))
        limiter.fail("ip:1")
        self.assertTrue(limiter.blocked("ip:1", "user:x"))
        self.assertFalse(limiter.blocked("ip:2"))
        limiter.clear("ip:1")
        self.assertFalse(limiter.blocked("ip:1"))


if __name__ == "__main__":
    unittest.main()
