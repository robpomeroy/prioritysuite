# PrioritySuite Developer Guide

## 1. Project Overview & Philosophy

PrioritySuite is built with Python 3.12+ (tested up to 3.13) and Django 5.2
LTS (`Django>=5.2,<6.0`). It intentionally avoids complex frontend SPA build
steps (React/Vue/Node build tooling) by pairing server-rendered Django templates
with **HTMX** and **Bootstrap 5.3** customized with an autumnal theme.

### Core Architectural Decisions:
- **Clean Django Modular Architecture:** Apps are organized by functional
  boundaries: `accounts`, `frameworks`, `decisions`, `exports`, and `llm`.
- **Vendor-Neutral LLM Layer:** Uses `litellm` wrapped in `llm/service.py` to
  support any model provider with a unified API call shape.
- **Privacy by Design:** Strict tenant isolation where every view, form, and
  queryset scopes objects to `request.user`. User BYOK API keys are encrypted
  at rest using Fernet symmetric encryption.
- **Zero-Dependency Local Dev:** Out of the box, `manage.py runserver` uses
  SQLite with automatic path fallbacks for cross-platform and UNC environments.

---

## 2. Directory Structure

```text
prioritysuite/
├── config/                  # Django project configuration & settings
│   ├── settings.py
│   ├── urls.py
│   └── wsgi.py
├── accounts/                # Authentication, UserLLMConfig, crypto, settings
├── frameworks/              # Framework, Domain, Why, Objective, Goal models
├── decisions/               # DecisionRecord, assessment workflows
├── exports/                 # Markdown generator with embedded prompt
├── llm/                     # LiteLLM adapter, prompt harness, chat views
├── docs/                    # Complete user, dev, and deployment documentation
├── templates/               # Django templates (base layout, apps, modals)
├── static/
│   ├── css/autumn-theme.css # Autumn light/dark CSS variables
│   └── js/theme.js          # Theme toggle script
├── tests/                   # Pytest test suite (>=85% coverage)
├── docker/
│   ├── entrypoint.sh        # Container startup (DB wait, auto-migrate, Gunicorn)
│   └── README.md            # Docker Hub repository overview
├── Dockerfile               # Multi-stage non-root production container image
├── .dockerignore            # Excludes dev/test/secrets from build context
├── docker-compose.yml       # Production stack: Prebuilt image + MariaDB + Nginx
├── docker-compose.standalone.yml # Single-container SQLite quick start
├── docker-compose.build.yml # Local build override for docker-compose.yml
├── requirements.txt         # Pinned production runtime dependencies
├── requirements-dev.txt     # Development, linting, and test dependencies
└── pyproject.toml           # Pytest, Ruff, Mypy, Bandit configurations
```

---

## 3. Local Development Setup

### 3.1 Prerequisites
- Python 3.12+ (e.g. 3.12 or 3.13)
- Git

### 3.2 Setup Steps

```bash
# Clone the repository
git clone https://github.com/robpomeroy/prioritysuite.git
cd prioritysuite

# Create and activate virtual environment
python -m venv .venv
source .venv/bin/activate  # On Windows PowerShell: .\.venv\Scripts\Activate.ps1

# Install runtime and development dependencies
pip install -r requirements.txt -r requirements-dev.txt

# Run migrations (defaults to SQLite)
python manage.py migrate

# Create a superuser for Django Admin
python manage.py createsuperuser

# Start the Django development server
python manage.py runserver
```

Open `http://127.0.0.1:8000` in your browser.

---

## 4. Key Subsystems

### 4.1 Encryption (`accounts/crypto.py`)
Fernet symmetric encryption is used to encrypt user API keys. If
`ENCRYPTION_KEY` is set in the environment, it is used; otherwise, a key is
derived from `DJANGO_SECRET_KEY` using HKDF-SHA256 (`cryptography.hazmat`).
A `MultiFernet` cipher wrapper provides seamless backward compatibility
for decrypting existing credentials encrypted under legacy SHA-256 keys.

### 4.2 Data Models & Ownership
- `Framework`: Owned by `User`.
- `Domain`: Belongs to `Framework`.
- `Why`: Belongs to `Domain`. May have `is_non_negotiable=True`.
- `Objective`: Belongs to a primary `Domain`, links to `whys` (M2M), and links
  to `related_domains` (M2M).
- `Goal`: Belongs to a primary `Domain`, links to `objectives` (M2M), and links
  to `related_domains` (M2M).
- `DecisionRecord`: Belongs to `Framework`, links to `affected_domains`,
  `relevant_whys`, `supporting_objectives`, and `conflicting_objectives`.

### 4.3 LLM Adapter (`llm/service.py`)
The `generate_reflection` function accepts:
- `user_context_markdown`: Pre-rendered Markdown of the user's framework or
  decision assessment.
- `user_prompt`: The user's specific scenario or question.
- `provider`: `ollama`, `openrouter`, `openai`, `anthropic`, `gemini`, or
  `custom`.
- `model_name`: e.g. `ollama/llama3.1` or
  `openrouter/anthropic/claude-3.5-sonnet`.
- `api_key`: Decrypted API key (optional for Ollama).
- `api_base`: Base URL (e.g. `http://localhost:11434`).

Responses are logged in `decisions.models.LLMReflectionLog` and displayed in
dedicated thinking partner cards without ever mutating the user's primary
framework models.

---

## 5. Automated Quality Assurance Gate

All pull requests and code modifications must pass the automated QA gate
before merging:

```bash
./bin/qa.sh
```

This verifies:
1. **Ruff:** Linting, style consistency, and unused imports
   (`ruff check .`).
