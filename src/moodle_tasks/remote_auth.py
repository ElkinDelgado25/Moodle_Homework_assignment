"""OAuth del modo remoto: el servidor es su propio servidor de autorización y el "inicio de sesión" es el de Moodle.

claude.ai se registra con Dynamic Client Registration y abre /authorize; aquí /authorize no emite nada: guarda la
petición y manda al usuario a /login, donde escribe su usuario y contraseña de Moodle. Solo si Moodle los acepta se
guardan cifrados y se emite el código de autorización, ligado a ese usuario (su identidad es el `sub` de los tokens).
"""

import asyncio
import logging
import secrets
import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.requests import Request
from starlette.responses import HTMLResponse, Response

from .errors import MoodleAuthenticationError
from .remote_pages import HEADERS, login_page, message_page, success_page
from .remote_store import CODE_SECONDS, RemoteStore, hash_secret, new_secret, normalize_user

logger = logging.getLogger("moodle_tasks.remote")

LOGIN_ATTEMPTS = 5            # fallos permitidos por IP y por usuario...
LOGIN_WINDOW_SECONDS = 600    # ...en esta ventana
MAX_FIELD = 320               # un correo no pasa de 254; un tope evita cuerpos absurdos
CSRF_COOKIE = "moodle_login_csrf"
GENERIC_FAILURE = "No se pudo comprobar tu cuenta con Moodle. Inténtalo de nuevo en unos minutos."
BAD_CREDENTIALS = "Moodle no aceptó el usuario o la contraseña."
TOO_MANY = "Demasiados intentos fallidos. Espera unos 10 minutos antes de volver a intentarlo."

# verify(usuario, contraseña) lanza MoodleAuthenticationError si Moodle rechaza la cuenta y cualquier otra excepción
# si no pudo comprobarla. on_login(user_id) avisa de que la cuenta cambió (p. ej. contraseña nueva).
Verifier = Callable[[str, str], None]


class RateLimiter:
    """Fallos recientes por clave (IP o usuario) en una ventana deslizante, en memoria."""

    def __init__(self, attempts: int = LOGIN_ATTEMPTS, window: float = LOGIN_WINDOW_SECONDS):
        self.attempts, self.window = attempts, window
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _recent(self, key: str) -> deque[float]:
        failures = self._failures[key]
        limit = time.monotonic() - self.window
        while failures and failures[0] < limit:
            failures.popleft()
        if not failures:
            self._failures.pop(key, None)
            return deque()
        return failures

    def blocked(self, *keys: str) -> bool:
        return any(len(self._recent(key)) >= self.attempts for key in keys)

    def fail(self, *keys: str) -> None:
        for key in keys:
            self._failures[key].append(time.monotonic())
        if len(self._failures) > 10_000:  # un atacante con muchas claves no llena la memoria
            for key in list(self._failures):
                self._recent(key)

    def clear(self, key: str) -> None:
        self._failures.pop(key, None)


