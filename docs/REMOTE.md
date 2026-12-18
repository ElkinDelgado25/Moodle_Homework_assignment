# Servidor MCP remoto (VPS + conector personalizado de claude.ai)

`mcp-moodle serve --http` publica las mismas herramientas por **Streamable HTTP** con un OAuth propio: cada persona
escribe su usuario y contraseña de Moodle una vez y obtiene su propia sesión, separada de las demás. Sin `--http`,
`serve` sigue siendo el servidor local por stdio de siempre.

## Arquitectura

```
claude.ai --HTTPS--> Caddy (TLS) --HTTP--> mcp-moodle serve --http (uvicorn, :8000)
                                             |-- /mcp            herramientas MCP (exige bearer)
                                             |-- /register /authorize /token /revoke   OAuth (SDK de mcp)
                                             |-- /login          formulario de usuario y contraseña de Moodle
                                             |-- /healthz        200 "ok" sin autenticación
                                             |-- /version        JSON {"commit", "version"} sin autenticación
                                             `-- /.well-known/oauth-authorization-server
                                                 /.well-known/oauth-protected-resource[/mcp]
```

- **Autenticación** (`remote_auth.py`): el servidor es su propio servidor de autorización. claude.ai se registra
  (Dynamic Client Registration), abre `/authorize` (PKCE S256) y el servidor lo manda a `/login`. Allí el usuario
  escribe sus datos; se validan iniciando sesión de verdad en Moodle (clásico o Microsoft 365, con la misma lógica de
  `auth.py`, en un hilo). Solo si Moodle los acepta se guardan y se emite el código, ligado a ese usuario.
  Tras el acceso se muestra "Conectado como ..." con un botón y redirección automática a claude.ai.
- **Identidad**: el `sub` del token es el usuario de Moodle normalizado (sin espacios laterales y en minúsculas).
- **Almacén** (`remote_store.py`): un SQLite en `MOODLE_DATA_DIR/remote.sqlite3` (0600) con clientes OAuth, peticiones
  pendientes, códigos (5 min, un solo uso), access tokens (1 h), refresh tokens (30 días, con rotación) y cuentas.
  Códigos y tokens se guardan solo como hash SHA-256. La contraseña de Moodle se guarda cifrada con Fernet; la clave se
  deriva (HKDF-SHA256) de `MOODLE_SERVER_SECRET_KEY`, que nunca se escribe en el disco. Los tokens sobreviven a reinicios.
- **Sesiones por usuario** (`remote.py`): cada llamada resuelve la `MoodleTools` del usuario del bearer
  (`UserRegistry`, creada al primer uso). Cada una tiene su `Config` inyectada (no se lee `credentials.env` ni el
  entorno), su candado, sus cachés, su `BrowserThread` con su Chromium (se cierra tras 10 min sin uso) y su carpeta
  `MOODLE_DATA_DIR/users/<sha256(usuario)[:32]>/` (`tools.user_root`; las cookies de Moodle van en `sessions/`).
  El modo es *stateless*: cada petición HTTP se autentica sola, así un reinicio no deja sesiones MCP colgadas.
- **Seguridad del formulario**: token CSRF firmado más cookie (doble envío), cabeceras sin caché y CSP estricta, y
  límite de 5 fallos por IP y por usuario cada 10 minutos (en memoria; devuelve 429).

## Variables de entorno

| Variable | Obligatoria | Descripción |
|---|---|---|
| `MOODLE_URL` | sí | Moodle de la universidad (igual para todos los usuarios). |
| `MOODLE_PUBLIC_URL` | sí | Origen público, p. ej. `https://3-85-1-2.sslip.io`. Es el *issuer* OAuth y el *resource server* (`<url>/mcp`). `https` salvo `localhost`. |
| `MOODLE_SERVER_SECRET_KEY` | sí | Secreto para cifrar contraseñas y firmar formularios. Si falta, el servidor no arranca. Genera uno con `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Si lo cambias, las cuentas guardadas dejan de poder descifrarse y cada usuario debe volver a conectar. |
| `MOODLE_DATA_DIR` | sí | Carpeta persistente (p. ej. `/data`): base de datos y carpetas por usuario. |

Argumentos: `--host` (por defecto `127.0.0.1`; en la VPS `0.0.0.0`) y `--port` (por defecto `8000`).

## Probarlo en local

```bash
export MOODLE_URL=https://moodle.universidad.edu
export MOODLE_PUBLIC_URL=http://localhost:8000
export MOODLE_SERVER_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
export MOODLE_DATA_DIR=$PWD/.remote-data
uv run mcp-moodle serve --http --port 8000

curl localhost:8000/healthz
curl localhost:8000/.well-known/oauth-authorization-server
```

Para probar el conector real hace falta una URL HTTPS pública (en la VPS, Caddy con `sslip.io`). En claude.ai:
Ajustes, Conectores, añadir conector personalizado, URL `https://<tu-dominio>/mcp`.

## Limitaciones conocidas

- **Archivos**: las herramientas que leen o escriben archivos (anexos, entregables, subidas) siguen usando las rutas
  locales del servidor. El aislamiento de esas rutas y los enlaces de descarga por usuario es trabajo pendiente; hasta
  entonces `MOODLE_DATA_DIR` está protegido contra subidas y lecturas, pero las carpetas de trabajo aún no son por usuario.
- **Memoria**: cada usuario activo puede tener su Chromium abierto (100 a 200 MB) hasta 10 minutos tras su última
  llamada. No hay tope global de usuarios simultáneos.
- **Límite de intentos en memoria**: se reinicia con el servidor, y detrás de un proxy usa la última entrada de
  `X-Forwarded-For` (la que añade Caddy); no publiques el puerto 8000 directamente a Internet.
- **Contraseña reversible**: hace falta guardarla (cifrada) para reiniciar la sesión de Moodle cuando caduca. Quien
  controle el servidor y `MOODLE_SERVER_SECRET_KEY` puede leerlas. Las cookies de Moodle de cada usuario quedan en
  `users/<hash>/sessions/` con permisos 0600 (sin cifrar).
- **Registro de clientes abierto**: el registro dinámico es público por diseño de MCP; se limita a 5000 clientes.
- **Sin recuperación**: cambiar la contraseña de Moodle exige volver a conectar el conector (el servidor la valida al
  iniciar sesión y la guarda de nuevo).
- **SDK**: `/revoke` exige el campo `client_secret` aunque sea vacío (comportamiento del SDK de mcp).
