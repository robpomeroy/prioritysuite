#!/bin/sh
set -eu

is_truthy() {
    case "$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]')" in
        true|1|yes) return 0 ;;
        *) return 1 ;;
    esac
}

DB_ENGINE="$(printf '%s' "${DATABASE_ENGINE:-sqlite}" | tr '[:upper:]' '[:lower:]')"

# 1. Wait for external MariaDB/MySQL database readiness if configured
if [ "${DB_ENGINE}" = "mysql" ] || [ "${DB_ENGINE}" = "mariadb" ]; then
    if is_truthy "${WAIT_FOR_DB:-true}"; then
        python - <<'EOF'
import os
import socket
import sys
import time

host = os.environ.get("DB_HOST") or "127.0.0.1"
port = int(os.environ.get("DB_PORT") or "3306")
user = os.environ.get("DB_USER") or "prioritysuite"
password = os.environ.get("DB_PASSWORD") or ""
database = os.environ.get("DB_NAME") or "prioritysuite"
timeout = int(os.environ.get("DB_WAIT_TIMEOUT") or "30")
deadline = time.monotonic() + timeout

try:
    import MySQLdb  # type: ignore[import-untyped]
except ImportError:
    MySQLdb = None

while True:
    try:
        if MySQLdb is not None:
            conn = MySQLdb.connect(
                host=host,
                port=port,
                user=user,
                passwd=password,
                db=database,
                connect_timeout=2,
            )
            try:
                cur = conn.cursor()
                cur.execute("SELECT 1")
                cur.fetchone()
            finally:
                conn.close()
        else:
            with socket.create_connection((host, port), timeout=2):
                pass
        break
    except Exception as exc:
        if time.monotonic() >= deadline:
            print(
                f"ERROR: Database {host}:{port} not ready after {timeout}s: {exc}",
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

# 2. Run database migrations automatically unless explicitly disabled or running diagnostic flags
if [ "$#" -eq 0 ] || [ "${1:-}" = "gunicorn" ]; then
    if [ "${1:-}" = "gunicorn" ]; then
        shift
    fi

    SKIP_SETUP=false
    for arg in "$@"; do
        case "${arg}" in
            --version|-v|--check-config|-h|--help)
                SKIP_SETUP=true
                break
                ;;
        esac
    done

    if [ "${SKIP_SETUP}" = "false" ]; then
        if is_truthy "${AUTO_MIGRATE:-true}"; then
            python manage.py migrate --noinput
        fi

        if is_truthy "${DEMO_MODE:-false}" && is_truthy "${DEMO_AUTO_SEED:-false}"; then
            python manage.py reset_demo
        fi
    fi

    if [ "$#" -gt 0 ]; then
        exec gunicorn "$@"
    fi

    exec gunicorn config.wsgi:application \
        --bind "${GUNICORN_BIND:-0.0.0.0:8000}" \
        --workers "${GUNICORN_WORKERS:-2}" \
        --threads "${GUNICORN_THREADS:-4}" \
        --timeout "${GUNICORN_TIMEOUT:-120}" \
        --no-control-socket \
        --access-logfile - \
        --error-logfile -
fi

exec "$@"
