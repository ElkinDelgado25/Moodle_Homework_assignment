"""Servidor MCP remoto (Streamable HTTP) con OAuth propio y una cuenta de Moodle por usuario.

Lo arranca `mcp-moodle serve --http`. Cada llamada a una herramienta trae un bearer: de él sale el usuario de Moodle
(el `sub` del token) y con él se resuelve su propia MoodleTools, con su configuración, su candado, sus cachés y su
Chromium. Nada se lee de credentials.env ni del entorno del servidor, salvo MOODLE_URL (la misma para todos).
"""

import asyncio
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources
from importlib.metadata import PackageNotFoundError, version as package_version
from pathlib import Path
from urllib.parse import urlsplit

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import ProtectedResourceMetadata
from mcp.types import Icon
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response

from .auth import login
from .config import Config
from .paths import protect_credentials
from .remote_auth import LoginFlow, MoodleOAuthProvider, RateLimiter
from .remote_files import FileLinks, content_disposition, media_type, resolve_download, start_cleanup
from .remote_pages import HEADERS, home_page
from .remote_store import RemoteStore, SecretKeyError, normalize_user, user_folder
from .server import MoodleServer, MoodleTools, create_server
from .session import moodle_page

logger = logging.getLogger("moodle_tasks.remote")

MCP_PATH = "/mcp"
LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]", "::1")


class RemoteConfigError(RuntimeError):
    """Falta o está mal una variable del modo remoto."""


def log_login_failure(page, username: str, data_dir: Path) -> None:
    """Deja constancia de la pantalla en la que se quedó el acceso, sin el usuario ni parámetros de la URL."""
    try:
        parts = urlsplit(page.url)
        text = page.locator("body").inner_text(timeout=3_000)[:600].replace(username, "<usuario>")
        logger.warning("Acceso fallido en %s%s | título=%r | texto=%r",
                       parts.netloc, parts.path, page.title(), " ".join(text.split()))
        folder = data_dir / "diagnostics"
        folder.mkdir(mode=0o700, exist_ok=True)
        page.screenshot(path=str(folder / "ultimo-acceso-fallido.png"), full_page=True, timeout=5_000)
    except Exception as error:  # el diagnóstico nunca debe tapar el error original
        logger.warning("No se pudo registrar el diagnóstico del acceso: %s", type(error).__name__)


@dataclass(frozen=True)
class RemoteSettings:
    moodle_url: str
    public_url: str
    secret: str
    data_dir: Path

    @classmethod
    def from_values(cls, values: Mapping[str, str | None]) -> "RemoteSettings":
        def need(name: str, hint: str) -> str:
            value = (values.get(name) or "").strip()
            if not value:
                raise RemoteConfigError(f"Falta {name}: {hint}")
            return value

        moodle_url = need("MOODLE_URL", "la dirección del Moodle de la universidad.").rstrip("/")
        public_url = need("MOODLE_PUBLIC_URL", "la URL pública del servidor, p. ej. https://mcp.ejemplo.com.").rstrip("/")
        parts = urlsplit(public_url)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.path or parts.query or parts.fragment:
            raise RemoteConfigError("MOODLE_PUBLIC_URL debe ser solo el origen, como https://mcp.ejemplo.com (sin ruta).")
        if parts.scheme == "http" and parts.hostname not in LOCAL_HOSTS:
            raise RemoteConfigError("MOODLE_PUBLIC_URL debe ser https salvo en localhost.")
        data_dir = Path(need("MOODLE_DATA_DIR", "la carpeta persistente del servidor (p. ej. /data).")).expanduser()
        secret = (values.get("MOODLE_SERVER_SECRET_KEY") or "").strip()
        if not secret:
            raise RemoteConfigError("Falta MOODLE_SERVER_SECRET_KEY: es el secreto con el que el servidor cifra las "
                                    "contraseñas y firma los formularios (python -c \"import secrets; "
                                    "print(secrets.token_urlsafe(48))\").")
        return cls(moodle_url, public_url, secret, data_dir)


