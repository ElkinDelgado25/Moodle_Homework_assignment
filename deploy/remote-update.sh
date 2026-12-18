#!/usr/bin/env bash
# Actualiza moodle-mcp en la propia EC2 a un commit de GitHub. Lo ejecuta AWS SSM como root
# (workflow deploy-ec2.yml); también sirve a mano:  sudo bash remote-update.sh <owner/repo> <sha40>
# El primer despliegue (que crea deploy/.env) debe hacerse con deploy/deploy.sh.
set -euo pipefail

REPO="${1:-}"
SHA="${2:-}"
REMOTE_DIR="${REMOTE_DIR:-/opt/moodle-mcp}"
OWNER_USER="${OWNER_USER:-ubuntu}"

if [[ ! "$REPO" =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]]; then
  echo "Uso: $0 <propietario/repositorio> <sha de 40 hex>" >&2
  exit 2
fi
if [[ ! "$SHA" =~ ^[0-9a-f]{40}$ ]]; then
  echo "SHA invalido: debe tener 40 caracteres hexadecimales en minuscula." >&2
  exit 2
fi
for cmd in curl tar rsync docker; do
  command -v "$cmd" >/dev/null || { echo "Falta el comando requerido: $cmd" >&2; exit 1; }
done

# El .env del servidor (con MOODLE_SERVER_SECRET_KEY) nunca se crea ni se toca aqui.
if [ ! -f "$REMOTE_DIR/deploy/.env" ]; then
  echo "No existe $REMOTE_DIR/deploy/.env: el primer despliegue debe hacerse con deploy/deploy.sh." >&2
  exit 1
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "==> Descargando $REPO@${SHA:0:12}"
curl -fsSL --retry 3 --max-time 120 -o "$TMP/src.tar.gz" "https://codeload.github.com/$REPO/tar.gz/$SHA"
mkdir "$TMP/src"
tar -xzf "$TMP/src.tar.gz" -C "$TMP/src" --strip-components=1
[ -f "$TMP/src/Dockerfile" ] && [ -f "$TMP/src/deploy/docker-compose.yml" ] \
  || { echo "El archivo descargado no parece este proyecto (faltan Dockerfile o docker-compose.yml)." >&2; exit 1; }

echo "==> Sincronizando codigo en $REMOTE_DIR"
# Mantener alineado con deploy/deploy.sh y .dockerignore. deploy/.env se excluye: no se pisa ni se borra.
rsync -a --delete \
  --exclude '.git/' --exclude '.github/' --exclude '.venv/' --exclude '.env' --exclude '.env.*' \
  --exclude '.aws/' --exclude '.agents/' --exclude '.codex/' --exclude '.cursor/' --exclude '.vscode/' \
  --exclude '.pytest_cache/' --exclude '.ruff_cache/' --exclude '__pycache__/' --exclude '*.py[cod]' \
  --exclude 'dist/' --exclude 'build/' --exclude '*.egg-info/' --exclude 'node_modules/' \
  --exclude '/output/' --exclude '/private/' --exclude '.moodle-*' --exclude 'playwright/.auth/' \
  --exclude 'credentials*.env' --exclude 'document_profile*.json' \
  --exclude '/*.docx' --exclude '/*.pdf' --exclude '/*.log' \
  --exclude '/tests/' --exclude '/docs/' --exclude '/examples/' --exclude '/scripts/' \
  --exclude 'deploy/aws/' --exclude 'deploy/.env' \
  "$TMP/src/" "$REMOTE_DIR/"
chown -R "$OWNER_USER:$OWNER_USER" "$REMOTE_DIR"

[ -f "$REMOTE_DIR/deploy/.env" ] || { echo "deploy/.env desaparecio tras sincronizar; abortando." >&2; exit 1; }

echo "==> Construyendo y levantando contenedores (commit $SHA)"
cd "$REMOTE_DIR/deploy"
GIT_SHA="$SHA" docker compose up -d --build

echo "==> Esperando a que el contenedor app este healthy (maximo 3 min)"
CID="$(docker compose ps -q app)"
[ -n "$CID" ] || { echo "No se encontro el contenedor app." >&2; exit 1; }
estado=""
for _ in $(seq 1 36); do
  estado="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$CID")"
  [ "$estado" = "healthy" ] && break
  sleep 5
done
if [ "$estado" != "healthy" ]; then
  echo "El contenedor app no quedo healthy (estado: $estado). Ultimos logs:" >&2
  docker compose logs --tail=60 app >&2 || true
  exit 1
fi

echo "==> Comprobando el commit en ejecucion"
RESP="$(docker compose exec -T app curl -fsS --max-time 10 localhost:8000/version)"
ACTUAL="$(printf '%s' "$RESP" | sed -n 's/.*"commit" *: *"\([^"]*\)".*/\1/p')"
if [ "$ACTUAL" != "$SHA" ]; then
  echo "El commit en ejecucion (${ACTUAL:-ninguno}) no coincide con el esperado ($SHA)." >&2
  exit 1
fi

docker image prune -f >/dev/null
echo "Listo: moodle-mcp ejecuta el commit $SHA"
