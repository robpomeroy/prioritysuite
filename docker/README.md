# PrioritySuite

**PrioritySuite** is an open-source, private, user-led application designed to help people articulate what matters to them (**Domains → Whys → Objectives → Goals**), evaluate real-life decisions across competing priorities, and optionally explore trade-offs with a Bring-Your-Own-Key (BYOK) LLM thinking partner.

- **Source & Documentation:** https://github.com/robpomeroy/prioritysuite
- **Supported Architectures:** `linux/amd64`, `linux/arm64`
- **Container Security:** Runs as unprivileged user (`UID 10001`), supports read-only root filesystems, and serves static assets natively via WhiteNoise.

---

## Quick Start (Standalone with SQLite)

Run PrioritySuite in seconds with persistent local storage in a Docker volume:

```bash
docker run -d \
  --name prioritysuite \
  -p 127.0.0.1:8000:8000 \
  -v prioritysuite_data:/data \
  -e DJANGO_SECRET_KEY="$(openssl rand -base64 48)" \
  -e ALLOWED_HOSTS="localhost,127.0.0.1" \
  -e SESSION_COOKIE_SECURE="False" \
  -e CSRF_COOKIE_SECURE="False" \
  robpomeroy/prioritysuite:latest
```

Then open **http://127.0.0.1:8000** and create your account.

> **Important:** `SESSION_COOKIE_SECURE` and `CSRF_COOKIE_SECURE` default to `True` for HTTPS production deployments. Set them to `False` only when accessing the container over plain `http://localhost` for local evaluation.

---

## Image Tags

- `latest` — Latest stable release
- `X.Y.Z`, `X.Y`, `X` — Pinned semantic version releases

---

## Key Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `DJANGO_SECRET_KEY` | *(required)* | Cryptographic secret key (`DEBUG` defaults to `False`). |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1,[::1]` | Comma-separated allowed HTTP `Host` headers. |
| `CSRF_TRUSTED_ORIGINS` | `""` | Comma-separated HTTPS origins when behind a reverse proxy (e.g. `https://priorities.example.com`). |
| `DATABASE_ENGINE` | `sqlite` | `sqlite` or `mysql` (MariaDB/MySQL). |
| `SQLITE_PATH` | `/data/db.sqlite3` | SQLite database path inside `/data` volume. |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | — | Connection settings when `DATABASE_ENGINE=mysql`. |
| `ENCRYPTION_KEY` | `""` | Optional 32-byte URL-safe base64 Fernet key for BYOK API keys (derived from `DJANGO_SECRET_KEY` if unset). |
| `OLLAMA_ALLOWED_HOSTS` | `""` | Comma-separated allowlisted Ollama hosts (e.g. `host.docker.internal`). |
| `SESSION_COOKIE_SECURE` / `CSRF_COOKIE_SECURE` | `True` | Set `False` only for local HTTP evaluation without TLS. |
| `AUTO_MIGRATE` | `True` | Automatically run `manage.py migrate` on container startup. |
| `DEMO_MODE` | `False` | Enable zero-barrier public demo mode (`DEMO_AUTO_SEED=True` seeds on startup). |

---

## Production Stack (MariaDB + Nginx TLS)

For hosted multi-user deployments, download `docker-compose.yml`, `nginx.conf`, and `.env.example` from the [GitHub repository](https://github.com/robpomeroy/prioritysuite) and see the full [Deployment Guide](https://github.com/robpomeroy/prioritysuite/blob/main/docs/deployment-guide.md).

Health check endpoint: `GET /healthz/` (returns `200 {"status": "ok"}` when Django and the database are healthy).