class UserRegistry:
    """MoodleTools por usuario, creada la primera vez que ese usuario llama a una herramienta."""

    def __init__(self, store: RemoteStore, moodle_url: str, data_dir: Path, links: FileLinks | None = None):
        self.store = store
        self.links = links
        self.moodle_url = moodle_url
        self.data_dir = data_dir
        self._tools: dict[str, MoodleTools] = {}

    def user_root(self, user_id: str) -> Path:
        """Carpeta base del usuario: sus cookies de sesión y sus archivos (Moodle/, entregas/, workspaces/...)."""
        return self.data_dir / "users" / user_folder(user_id)

    def config_for(self, user_id: str) -> Config | None:
        account = self.store.get_user(user_id)
        if account is None:
            return None
        username, password = account
        return Config(self.moodle_url, username, password, True, session_dir=self.user_root(user_id) / "sessions")

    def tools_for(self, user_id: str) -> MoodleTools:
        tools = self._tools.get(user_id)
        if tools is None:
            config = self.config_for(user_id)
            if config is None:
                raise PermissionError("La cuenta de Moodle de esta sesión ya no está conectada. Vuelve a conectarla.")
            root = self.user_root(user_id)
            root.mkdir(parents=True, exist_ok=True, mode=0o700)
            files = self.links.for_user(user_folder(user_id), root) if self.links else None
            tools = self._tools[user_id] = MoodleTools(config=config, user_root=root, files=files)
        return tools

    def current(self) -> MoodleTools:
        """Herramientas del usuario del bearer de la petición en curso."""
        token = get_access_token()
        if token is None or not token.subject:
            raise PermissionError("Petición sin sesión: conecta tu cuenta de Moodle desde el conector.")
        return self.tools_for(token.subject)

    def forget(self, user_id: str) -> None:
        """Descarta la instancia (y su Chromium): la próxima llamada usa la cuenta guardada ahora."""
        tools = self._tools.pop(user_id, None)
        if tools is not None:
            tools.close()

    def close_all(self) -> None:
        for user_id in list(self._tools):
            self.forget(user_id)


class CurrentUserTools:
    """Se pasa a register(server, tools) en lugar de una MoodleTools: cada atributo sale del usuario de la llamada."""

    def __init__(self, registry: UserRegistry):
        self._registry = registry

    def __getattr__(self, name: str):
        return getattr(self._registry.current(), name)


@dataclass
class RemoteApp:
    app: Starlette
    server: MoodleServer
    store: RemoteStore
    registry: UserRegistry
    provider: MoodleOAuthProvider
    login: LoginFlow