class MoodleOAuthProvider:
    """Implementa OAuthAuthorizationServerProvider del SDK sobre RemoteStore."""

    def __init__(self, store: RemoteStore, public_url: str, resource_url: str):
        self.store = store
        self.public_url = public_url.rstrip("/")
        self.resource_url = resource_url

    # ------------------------------------------------------------- clientes

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        info = self.store.get_client(client_id)
        return OAuthClientInformationFull.model_validate(info) if info else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        if not client_info.client_id or not self.store.save_client(client_info.client_id,
                                                                    client_info.model_dump(mode="json")):
            raise RegistrationError("invalid_client_metadata", "No se aceptan más registros de clientes.")

    # ------------------------------------------------------------- autorización

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        # El SDK ya comprobó que redirect_uri es uno de los registrados; aquí solo se guarda hasta que el usuario entre.
        identifier = self.store.save_request({
            "client_id": client.client_id, "redirect_uri": str(params.redirect_uri),
            "redirect_uri_provided_explicitly": params.redirect_uri_provided_explicitly,
            "code_challenge": params.code_challenge, "state": params.state, "scopes": params.scopes or [],
            "resource": params.resource,
        })
        return f"{self.public_url}/login?request={identifier}"

    def issue_code(self, request: dict[str, Any], user_id: str) -> str:
        code = new_secret(32)
        self.store.save_code(code, {
            "code": code, "scopes": request["scopes"], "expires_at": time.time() + CODE_SECONDS,
            "client_id": request["client_id"], "code_challenge": request["code_challenge"],
            "redirect_uri": request["redirect_uri"],
            "redirect_uri_provided_explicitly": request["redirect_uri_provided_explicitly"],
            "resource": request.get("resource"), "subject": user_id,
        })
        return code

    async def load_authorization_code(self, client: OAuthClientInformationFull,
                                      authorization_code: str) -> AuthorizationCode | None:
        data = self.store.get_code(authorization_code)
        if data is None or data["client_id"] != client.client_id:
            return None
        return AuthorizationCode.model_validate({**data, "code": authorization_code})

    def _tokens(self, client_id: str, subject: str, scopes: list[str], resource: str | None,
                family: str | None = None) -> OAuthToken:
        issued = self.store.issue_tokens(client_id=client_id, subject=subject, scopes=scopes,
                                         resource=resource or self.resource_url, family=family)
        return OAuthToken(access_token=issued["access"], refresh_token=issued["refresh"],
                          expires_in=issued["expires_in"], scope=" ".join(scopes) or None)

    async def exchange_authorization_code(self, client: OAuthClientInformationFull,
                                          authorization_code: AuthorizationCode) -> OAuthToken:
        # Un código sirve una vez: quien lo borra primero es el único que recibe tokens.
        if not self.store.delete_code(authorization_code.code):
            raise TokenError("invalid_grant", "El código de autorización ya se usó o venció.")
        subject = authorization_code.subject or ""
        if self.store.get_user(subject) is None:
            raise TokenError("invalid_grant", "La cuenta de este código ya no existe.")
        return self._tokens(client.client_id or "", subject, authorization_code.scopes, authorization_code.resource)

    # ------------------------------------------------------------- tokens

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        row = self.store.get_token(refresh_token, "refresh")
        if row is None or row["client_id"] != client.client_id:
            return None
        return RefreshToken(token=refresh_token, client_id=row["client_id"], scopes=row["scopes"],
                            expires_at=int(row["expires_at"]), resource=row["resource"], subject=row["subject"])

    async def exchange_refresh_token(self, client: OAuthClientInformationFull, refresh_token: RefreshToken,
                                     scopes: list[str]) -> OAuthToken:
        row = self.store.get_token(refresh_token.token, "refresh")
        if row is None or self.store.get_user(row["subject"]) is None:
            raise TokenError("invalid_grant", "El token de actualización ya no es válido.")
        if scopes and not set(scopes) <= set(row["scopes"]):
            raise TokenError("invalid_scope", "No se pueden pedir más permisos de los concedidos.")
        # Rotación: el par anterior deja de servir.
        self.store.revoke_family(row["family"])
        return self._tokens(row["client_id"], row["subject"], scopes or row["scopes"], row["resource"], row["family"])

    async def load_access_token(self, token: str) -> AccessToken | None:
        row = self.store.get_token(token, "access")
        if row is None or self.store.get_user(row["subject"]) is None:
            return None
        return AccessToken(token=token, client_id=row["client_id"], scopes=row["scopes"],
                           expires_at=int(row["expires_at"]), resource=row["resource"], subject=row["subject"])

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        for kind in ("access", "refresh"):
            row = self.store.get_token(token.token, kind)
            if row is not None:
                self.store.revoke_family(row["family"])
                return


