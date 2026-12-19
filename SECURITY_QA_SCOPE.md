# Authorized Security QA Scope & Local Staging Runbook

This document defines the authorized boundaries, local staging startup commands, and defensive verification summary for testing **Reverse API Engineer** before running external authorized security QA (such as `vxcontrol/pentagi`, `bandit`, `semgrep`, or OWASP ZAP) against your own local staging instance.

## 1. Authorized Targets (In-Scope — Local Staging Only)

- **Backend API (host):** `http://127.0.0.1:8000` (from Docker containers: `http://host.docker.internal:8000`)
- **Frontend UI (host):** `http://127.0.0.1:3000` (from Docker containers: `http://host.docker.internal:3000`)
- **WebSocket Streams:**
  - `ws://127.0.0.1:8000/ws/runs/{run_id}?token=<JWT>` (canonical PRD stream)
  - `ws://127.0.0.1:8000/api/v1/runs/{run_id}/ws?token=<JWT>` (legacy polling stream, authenticated)
- **Public Safe Fixture Target (discovery tests only):** `https://httpbin.org`

### Key REST Endpoints Under Test
- Health: `GET /api/v1/health`, `GET /api/v1/health/ready`, `GET /api/v1/health/live`, `GET /api/v1/health/stats` (auth required)
- Auth & Users: `POST /api/v1/auth/register`, `POST /api/v1/auth/login`, `POST /api/v1/auth/refresh`, `GET /api/v1/auth/me`, `PUT /api/v1/auth/me`, `GET /api/v1/users/{user_id}`
- Projects & Runs: `POST /api/v1/projects`, `GET /api/v1/projects`, `PUT /api/v1/projects/{project_id}`, `POST /api/v1/projects/{project_id}/runs` (`202`), `POST /api/v1/runs`, `GET /api/v1/runs/{run_id}/events`, `POST /api/v1/runs/{run_id}/cancel`, `POST /api/v1/runs/{run_id}/retry`
- Captures: `POST /api/v1/captures/upload`, `GET /api/v1/captures/{capture_id}/download`, `POST /api/v1/captures/{capture_id}/engineer` (`202`)
- Endpoints & Clients: `GET /api/v1/endpoints`, `GET /api/v1/endpoints/{endpoint_id}/requests`, `GET /api/v1/endpoints/{endpoint_id}/responses`, `GET /api/v1/clients`, `GET /api/v1/clients/{client_id}/files`, `GET /api/v1/clients/{client_id}/download`, `POST /api/v1/clients/{client_id}/execute`
- Settings: `GET /api/v1/settings/health`, `GET /api/v1/settings/preferences`, `PUT /api/v1/settings/preferences`

## 2. Out-of-Scope (Strictly Prohibited)

- Any third-party production website, API, or infrastructure not owned by the tester.
- Host services outside the `reverse-api-network` Docker bridge and staging ports `3000` / `8000`.
- Cloud metadata endpoints (`169.254.169.254`, `metadata.google.internal`).
- DoS / destructive load tests against external services or real AI provider quotas.

## 3. Local Staging Startup Commands

### Option A — Local Host (SQLite + In-Memory Async Worker, No Redis Required)

**Backend (Windows PowerShell, port `8000`):**
```powershell
cd "c:\Users\Saad Asrar Momin\Desktop\ReverseAPIEngineer\backend"
$env:USE_IN_MEMORY_WORKER = "true"
.\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000
```

**Backend (macOS / Linux, port `8000`):**
```bash
cd backend
export USE_IN_MEMORY_WORKER=true
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

**Frontend (Windows / macOS / Linux, port `3000`):**
```bash
cd frontend
npm run dev -- --host 0.0.0.0 --port 3000
```

> When running a scanner inside Docker (e.g., `vxcontrol/pentagi`), target `http://host.docker.internal:8000` (API) and `http://host.docker.internal:3000` (UI). Add `--add-host=host.docker.internal:host-gateway` on Linux Docker hosts.

### Option B — Full Docker Compose Stack (PostgreSQL + Redis + Celery Worker/Beat + Playwright)
```bash
docker compose up --build
```
- Backend API: `http://127.0.0.1:8000`
- Frontend UI: `http://127.0.0.1:3000`
- Celery worker & beat both run `celery -A app.worker.celery_app ...` on the isolated `reverse-api-network` bridge.

## 4. Docker Network & Security Control Boundaries

- **SSRF (`backend/app/core/url_security.py`):** DNS-aware `validate_target_url()` blocks `localhost`, `127.0.0.1`, `::1`, `0.0.0.0`, RFC1918 subnets (`10.x`, `172.16-31.x`, `192.168.x`), IPv4-mapped IPv6 (`::ffff:127.0.0.1`), link-local/metadata (`169.254.169.254`, `metadata.google.internal`), `.local`/`.internal`, and non-HTTP schemes on both project creation and run execution.
- **Subprocess Isolation (`backend/app/cli_adapter.py` + `backend/app/services/cli_service.py`):**
  - Strictly argument arrays (zero shell execution strings).
  - Per-run isolated `HOME`/`USERPROFILE` and `.reverse-api/` directories under `STORAGE_ROOT/projects/{project_id}/runs/{run_id}/env`.
  - Allowlisted minimal environment variables (only configured AI provider keys forwarded).
  - Cross-platform process-tree termination via shared `terminate_process_tree(pid)` (`taskkill /F /T /PID` on Windows, `start_new_session=True` + `os.killpg` on POSIX).