def build_app(settings: RemoteSettings, host: str = "127.0.0.1", limiter: RateLimiter | None = None) -> RemoteApp:
    try:
        store = RemoteStore(settings.data_dir, settings.secret)
    except SecretKeyError as error:
        raise RemoteConfigError(str(error)) from None
    # Ni subidas ni descargas pueden tocar la base de datos ni los datos de otros usuarios.
    protect_credentials(settings.data_dir)
    links = FileLinks(settings.secret, settings.public_url)
    registry = UserRegistry(store, settings.moodle_url, settings.data_dir, links)
    resource_url = settings.public_url + MCP_PATH
    provider = MoodleOAuthProvider(store, settings.public_url, resource_url)

    def close() -> None:
        registry.close_all()
        store.close()

    server = create_server(
        tools=CurrentUserTools(registry), close=close, auth_server_provider=provider,
        # Ícono del conector (spec MCP 2025-11-25): claude.ai lo pide por URL absoluta.
        website_url=settings.public_url,
        icons=[Icon(src=f"{settings.public_url}/icon.png", mime_type="image/png", sizes=["512x512"]),
               Icon(src=f"{settings.public_url}/favicon.svg", mime_type="image/svg+xml", sizes=["any"])],
        auth=AuthSettings(
            issuer_url=settings.public_url, resource_server_url=resource_url,
            client_registration_options=ClientRegistrationOptions(enabled=True),
            revocation_options=RevocationOptions(enabled=True), validate_token_resource=False),
    )

    def verify(username: str, password: str) -> None:
        """Inicia sesión en Moodle desde cero con esas credenciales; MoodleAuthenticationError si las rechaza."""
        config = Config(settings.moodle_url, username, password, True,
                        session_dir=registry.user_root(normalize_user(username)) / "sessions")
        with moodle_page(config, fresh=True) as (_, page):
            try:
                login(page, config)
            except Exception:
                log_login_failure(page, username, settings.data_dir)
                raise

    flow = LoginFlow(provider, verify, on_login=lambda user_id: asyncio.to_thread(registry.forget, user_id), limiter=limiter)
    auth = server.settings.auth
    assert auth is not None and auth.resource_server_url is not None
    metadata = ProtectedResourceMetadata(resource=auth.resource_server_url, authorization_servers=[auth.issuer_url])

    @server.custom_route("/", methods=["GET"])
    async def home(_request: Request) -> Response:
        return HTMLResponse(home_page(), headers={**HEADERS, "Cache-Control": "public, max-age=3600"})

    @server.custom_route("/healthz", methods=["GET"])
    async def healthz(_request: Request) -> Response:
        return PlainTextResponse("ok", headers={"Cache-Control": "no-store"})

    @server.custom_route("/version", methods=["GET"])
    async def version(_request: Request) -> Response:
        # Commit desplegado (lo fija el Dockerfile con GIT_SHA) y versión del paquete, para verificar el despliegue.
        try:
            package = package_version("moodle-homework-assignment")
        except PackageNotFoundError:
            package = "desconocido"
        commit = os.environ.get("MOODLE_GIT_SHA", "").strip() or "desconocido"
        return JSONResponse({"commit": commit, "version": package or "desconocido"},
                            headers={"Cache-Control": "no-store"})

    def icon_route(path: str, filename: str, media_type: str) -> None:
        body = resources.files("moodle_tasks").joinpath("assets", filename).read_bytes()

        async def serve_icon(_request: Request) -> Response:
            return Response(body, media_type=media_type, headers={"Cache-Control": "public, max-age=86400"})

        server.custom_route(path, methods=["GET"])(serve_icon)

    for icon_path, icon_file, icon_type in (
            ("/favicon.ico", "favicon.ico", "image/x-icon"), ("/favicon.svg", "icon.svg", "image/svg+xml"),
            ("/icon.png", "icon.png", "image/png"), ("/apple-touch-icon.png", "apple-touch-icon.png", "image/png")):
        icon_route(icon_path, icon_file, icon_type)

    @server.custom_route("/files/{token}", methods=["GET"])
    async def download(request: Request) -> Response:
        # Sin bearer: el enlace firmado es la credencial (se abre en el navegador). Todo fallo es el mismo 404.
        path = await asyncio.to_thread(resolve_download, links, settings.data_dir, request.path_params["token"])
        if path is None:
            return PlainTextResponse("No encontrado", status_code=404, headers={"Cache-Control": "no-store"})
        return FileResponse(path, media_type=media_type(path.name), headers={
            "Content-Disposition": content_disposition(path.name), "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff"})

    @server.custom_route("/login", methods=["GET"])
    async def login_form(request: Request) -> Response:
        return await flow.get(request)

    @server.custom_route("/login", methods=["POST"])
    async def login_submit(request: Request) -> Response:
        return await flow.post(request)

    @server.custom_route("/.well-known/oauth-protected-resource", methods=["GET"])
    async def protected_resource(_request: Request) -> Response:
        # El SDK solo publica la ruta con el sufijo /mcp; algunos clientes piden primero la de la raíz.
        return JSONResponse(metadata.model_dump(mode="json", exclude_none=True),
                            headers={"Access-Control-Allow-Origin": "*"})

    # Sin sesiones en el servidor: cada petición HTTP se autentica por sí sola con su bearer, así un reinicio o un
    # despliegue nuevo no deja a nadie con "sesión no encontrada" y el usuario de la llamada es siempre el del token.
    app = server.streamable_http_app(stateless_http=True, host=host)
    return RemoteApp(app, server, store, registry, provider, flow)


def serve_http(values: Mapping[str, str | None], host: str, port: int) -> None:
    import uvicorn

    settings = RemoteSettings.from_values(values)
    remote = build_app(settings, host)
    logger.info("Moodle MCP remoto en %s (MCP: %s%s)", settings.public_url, settings.public_url, MCP_PATH)
    # Limpieza de borradores y archivos con más de 7 días para no llenar el disco.
    stop_cleanup = start_cleanup(settings.data_dir)
    try:
        uvicorn.run(remote.app, host=host, port=port, log_level="info")
    finally:
        stop_cleanup()