def client_ip(request: Request) -> str:
    """IP del cliente: tras Caddy, la última entrada de X-Forwarded-For es la que añadió el proxy."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[-1].strip() or "desconocida"
    return request.client.host if request.client else "desconocida"


class LoginFlow:
    """GET y POST de /login: formulario, validación contra Moodle y emisión del código."""

    def __init__(self, provider: MoodleOAuthProvider, verify: Verifier,
                 on_login: Callable[[str], Awaitable[None] | None] | None = None,
                 limiter: RateLimiter | None = None, concurrency: int = 3):
        self.provider = provider
        self.store = provider.store
        self.verify = verify
        self.on_login = on_login
        self.limiter = limiter or RateLimiter()
        # Cada comprobación abre un Chromium: pocas a la vez para que una ráfaga no agote la memoria.
        self._slots = asyncio.Semaphore(concurrency)
        self._secure = provider.public_url.startswith("https://")

    def _csrf(self) -> tuple[str, str]:
        """(nonce para la cookie, campo firmado para el formulario)."""
        nonce = secrets.token_urlsafe(24)
        return nonce, f"{nonce}.{self.store.keys.sign('csrf:' + nonce)}"

    def _csrf_valid(self, request: Request, field: str) -> bool:
        nonce, _, signature = field.partition(".")
        cookie = request.cookies.get(CSRF_COOKIE, "")
        return bool(nonce) and secrets.compare_digest(cookie, nonce) and self.store.keys.verify("csrf:" + nonce, signature)

    def _html(self, body: str, status: int = 200, csrf_nonce: str | None = None) -> Response:
        response = HTMLResponse(body, status_code=status, headers=HEADERS)
        if csrf_nonce:
            response.set_cookie(CSRF_COOKIE, csrf_nonce, max_age=900, path="/login", httponly=True,
                                samesite="lax", secure=self._secure)
        return response

    def _expired(self) -> Response:
        return self._html(message_page("Solicitud vencida", "Vuelve a Claude y empieza la conexión de nuevo."), 400)

    async def get(self, request: Request) -> Response:
        identifier = request.query_params.get("request", "")
        if self.store.get_request(identifier) is None:
            return self._expired()
        nonce, field = self._csrf()
        return self._html(login_page(identifier, field), csrf_nonce=nonce)

    async def post(self, request: Request) -> Response:
        form = await request.form()
        identifier, field = str(form.get("request", "")), str(form.get("csrf", ""))
        username, password = str(form.get("username", "")).strip(), str(form.get("password", ""))
        pending = self.store.get_request(identifier)
        if pending is None:
            return self._expired()
        if not self._csrf_valid(request, field):
            return self._html(message_page("Formulario vencido", "Recarga la página e inténtalo de nuevo."), 400)

        def again(message: str, status: int = 200) -> Response:
            nonce, new_field = self._csrf()
            return self._html(login_page(identifier, new_field, message, username[:MAX_FIELD]), status, nonce)

        user_id = normalize_user(username)
        if not username or not password or len(username) > MAX_FIELD or len(password) > 1024:
            return again("Escribe tu usuario y tu contraseña.")
        ip_key, user_key = f"ip:{client_ip(request)}", f"user:{user_id}"
        if self.limiter.blocked(ip_key, user_key):
            return again(TOO_MANY, 429)

        try:
            async with self._slots:
                await asyncio.to_thread(self.verify, username, password)
        except MoodleAuthenticationError:
            self.limiter.fail(ip_key, user_key)
            return again(BAD_CREDENTIALS)
        except Exception as error:
            # Sin el mensaje de la excepción: podría arrastrar la URL o datos de la cuenta.
            logger.warning("No se pudo comprobar un inicio de sesión: %s", type(error).__name__)
            return again(GENERIC_FAILURE, 502)

        self.limiter.clear(user_key)
        user_id = self.store.save_user(username, password)
        if self.on_login is not None:
            result = self.on_login(user_id)
            if result is not None:
                await result
        # La petición se consume: recargar el POST no emite otro código.
        self.store.delete_request(identifier)
        code = self.provider.issue_code(pending, user_id)
        target = construct_redirect_uri(pending["redirect_uri"], code=code, state=pending.get("state"))
        logger.info("Cuenta conectada: usuario=%s cliente=%s", hash_secret(user_id)[:8], urlsplit(pending["redirect_uri"]).netloc)
        return self._html(success_page(username, target))
