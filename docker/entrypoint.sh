#!/bin/sh
set -eu

is_truthy() {
    case "$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]')" in
        true|1|yes) return 0 ;;
        *) return 1 ;;
    esac
}

DB_ENGINE="$(printf '%s' "${DATABASE_ENGINE:-sqlite}" | tr '[:upper:]' '[:lower:]')"

# 1. Wait for external MariaDB/MySQL database if configured
if [ "${DB_ENGINE}" = "mysql" ] || [ "${DB_ENGINE}" = "mariadb" ]; then
    if is_truthy "${WAIT_FOR_DB:-true}"; then
        python - <<'EOF'
import os
import socket
import sys
import time

host = os.environ.get("DB_HOST", "127.0.0.1")
port = int(os.environ.get("DB_PORT", "3306"))
timeout = int(os.environ.get("DB_WAIT_TIMEOUT", "30"))
deadline = time.monotonic() + timeout

while True:
    try:
        with socket.create_connection((host, port), timeout=2):
            break
    except OSError as exc:
        if time.monotonic() >= deadline:
            print(
                f"ERROR: Database {host}:{port} not reachable after {timeout}s: {exc}",
                file=sys.stderr,
            )
            sys.exit(1)
        time.sleep(1)
EOF
    fi
else
    SQLITE_DIR="$(dirname "${SQLITE_PATH:-/data/db.sqlite3}")"
    if [ ! -d "${SQLITE_DIR}" ] || [ ! -w "${SQLITE_DIR}" ]; then
        echo "ERROR: SQLite data directory '${SQLITE_DIR}' is missing or not writable by UID $(id -u)." >&2
        exit 1
    fi
fi

# 2. Run database migrations automatically unless explicitly disabled
if [ "$#" -eq 0 ] || [ "${1:-}" = "gunicorn" ]; then
    if is_truthy "${AUTO_MIGRATE:-true}"; then
        python manage.py migrate --noinput
    fi

    if is_truthy "${DEMO_MODE:-false}" && is_truthy "${DEMO_AUTO_SEED:-false}"; then
        python manage.py reset_demo
    fi

    if [ "${1:-}" = "gunicorn" ]; then
        shift
    fi

    if [ "$#" -gt 0 ]; then
        exec gunicorn "$@"
    fi

    exec gunicorn config.wsgi:application \
        --bind "${GUNICORN_BIND:-0.0.0.0:8000}" \
        --workers "${GUNICORN_WORKERS:-2}" \
        --threads "${GUNICORN_THREADS:-4}" \
        --timeout "${GUNICORN_TIMEOUT:-120}" \
        --access-logfile - \
        --error-logfile -
fi

exec "$@"
