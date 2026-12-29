# One image with the API and the built frontend. FastAPI serves both on port 8000: the API
# under /api, the Withings page under /withings, the frontend on every other path.
#
# The build context is this repository with the matching kishin-frontend checkout in
# `frontend-src/` (the release workflow puts it there; scripts/build_image.sh in the umbrella
# repository does the same locally). Every base image is pinned by digest; Dependabot moves
# the digests.

# --- the frontend ---------------------------------------------------------
FROM node:26-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS frontend
WORKDIR /src
# --ignore-scripts: no install script of any dependency runs during the build.
COPY frontend-src/package.json frontend-src/package-lock.json ./
RUN npm ci --ignore-scripts
COPY frontend-src/ ./
# The page and the API share an origin, so the API's address is a path. A variable in the
# environment wins over a `.env` file, and .dockerignore keeps `.env` out of the context.
# No VITE_DEFAULT_CENTER_*: the build's map centre is Paris, and the app asks the server's
# DEFAULT_CENTER_LAT/LON from /api/config after login.
ENV VITE_API_BASE=/api
RUN npm run build

# --- uv ---------------------------------------------------------------------
# A stage of its own so that Dependabot sees the image and moves its version and digest.
FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

# --- the API's dependencies ----------------------------------------------
FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a AS build

COPY --from=uv /uv /usr/local/bin/uv

# The image's own Python, never one uv downloads. copy: the packages are files in .venv, not
# links into uv's cache, which the next stage does not have.
ENV UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1

WORKDIR /app

# Dependencies first, in a layer that is only invalidated when pyproject.toml or uv.lock
# change. --no-install-project skips the kishin_trails package, whose source is not copied yet.
# --locked fails if uv.lock does not match pyproject.toml. uv puts no pip in the environment.
# Every package comes as a wheel: there is no compiler here.
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-dev --no-install-project

COPY kishin_trails/ ./kishin_trails/

# Install the kishin_trails package itself (omitted by --no-install-project above).
RUN uv sync --locked --no-dev

# --- what runs --------------------------------------------------------------
FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a

LABEL org.opencontainers.image.title="Kishin Trails" \
      org.opencontainers.image.source="https://github.com/KishinTrails/kishin-api" \
      org.opencontainers.image.licenses="PolyForm-Noncommercial-1.0.0"

# Debian security fixes published after the base image was built. pip is removed: nothing
# runs it, and it carries its own copies of urllib3, msgpack and setuptools. The last step
# removes every setuid and setgid bit, which nothing here needs.
RUN apt-get update && apt-get upgrade -y \
    && rm -rf /var/lib/apt/lists/* \
    && pip uninstall -y pip \
    && groupadd -g 1001 appuser \
    && useradd --create-home appuser -u 1001 -g 1001 \
    && find / -xdev -type f \( -perm -4000 -o -perm -2000 \) -exec chmod a-s {} +

# Owned by root and read-only to the process: it cannot rewrite its own code or the pages.
# The virtual environment's interpreter links to /usr/local/bin/python3.15, which both
# stages have, and its scripts name /app/.venv/bin/python, so it works from the same path.
WORKDIR /app
COPY --from=build /app/.venv ./.venv
COPY --from=build /app/kishin_trails ./kishin_trails
COPY --from=frontend /src/dist ./frontend

# /app/cache holds the Overpass responses. On a server it is a mounted volume owned by
# uid 1001; the empty directory here belongs to that user so a run without the volume works.
RUN mkdir /app/cache && chown appuser:appuser /app/cache

# /docs, /redoc and /openapi.json need no login and list every route: off in
# the image, on for a local run (see config.py).
ENV EXPOSE_DOCS=false \
    FRONTEND_DIR=/app/frontend \
    PYTHONDONTWRITEBYTECODE=1

USER appuser

# Traefik will forward traffic to this port.
# The app must bind to 0.0.0.0 (not 127.0.0.1) to be reachable from outside
# the container. Ensure uvicorn is started with --host 0.0.0.0 in main.py.
EXPOSE 8000

CMD [".venv/bin/python", "-m", "kishin_trails.main"]
