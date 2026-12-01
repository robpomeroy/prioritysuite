# syntax=docker/dockerfile:1

# ==============================================================================
# Stage 1: Builder — compile C extensions (e.g. mysqlclient) into /opt/venv
# ==============================================================================
FROM python:3.13-slim-bookworm AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    default-libmysqlclient-dev \
    pkg-config \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:${PATH}"

WORKDIR /build
COPY requirements.txt ./
RUN pip install --upgrade pip && \
    pip install -r requirements.txt "mysqlclient>=2.3.0,<3.0"

# ==============================================================================
# Stage 2: Runtime — minimal non-root production image
# ==============================================================================
FROM python:3.13-slim-bookworm AS runtime

ARG APP_VERSION="0.5.0"

LABEL org.opencontainers.image.title="PrioritySuite" \
      org.opencontainers.image.description="Personal priorities and decision-making framework suite" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.source="https://github.com/robpomeroy/prioritysuite" \
      org.opencontainers.image.url="https://hub.docker.com/r/robpomeroy/prioritysuite" \
      org.opencontainers.image.licenses="MIT"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:${PATH}" \
    DEBUG="False" \
    SQLITE_PATH="/data/db.sqlite3" \
    GUNICORN_BIND="0.0.0.0:8000" \
    GUNICORN_WORKERS="2" \
    GUNICORN_THREADS="4" \
    GUNICORN_TIMEOUT="120"

# Install minimal runtime libraries only (no compilers or dev headers)
RUN apt-get update && apt-get install -y --no-install-recommends \
    libmariadb3 \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Create dedicated unprivileged user and persistent SQLite data directory
RUN groupadd --gid 10001 prioritysuite && \
    useradd --uid 10001 --gid prioritysuite --shell /usr/sbin/nologin --create-home prioritysuite && \
    mkdir -p /app /data && \
    chown -R prioritysuite:prioritysuite /app /data && \
    chmod 700 /data

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
COPY --chown=prioritysuite:prioritysuite . .
RUN chmod 755 /app/docker/entrypoint.sh

USER prioritysuite

# Bake static assets into the image for WhiteNoise (no build secret persisted in ENV)
RUN DJANGO_SECRET_KEY="build-time-collectstatic-placeholder" \
    DEBUG="False" \
    ALLOWED_HOSTS="localhost" \
    python manage.py collectstatic --noinput

VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; bind=os.environ.get('GUNICORN_BIND','0.0.0.0:8000').strip(); h,_,p=bind.rpartition(':'); p,h=(p,h.strip('[]')) if p.isdigit() else ('8000',bind.strip('[]')); probe='[::1]' if h in ('::','::1') else (h if h.startswith('127.') else '127.0.0.1'); hosts=[x.strip() for x in os.environ.get('ALLOWED_HOSTS','127.0.0.1').split(',') if x.strip() and x.strip()!='*']; hdr=(hosts[0].lstrip('.') if hosts else '127.0.0.1'); hdr='127.0.0.1' if hdr in ('0.0.0.0','::','[::]') else hdr; req=urllib.request.Request(f'http://{probe}:{p}/healthz/', headers={'Host': hdr}); resp=urllib.request.urlopen(req, timeout=4); assert resp.status==200"]

ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["gunicorn"]
