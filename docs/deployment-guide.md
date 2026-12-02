# PrioritySuite Deployment Guide

This guide covers deployment options for PrioritySuite, ranging from lightweight local development to production deployments using Gunicorn, Nginx/Apache, and MariaDB.

---

## 1. Local Development (SQLite)

For personal standalone use or local development:

```bash
git clone https://github.com/robpomeroy/prioritysuite.git
cd prioritysuite

python -m venv .venv
source .venv/bin/activate  # Or on Windows: .\.venv\Scripts\Activate.ps1

pip install -r requirements.txt
python manage.py migrate
python manage.py runserver 127.0.0.1:8000
```

By default, PrioritySuite uses SQLite (`db.sqlite3` or local user data path
`~/.local/share/prioritysuite/` when on network drives), requiring zero
database setup.

---

## 2. Docker Container Deployment

Official multi-architecture container images (`linux/amd64` and `linux/arm64`) are published to Docker Hub as [`robpomeroy/prioritysuite`](https://hub.docker.com/r/robpomeroy/prioritysuite).

The container image runs as an unprivileged non-root user (`UID 10001`), serves static assets natively via WhiteNoise, supports `--read-only` root filesystems, automatically runs database migrations on startup (`AUTO_MIGRATE=True`), and exposes a `/healthz/` healthcheck endpoint.

### 2.1 Single-Container Quick Start (SQLite)

For personal self-hosting or local evaluation without managing a separate database or reverse proxy:

#### Option A: Single `docker run` Command
```bash
docker run -d \
  --name prioritysuite \
  --restart unless-stopped \
  --read-only \
  --tmpfs /tmp \
  --cap-drop ALL \
  --security-opt no-new-privileges:true \
  -p 127.0.0.1:8000:8000 \
  -v prioritysuite_data:/data \
  -e DJANGO_SECRET_KEY="$(openssl rand -base64 48)" \
  -e ALLOWED_HOSTS="localhost,127.0.0.1" \
  -e SESSION_COOKIE_SECURE="False" \
  -e CSRF_COOKIE_SECURE="False" \
  robpomeroy/prioritysuite:latest
```

Open `http://127.0.0.1:8000` in your browser and register an account.

> **Security Note:** `SESSION_COOKIE_SECURE` and `CSRF_COOKIE_SECURE` default to `True` when `DEBUG=False`. Only set them to `False` when accessing the app over plain `http://localhost` on your own machine. Always leave them `True` behind an HTTPS reverse proxy.

#### Option B: Standalone Docker Compose
```bash
export DJANGO_SECRET_KEY="$(openssl rand -base64 48)"
docker compose -f docker-compose.standalone.yml up -d
```

#### Connecting to Ollama on the Docker Host
If you run Ollama on your host machine rather than inside Docker, add `--add-host=host.docker.internal:host-gateway` (or uncomment `extra_hosts` in `docker-compose.standalone.yml`) and set:
```bash
OLLAMA_ALLOWED_HOSTS=host.docker.internal
```
Then configure `http://host.docker.internal:11434` in **Settings & LLM BYOK**.

#### Backup & Upgrading (Standalone SQLite)
Always stop the container before archiving `/data` so SQLite database and journal files are copied in a consistent state:

- **Backup (Option A — `docker run`):**
  ```bash
  docker stop prioritysuite
  docker run --rm -v prioritysuite_data:/data -v "$PWD":/backup alpine tar czf /backup/prioritysuite-data.tar.gz -C /data .
  docker start prioritysuite
  ```
- **Backup (Option B — Standalone Compose):** Compose prefixes the volume with your project directory name (e.g. `prioritysuite_prioritysuite_data`). Resolve the mounted volume automatically before archiving:
  ```bash
  VOLUME_NAME="$(docker inspect --format '{{ range .Mounts }}{{ if eq .Destination "/data" }}{{ .Name }}{{ end }}{{ end }}' "$(docker compose -f docker-compose.standalone.yml ps -q prioritysuite)")"
  docker compose -f docker-compose.standalone.yml stop prioritysuite
  docker run --rm -v "${VOLUME_NAME}:/data" -v "$PWD":/backup alpine tar czf /backup/prioritysuite-data.tar.gz -C /data .
  docker compose -f docker-compose.standalone.yml start prioritysuite
  ```
- **Upgrade (Option A — `docker run`):** Pull the new image, remove the old container, and recreate it reusing the existing `prioritysuite_data` volume and the same `DJANGO_SECRET_KEY` (schema migrations run automatically on startup):
  ```bash
  docker pull robpomeroy/prioritysuite:latest
  docker stop prioritysuite && docker rm prioritysuite
  docker run -d \
    --name prioritysuite \
    --restart unless-stopped \
    --read-only \
    --tmpfs /tmp \
    --cap-drop ALL \
    --security-opt no-new-privileges:true \
    -p 127.0.0.1:8000:8000 \
    -v prioritysuite_data:/data \
    -e DJANGO_SECRET_KEY="your-existing-secret-key" \
    -e ALLOWED_HOSTS="localhost,127.0.0.1" \
    -e SESSION_COOKIE_SECURE="False" \
    -e CSRF_COOKIE_SECURE="False" \
    robpomeroy/prioritysuite:latest
  ```
- **Upgrade (Option B — Standalone Compose):** Pull the newer image and recreate the service (migrations run automatically on startup):
  ```bash
  docker compose -f docker-compose.standalone.yml pull
  docker compose -f docker-compose.standalone.yml up -d
  ```

### 2.2 Production Docker Compose Stack (Gunicorn + MariaDB + Nginx)

For hosted, multi-user deployments, `docker-compose.yml` combines the prebuilt `robpomeroy/prioritysuite` image with **MariaDB 11.4** and an **Nginx TLS** reverse proxy:

```text
                  +--------------------------------+
                  |         Client Browser         |
                  +--------------------------------+
                                  |
                                  | HTTPS (Port 443) / HTTP (Port 80 Redirect)
                                  v
                  +--------------------------------+
                  |       Nginx TLS Reverse Proxy  |
                  +--------------------------------+
                                  |
                                  | WSGI Proxy (App + WhiteNoise Static Assets)
                                  v
                     +-------------------------+
                     |  PrioritySuite Gunicorn |
                     |       (Port 8000)       |
                     +-------------------------+
                                  |
                                  | MySQL Protocol
                                  v
                     +-------------------------+
                     |     MariaDB 11.4 DB     |
                     |       (Port 3306)       |
                     +-------------------------+
```

#### Steps to Run:

1. Copy `.env.example` to `.env` and configure your production secret key, hosts, and database credentials:
   ```bash
   cp .env.example .env
   # Generate a strong secret key: openssl rand -base64 48
   # Set DJANGO_SECRET_KEY, ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS, NGINX_HOST, DB_PASSWORD, DB_ROOT_PASSWORD
   # Optionally set PRIORITYSUITE_IMAGE=robpomeroy/prioritysuite:0.5.0 to pin a specific release tag
   # Optionally set OLLAMA_ALLOWED_HOSTS (e.g. "ollama,host.docker.internal")
   ```

2. Generate or place your TLS certificates in `./certs/`:
   ```bash
   mkdir -p certs
   # For production, place fullchain.pem and privkey.pem in certs/
   # For local testing, generate self-signed certs:
   openssl req -x509 -nodes -days 365 -newkey rsa:2048 -keyout certs/privkey.pem -out certs/fullchain.pem -subj "/CN=localhost"
   ```

3. Start the stack in the background (MariaDB healthcheck waits automatically before `web` starts and runs migrations):
   ```bash
   docker compose up -d
   ```
   *(If building from local source instead of pulling from Docker Hub, run `docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build`.)*

4. Create an initial administrator inside the container (optional):
   ```bash
   docker compose exec web python manage.py createsuperuser
   ```

5. Access PrioritySuite at `https://your-domain/` (HTTP port 80 redirects automatically to HTTPS).

### 2.3 Running Behind an Existing Reverse Proxy (Caddy, Traefik, Nginx Proxy Manager)

If you already terminate TLS on an external reverse proxy:
- Run the standalone container (or `web` + `db` without the bundled `nginx` service).
- Ensure your proxy forwards the standard `Host` and `X-Forwarded-Proto: https` headers.
- Set `ALLOWED_HOSTS=priorities.example.com` and `CSRF_TRUSTED_ORIGINS=https://priorities.example.com`.
- Leave `SESSION_COOKIE_SECURE=True` and `CSRF_COOKIE_SECURE=True`.

### 2.4 Container Environment Variable Reference

| Variable | Default | Description |
| :--- | :--- | :--- |
| `DJANGO_SECRET_KEY` | *(required)* | Cryptographic secret key (required when `DEBUG=False`). |
| `DEBUG` | `False` | Keep `False` in all container deployments. |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1,[::1]` | Comma-separated allowed HTTP `Host` headers. |
| `CSRF_TRUSTED_ORIGINS` | `""` | Comma-separated HTTPS origins (e.g. `https://priorities.example.com`). |
| `DATABASE_ENGINE` | `sqlite` | `sqlite` or `mysql` (for MariaDB/MySQL). |
| `SQLITE_PATH` | `/data/db.sqlite3` | SQLite database file path in standalone mode. |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | — | MariaDB/MySQL settings when `DATABASE_ENGINE=mysql`. |
| `DB_CONN_MAX_AGE` | `60` | Persistent DB connection lifetime in seconds (MariaDB/MySQL). |
| `ENCRYPTION_KEY` | `""` | Optional 32-byte URL-safe base64 Fernet key for BYOK API keys. |
| `OLLAMA_ALLOWED_HOSTS` | `""` | Comma-separated allowlisted Ollama hosts (e.g. `host.docker.internal`). |
| `SESSION_COOKIE_SECURE` / `CSRF_COOKIE_SECURE` | `True` | Set `False` only for local `http://localhost` evaluation without TLS. |
| `NGINX_HOST` | *(required)* | Primary hostname used by the bundled Nginx reverse proxy for TLS and HTTP→HTTPS redirects. |
| `AUTO_MIGRATE` | `True` | Run `python manage.py migrate --noinput` on container startup. Set `False` when scaling multiple `web` replicas and run migrations as a single pre-deploy job. |
| `WAIT_FOR_DB` | `True` | Wait for `DB_HOST:DB_PORT` TCP readiness before starting when using MariaDB/MySQL. |
| `GUNICORN_WORKERS` / `GUNICORN_THREADS` / `GUNICORN_TIMEOUT` | `2` / `4` / `120` | Gunicorn worker concurrency and request timeout settings. |
| `DJANGO_LOG_LEVEL` | `INFO` | Stdout logging verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`). |
| `DEMO_MODE` / `DEMO_USERNAME` / `DEMO_AUTO_SEED` | `False` / `demo` / `False` | Public demo mode and optional automatic startup seeding. |

---

## 3. Automated Provisioning with Ansible (Oracle Linux / RHEL 9 + Apache)

For production deployments on RHEL-family distributions (such as **Oracle Linux 9**, **AlmaLinux 9**, or **Rocky Linux 9**), automated Ansible playbooks are located in `ansible/`:

### Prerequisites on Control Machine
```bash
pip install ansible
ansible-galaxy collection install ansible.posix community.general community.mysql
```

### Full Provisioning & Deployment
```bash
cd ansible
cp inventory.example.ini inventory.ini
cp group_vars/all.example.yml group_vars/all.yml

# Edit inventory.ini and group_vars/all.yml with your server details and passwords
ansible-playbook -i inventory.ini site.yml
```

This provisions:
- **Apache (`httpd`)** with `mod_ssl` and `mod_proxy` acting as the reverse proxy (with SELinux `httpd_can_network_connect` enabled).
- **Gunicorn** managed by `systemd`.
- **MariaDB** configured with database, user, and security hardening.
- **Firewalld** configured for HTTP (80) and HTTPS (443).
- **TLS configuration:** Verifies operator-supplied TLS certificates in production (with optional self-signed generation for development/evaluation environments). For automated certificate issuance and renewals on production servers, Certbot / ACME is recommended.

### Fast Application Updates
When deploying new code or database migrations:
```bash
ansible-playbook -i inventory.ini deploy.yml
```

### Readiness Probe & Health Check Configuration
During deployment, `deploy.yml` runs a readiness check verifying application health before concluding. By default, the probe queries `http://127.0.0.1:8000/accounts/login/` (matching the `gunicorn_bind` setting). A successful HTTP 200 response confirms that Gunicorn is running and Django is successfully routing and serving requests, though it does not verify database connectivity or successful user authentication.

Because Django validates the incoming HTTP `Host` header against `ALLOWED_HOSTS`, the readiness probe host must be permitted:
- **Default Probe URL:** Ensure `127.0.0.1` is included in `allowed_hosts` in `group_vars/all.yml` (as configured by default in `group_vars/all.example.yml`: `"{{ server_domain }},127.0.0.1,localhost"`). Note that for existing deployments, modifying `group_vars/all.yml` alone is insufficient; operators must apply the configuration with `site.yml` so that `.env` reflects the updated `ALLOWED_HOSTS` before running `deploy.yml`.
- **Custom Probe URL:** If `127.0.0.1` is omitted from `allowed_hosts`, define `health_check_url` in `group_vars/all.yml` targeting an allowed host. Because the readiness probe runs directly on the host being updated, the URL must reach that specific host rather than routing through a shared load balancer that might reach another node. Operators should use a host-specific address or a name that resolves directly to the target host (e.g. `https://{{ server_domain }}/accounts/login/`, provided `server_domain` resolves to the local target host).

---

## 4. Traditional Server Deployment Reference

If deploying to a dedicated Linux server (Ubuntu 22.04/24.04 or AlmaLinux 9/RHEL 9) without Docker:

### 4.1 Install System Dependencies & MariaDB
```bash
sudo apt update && sudo apt install -y python3-venv python3-dev libmariadb-dev-compat gcc nginx
# Or on AlmaLinux/RHEL:
# sudo dnf install -y python3-devel mariadb-devel gcc nginx
```

### 4.2 Configure MariaDB Database
```sql
CREATE DATABASE prioritysuite CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'prioritysuite'@'localhost' IDENTIFIED BY 'your_strong_password';
GRANT ALL PRIVILEGES ON prioritysuite.* TO 'prioritysuite'@'localhost';
FLUSH PRIVILEGES;
```

### 4.3 Set Up Application & Virtual Environment
```bash
sudo mkdir -p /var/www/prioritysuite
sudo chown -R $USER:$USER /var/www/prioritysuite
git clone https://github.com/robpomeroy/prioritysuite.git /var/www/prioritysuite
cd /var/www/prioritysuite

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt mysqlclient gunicorn

# Collect static assets
python manage.py collectstatic --noinput
python manage.py migrate
```

### 4.4 Configure Gunicorn Systemd Service
Create `/etc/systemd/system/prioritysuite.service`:

```ini
[Unit]
Description=PrioritySuite Gunicorn Daemon
After=network.target mariadb.service

[Service]
User=www-data
Group=www-data
WorkingDirectory=/var/www/prioritysuite
EnvironmentFile=/var/www/prioritysuite/.env
ExecStart=/var/www/prioritysuite/.venv/bin/gunicorn \
          --access-logfile - \
          --workers 3 \
          --bind unix:/run/prioritysuite.sock \
          config.wsgi:application

[Install]
WantedBy=multi-user.target
```

Enable and start the service:
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now prioritysuite
```

### 4.5 Configure Nginx Reverse Proxy
Create `/etc/nginx/sites-available/prioritysuite`:

```nginx
server {
    listen 80;
    server_name priorities.yourdomain.com;

    client_max_body_size 20M;

    location /static/ {
        alias /var/www/prioritysuite/staticfiles/;
        expires 30d;
    }

    location / {
        proxy_pass http://unix:/run/prioritysuite.sock;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

Enable the site and reload Nginx:
```bash
sudo ln -s /etc/nginx/sites-available/prioritysuite /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
```

*(For Apache with `mod_proxy` and `mod_wsgi`, see standard Apache reverse proxy configuration using `ProxyPass / unix:/run/prioritysuite.sock|http://localhost/`)*.

---

## 5. Public Demonstration Instance Configuration (§8.3 & §11.2)

If deploying a public showcase or evaluation server where visitors can test
PrioritySuite without creating personal accounts:

### 5.1 Enabling Demo Mode in Environment
In `/var/www/prioritysuite/.env` (or Docker environment):
```bash
# Enable public demo mode
DEMO_MODE=True
DEMO_USERNAME=demo
```

When enabled:
- The login view displays an **"Explore Live Demo"** button logging visitors
  directly into the `demo` account.
- The global layout displays an active evaluation banner.
- Security boundaries prevent the demo user from changing passwords, editing
  the email address, or deleting the account.

### 5.2 Automated Periodic Reset via Systemd Timer
To keep the public demo clean and prevent accumulation of test entries or
inappropriate submissions, configure an automated reset timer:

1. Create a systemd service `/etc/systemd/system/prioritysuite-reset-demo.service`:
```ini
[Unit]
Description=Reset PrioritySuite Demo Data
After=network.target

[Service]
Type=oneshot
User=www-data
Group=www-data
WorkingDirectory=/var/www/prioritysuite
EnvironmentFile=/var/www/prioritysuite/.env
ExecStart=/var/www/prioritysuite/.venv/bin/python manage.py reset_demo
```

2. Create a systemd timer `/etc/systemd/system/prioritysuite-reset-demo.timer`:
```ini
[Unit]
Description=Hourly reset for PrioritySuite public demo instance

[Timer]
OnCalendar=hourly
Persistent=true

[Install]
WantedBy=timers.target
```

3. Enable and activate the timer:
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now prioritysuite-reset-demo.timer
sudo systemctl list-timers --all | grep prioritysuite
```

### 5.3 Alternative: Periodic Reset via Cron
Alternatively, add an hourly cron job for the application user (`www-data`).
Ensure the destination log file exists and is writable by `www-data` (e.g.
`sudo touch /var/log/prioritysuite-demo-reset.log && sudo chown www-data:www-data /var/log/prioritysuite-demo-reset.log`):
```cron
# Reset PrioritySuite demo frameworks at the top of every hour
0 * * * * cd /var/www/prioritysuite && .venv/bin/python manage.py reset_demo >> /var/log/prioritysuite-demo-reset.log 2>&1
```

### 5.4 Docker Compose Demo Reset
In a containerized deployment, run the reset command via cron or container execution:
```bash
docker compose exec web python manage.py reset_demo
```
