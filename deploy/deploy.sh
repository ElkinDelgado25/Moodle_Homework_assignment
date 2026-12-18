#!/usr/bin/env bash
# Despliega moodle-mcp en la EC2 creada con Terraform (deploy/aws).
# Uso: deploy/deploy.sh            (opcional: MOODLE_URL=... SSH_KEY=... deploy/deploy.sh)
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TF_DIR="$RAIZ/deploy/aws"
DOCKERFILE="$RAIZ/Dockerfile"
UV_LOCK="$RAIZ/uv.lock"
SSH_KEY="${SSH_KEY:-$HOME/.ssh/moodle-mcp}"
SSH_USER="${SSH_USER:-ubuntu}"
MOODLE_URL="${MOODLE_URL:-https://aulavirtualmoodle.uleam.edu.ec/}"
REMOTE_DIR="${REMOTE_DIR:-/opt/moodle-mcp}"

for cmd in terraform ssh rsync curl; do
  command -v "$cmd" >/dev/null || { echo "Falta el comando requerido: $cmd" >&2; exit 1; }
done

tf_out() { terraform -chdir="$TF_DIR" output -raw "$1"; }
IP="$(tf_out public_ip)"
HOST="$(tf_out public_host)"
MCP_URL="$(tf_out mcp_url)"

SSH_OPTS=(-i "$SSH_KEY" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=15)
SSH=(ssh "${SSH_OPTS[@]}" "${SSH_USER}@$IP")

echo "==> Servidor: $IP ($HOST)"

echo "==> Esperando SSH y cloud-init (instala Docker; puede tardar unos minutos)"
for i in $(seq 1 30); do
  "${SSH[@]}" true 2>/dev/null && break
  [ "$i" -eq 30 ] && { echo "No se pudo conectar por SSH a $IP" >&2; exit 1; }
  sleep 10
done
"${SSH[@]}" 'sudo cloud-init status --wait' || true
"${SSH[@]}" 'docker compose version >/dev/null' \
  || { echo "Docker no quedo instalado; revisa /var/log/cloud-init-output.log en el servidor" >&2; exit 1; }

# La imagen base de Playwright (Dockerfile) debe ser la misma version que la libreria de uv.lock.
echo "==> Comprobando version de Playwright (Dockerfile y uv.lock)"
PW_DOCKER="$(sed -n 's/^ARG PLAYWRIGHT_VERSION=//p' "$DOCKERFILE" | head -n 1)"
PW_LOCK="$(awk '/^name = "playwright"$/ {getline; if ($0 ~ /^version = /) {gsub(/^version = "|"$/, ""); print; exit}}' "$UV_LOCK")"
if [ -z "$PW_DOCKER" ] || [ -z "$PW_LOCK" ]; then
  echo "No se pudo leer la version de Playwright de Dockerfile o de uv.lock" >&2
  exit 1
fi
if [ "$PW_DOCKER" != "$PW_LOCK" ]; then
  echo "La version de Playwright del Dockerfile ($PW_DOCKER) no coincide con uv.lock ($PW_LOCK): actualiza ARG PLAYWRIGHT_VERSION" >&2
  exit 1
fi
echo "Playwright $PW_LOCK: Dockerfile y uv.lock coinciden."

echo "==> Sincronizando codigo"
# Mantener alineado con .dockerignore. El .env del servidor y deploy/aws no se tocan ni se envian.
rsync -az --delete \
  -e "ssh ${SSH_OPTS[*]}" \
  --exclude '.git/' --exclude '.github/' --exclude '.venv/' --exclude '.env' --exclude '.env.*' \
  --exclude '.aws/' --exclude '.agents/' --exclude '.codex/' --exclude '.cursor/' --exclude '.vscode/' \
  --exclude '.pytest_cache/' --exclude '.ruff_cache/' --exclude '__pycache__/' --exclude '*.py[cod]' \
  --exclude 'dist/' --exclude 'build/' --exclude '*.egg-info/' --exclude 'node_modules/' \
  --exclude '/output/' --exclude '/private/' --exclude '.moodle-*' --exclude 'playwright/.auth/' \
  --exclude 'credentials*.env' --exclude 'document_profile*.json' \
  --exclude '/*.docx' --exclude '/*.pdf' --exclude '/*.log' \
  --exclude '/tests/' --exclude '/docs/' --exclude '/examples/' --exclude '/scripts/' \
  --exclude 'deploy/aws/' --exclude 'deploy/.env' \
  "$RAIZ/" "${SSH_USER}@$IP:$REMOTE_DIR/"

echo "==> Preparando deploy/.env (solo la primera vez)"
"${SSH[@]}" bash -s -- "$HOST" "$MOODLE_URL" "$REMOTE_DIR" <<'REMOTO'
set -euo pipefail
host="$1"; moodle_url="$2"; dir="$3"
envfile="$dir/deploy/.env"
if [ -f "$envfile" ]; then
  echo "deploy/.env ya existe: se conserva (incluida MOODLE_SERVER_SECRET_KEY)."
  exit 0
fi
umask 077
{
  echo "PUBLIC_HOST=$host"
  echo "MOODLE_PUBLIC_URL=https://$host"
  echo "MOODLE_URL=$moodle_url"
  echo "MOODLE_SERVER_SECRET_KEY=$(openssl rand -hex 32)"
  echo "MOODLE_DATA_DIR=/data"
} > "$envfile"
echo "deploy/.env creado con un secreto nuevo."
REMOTO

# Commit que se despliega; con cambios sin commitear se marca -dirty. Se expone en GET /version.
GIT_SHA="$(git -C "$RAIZ" rev-parse HEAD)"
if [ -n "$(git -C "$RAIZ" status --porcelain)" ]; then GIT_SHA="$GIT_SHA-dirty"; fi

echo "==> Construyendo y levantando contenedores (commit $GIT_SHA)"
"${SSH[@]}" "cd $REMOTE_DIR/deploy && GIT_SHA=$GIT_SHA docker compose up -d --build"

echo "==> Esperando https://$HOST/healthz (el primer certificado tarda unos segundos)"
ok=0
for i in $(seq 1 30); do
  if curl -fsS --max-time 10 --resolve "$HOST:443:$IP" "https://$HOST/healthz" >/dev/null 2>&1; then ok=1; break; fi
  sleep 10
done
if [ "$ok" -ne 1 ]; then
  echo "El servicio no respondio. Revisa: ssh -i $SSH_KEY ${SSH_USER}@$IP 'cd $REMOTE_DIR/deploy && docker compose logs --tail=100'" >&2
  exit 1
fi

DESPLEGADO="$(curl -fsS --max-time 10 --resolve "$HOST:443:$IP" "https://$HOST/version" 2>/dev/null \
  | sed -n 's/.*"commit" *: *"\([^"]*\)".*/\1/p' || true)"
echo "Commit desplegado: ${DESPLEGADO:-no disponible}"
if [ "$DESPLEGADO" != "$GIT_SHA" ]; then
  echo "AVISO: el commit desplegado (${DESPLEGADO:-ninguno}) no coincide con el esperado ($GIT_SHA)." >&2
fi

echo
echo "Listo. URL del conector para claude.ai (Ajustes > Conectores > Anadir conector personalizado):"
echo "  $MCP_URL"