- **Path Traversal, Zip Slip & IDOR:**
  - `resolve_safe_storage_path()` enforces `Path.resolve()` containment inside `STORAGE_ROOT` on capture upload/import/download.
  - ZIP downloads sanitize every member path to strip `..` and leading slashes, plus sanitize `Content-Disposition` filenames.
  - All workspace-scoped routes enforce membership checks; `/api/v1/users/{id}`, `/api/v1/health/stats`, and both WebSocket streams require authentication (`401`/`403` and WS `4401`/`4403`).
- **Secret Redaction (`har_parser.py`, `url_security.py`, `cli_adapter.py`, `cli_service.py`, `worker.py`):**
  - Strips static assets from HAR captures and masks `Authorization`, `Cookie`, `Set-Cookie`, `X-API-Key`, `X-CSRF-Token`, sensitive JSON keys (`password`, `token`, `secret`, `access_token`, `refresh_token`), and configured provider API keys across DB events, logs, `error_summary`, and downloaded HAR files.
- **Sandboxed Client Execution (`backend/app/api/v1/endpoints/clients.py`):**
  - Disabled by default (`ENABLE_DOCKER_SANDBOX=false` returns honest `503`). When explicitly enabled with Docker, runs with `--read-only --memory=512m --cpus=0.5 --network=none --cap-drop=ALL --security-opt=no-new-privileges --pids-limit=64`.
- **Non-Root Container & Production Guard:**
  - `backend/Dockerfile` runs as `appuser` owning `/app` and `/ms-playwright`.
  - `backend/app/main.py` refuses to start in `ENVIRONMENT=production` with the default dev `SECRET_KEY`.

## 5. Consolidation & Verification Summary

### Structural Changes Completed
- Archived unused legacy root prototypes (`apiscope/`, `ui/`, `tests/`, `pyproject.toml`, `Dockerfile`) into `_archive/`.
- Removed duplicate `backend/app/workers/` package (`__init__.py`, `tasks.py`); canonical worker is `backend/app/worker.py`.
- Updated `docker-compose.yml` to run `app.worker.celery_app` (worker & beat) and expose `frontend` on port `3000`.
- Consolidated `backend/app/services/cli_service.py` onto `app/cli_adapter.py` (`resolve_cli_command`, `build_agent_command`, `terminate_process_tree`) and `url_security.sanitize_text`.
- Unified run dispatching across `projects.py`, `captures.py`, and `runs.py` via `dispatch_discovery_run()` (Celery when Redis pings OK; automatic in-memory async fallback otherwise).
- Updated `backend/app/worker.py` `cancel_run_task` to use `r.set(..., ex=3600)` (removes Redis deprecation warning).
- Frontend consolidation & wiring:
  - `App.tsx`: added `projects/:projectId/runs/new` route.
  - `NewDiscoveryPage.tsx`: preselects `project_id` from route param or query string.
  - `RunMonitorPage.tsx`: added WebSocket `onopen` historical event refetch, bounded exponential-backoff reconnect, terminal status refresh, and live elapsed timer.
  - `ClientsPage.tsx`, `CapturesPage.tsx`, `EndpointsPage.tsx`: wired URL query filters (`project_id`, `run_id`), authenticated ZIP/HAR downloads, Engineer Mode regeneration, sandbox execution trigger, Windows-safe path basenames, and inline preview/inspector modals.
  - `ProjectDetailPage.tsx`: fixed duration display bug (`formatDuration`), Windows-safe capture basename, controlled tabs, and working `Save Changes` mutation (`PUT /api/v1/projects/{id}`).
  - `Layout.tsx` & `SettingsPage.tsx`: wired sidebar `Profile` button and replaced silent dead `onClick={() => {}}` handlers with health checks or honest disabled labels.

### Automated Verification Results
- `app.workers` leftover references: `0`
- `python -m compileall -q app tests`: exit `0`
- Static security regex scan across `backend/app/` (`25` `.py` files): `0` hits
- Frontend dead `onClick={() => {}}` scan: `0` hits
- Frontend `npm run build` (`tsc && vite build`): exit `0` (`dist/assets/index-BjGZ6Jle.js 553.30 kB`, built in `3.86s`)
- Backend `pytest tests -v --tb=short`: `45 passed, 1 skipped` (see final pytest output below; `test_real_cli_httpbin_discovery` skips because `reverse-api-engineer` CLI and `playwright` are not yet installed in `backend/.venv`)

### Remaining Environment Prerequisites (Optional for Live Discovery & External Scans)
- Install live discovery CLI & Chromium inside `backend/.venv`:
  `pip install reverse-api-engineer playwright && playwright install chromium`
- Install Python security/DB tools if running externally outside Docker:
  `pip install bandit psycopg2-binary`
- External offensive penetration testing (`vxcontrol/pentagi`) is **not** executed by the assistant and must be run manually by the owner against this authorized local staging environment only.
