# Imagen del servidor MCP de Moodle (modo HTTP) para desplegar en EC2.
#
# Base: la imagen oficial de Playwright (Ubuntu 24.04 "noble"). Trae Chromium y todas sus
# librerias del sistema ya instaladas, y su etiqueta (v1.66.0) fija la revision de Chromium que
# espera la libreria Python playwright==1.66.0 de uv.lock. Si se actualiza playwright en uv.lock,
# hay que subir tambien esta etiqueta (ARG PLAYWRIGHT_VERSION); un desajuste hace que el navegador
# no se encuentre. Es mas pesada que python-slim + "playwright install --with-deps", pero evita
# descargar Chromium en cada build y garantiza la combinacion probada.
ARG PLAYWRIGHT_VERSION=1.66.0
FROM mcr.microsoft.com/playwright/python:v${PLAYWRIGHT_VERSION}-noble

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:${PATH}" \
    MOODLE_DATA_DIR=/data

# Fuentes para el PDF (el generador usa fc-match) y curl para el HEALTHCHECK.
# Para usar LibreOffice como motor PDF en lugar del integrado, anade al apt-get:
#   libreoffice-writer-nogui   (unos 400 MB mas de imagen)
RUN apt-get update \
    && apt-get install -y --no-install-recommends fontconfig fonts-liberation curl ca-certificates \
    && fc-cache -f \
    && rm -rf /var/lib/apt/lists/*

# uv (binario estatico copiado de la imagen oficial).
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

# Capa de dependencias: solo cambia si cambian pyproject.toml o uv.lock.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project

# Codigo de la aplicacion e instalacion del proyecto.
COPY src ./src
RUN uv sync --locked --no-dev

# Usuario sin privilegios (la imagen de Playwright ya trae "pwuser", uid 1000) y volumen de datos.
RUN mkdir -p /data && chown -R pwuser:pwuser /data /app
USER pwuser

# Commit desplegado, expuesto en GET /version. Va al final para no invalidar la cache de capas en cada commit.
ARG GIT_SHA=desconocido
ENV MOODLE_GIT_SHA=$GIT_SHA

VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/healthz || exit 1

# Sandbox de Chromium: Playwright lo lanza con --no-sandbox por defecto (chromium_sandbox=False), porque
# el sandbox de Chromium necesita user namespaces, que el seccomp por defecto de Docker bloquea. El
# aislamiento lo da el contenedor (usuario no root, no-new-privileges, limites de recursos).
CMD ["mcp-moodle", "serve", "--http", "--host", "0.0.0.0", "--port", "8000"]