2. **Mypy:** Static type verification across all application packages
   (`mypy manage.py tests accounts config decisions exports frameworks llm`).
3. **Bandit:** Automated AST-based security vulnerability and CWE scan
   (`bandit -c pyproject.toml -r accounts config decisions exports`
   `frameworks llm -q`).
4. **Migrations:** Django schema drift verification
   (`python manage.py makemigrations --check --dry-run`).
5. **Pytest:** Full automated test suite across all user isolation, CRUD,
   review, and decision support workflows with >=85% test coverage.

---

## 6. Demonstration Mode & Testing Commands

PrioritySuite includes a dedicated demo system (§8.3 & §11.2) for public
evaluations and showcase instances:

### 6.1 Configuration Flags
- `DEMO_MODE=True`: Enables the "Explore Live Demo" entrypoint on the login
  page and displays the public evaluation banner.
- `DEMO_USERNAME=demo`: Specifies the username assigned to the demo visitor
  session (defaults to `demo`).

### 6.2 The `reset_demo` Command
The management command `python manage.py reset_demo` safely purges visitor
modifications and rebuilds pristine starter frameworks:

```bash
# Reset the default demo account
python manage.py reset_demo

# Reset a custom demo account
python manage.py reset_demo --username custom_demo
```

Under the hood, `reset_demo`:
1. Creates or resets the specified user account with `is_active=True`,
   `is_staff=False`, `is_superuser=False`, and an unusable password.
2. Clears all existing frameworks and decision records owned by that user.
3. Re-seeds three curated frameworks from `frameworks/services.py`
   (`seed_sample_framework`, `seed_career_transition_framework`, and
   `seed_creator_framework`).
4. Re-initializes sample `DecisionRecord` tension analyses and simulated
   `LLMReflectionLog` entries.

---

## 7. Container Build & Docker Hub Release Pipeline

PrioritySuite ships a multi-stage, non-root OCI image (`Dockerfile`) and automated GitHub Actions release pipeline (`.github/workflows/docker-publish.yml`):

### 7.1 Testing the Docker Image Before Publication
Before tagging a public release, you can verify the container build and runtime behaviour locally or via CI:

1. **Local Single-Container Build & Smoke Test (SQLite):**
   ```bash
   # Build from local source
   docker build -t prioritysuite:local-test .

   # Run in hardened read-only mode with a temporary volume
   docker run -d \
     --name prioritysuite-test \
     --read-only \
     --tmpfs /tmp \
     --cap-drop ALL \
     --security-opt no-new-privileges:true \
     -p 127.0.0.1:8000:8000 \
     -v prioritysuite_test_data:/data \
     -e DJANGO_SECRET_KEY="$(openssl rand -base64 48)" \
     -e ALLOWED_HOSTS="localhost,127.0.0.1" \
     -e SESSION_COOKIE_SECURE="False" \
     -e CSRF_COOKIE_SECURE="False" \
     prioritysuite:local-test

   # Verify non-root UID (10001), healthcheck, and HTTP endpoints
   docker exec prioritysuite-test id -u
   docker inspect --format='{{.State.Health.Status}}' prioritysuite-test
   curl -fsS http://127.0.0.1:8000/healthz/
   curl -fsS -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8000/accounts/login/
   curl -fsS -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8000/static/css/autumn-theme.css

   # Clean up
   docker rm -f prioritysuite-test
   docker volume rm prioritysuite_test_data
   ```

2. **Local Production Compose Stack Build (MariaDB + Nginx):**
   ```bash
   docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build
   ```

3. **Automated CI Verification (Pull Requests & Pre-Releases):**
   - **Pull Requests:** Opening a PR automatically runs the `qa` and `docker-test` jobs (full `linux/amd64` build, Trivy vulnerability scan, and hardened container smoke test) without pushing to Docker Hub.
   - **Pre-Release / Manual Staging Tag:** To test the full multi-arch (`amd64` + `arm64`) publish pipeline without updating `:latest`, either publish a GitHub Pre-release (e.g. `v0.6.0-rc1`) or run **Actions → Docker Build, Test & Publish → Run workflow** with a custom `tag` (e.g. `test-rc1`) and `push_latest: false`.

- Health endpoint: `GET /healthz/` (`config/views.py`) executes `SELECT 1` against the active database and returns `200 {"status": "ok"}` (or `503` on database failure).

### 7.2 Automated Docker Hub Publishing Setup
When a GitHub Release is published (or triggered manually via `workflow_dispatch`), `.github/workflows/docker-publish.yml`:
1. Runs the full QA gate (`ruff`, `mypy`, `bandit`, `makemigrations --check --dry-run`, `pytest --cov-fail-under=85`).
2. Builds the `linux/amd64` image, scans it with Trivy for fixable `HIGH`/`CRITICAL` vulnerabilities, and runs a hardened read-only container smoke test.
3. Builds and pushes a multi-arch (`linux/amd64`, `linux/arm64`) image with SBOM and provenance attestations to `robpomeroy/prioritysuite` on Docker Hub, tagging SemVer releases (`X.Y.Z`, `X.Y`, `X`, `latest`) and syncing `docker/README.md`.

**One-time repository secrets required in GitHub (`Settings → Secrets and variables → Actions`):**
- `DOCKERHUB_USERNAME`: Your Docker Hub username (`robpomeroy`).
- `DOCKERHUB_TOKEN`: A Docker Hub Personal Access Token with **Read, Write & Delete** permissions (required by `peter-evans/dockerhub-description` to sync `docker/README.md` after pushing the image).
