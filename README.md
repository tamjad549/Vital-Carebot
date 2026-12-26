# Vital CareBot

Vital CareBot is a lightweight clinic communication workspace built with React, TypeScript, FastAPI, and SQLAlchemy. It is designed for general clinic information, appointment requests, and human support. It is **not** a doctor, and is **not** a diagnostic, prescribing, or treatment tool.

## What is implemented

- **Authentication & security:** Patient registration and sign-in, Argon2 password hashing, strict stdlib HS256 JWT (no `python-jose` dependency) with `auth_version` revocation, **HttpOnly cookie sessions** (`vc_access`, `vc_refresh`, `vc_csrf` double-submit CSRF protection), automatic session refresh on page reload, **refresh-token rotation & replay revocation** using atomic conditional SQL updates, expired-access-safe `POST /api/auth/logout`, profile editing (`PATCH /api/auth/me`), authenticated password change (`POST /api/auth/change-password`), timing-safe login dummy verification, trusted-proxy `X-Forwarded-For` handling (`TRUSTED_PROXY_IPS`), bounded sliding-window rate limiting with stale-key eviction and optional Redis backend (`REDIS_URL`), HSTS/CSP/Permissions-Policy headers, `Cache-Control: no-store` on all sensitive `/api/*` endpoints, and strict production config validation.
- **Email verification & password reset:** Single-use SHA-256-hashed tokens (`OneTimeToken`) with atomic consumption, verification resend, and password reset request/confirm backed by TLS SMTP (`backend/app/email.py`).
- **Audit logging:** Non-sensitive `audit_logs` table recording auth, password changes, profile updates, account status, staff creation, appointments, availability & holidays, FAQs, knowledge docs, handoffs, staff replies, invalid WhatsApp signatures, and CSV exports. Admin-only console with pagination, action filtering, and formula-safe CSV export.
- **Database migrations & backup:** Alembic (`backend/alembic/`) with 3 versioned revisions (`0001_initial_schema`, `0002_phase3_security`, `0003_phase4_reliability`), offline PostgreSQL SQL verification support (`-x url=...`), and SQLite online backup helper (`backend/backup_db.py`).
- **Appointments & availability:** Local-time booking/rescheduling UI with UTC preview and accurate local `min` validation, case-insensitive normalized `doctor_key` partial unique index (`uq_active_doctor_key_slot`), weekly UTC availability windows, **clinic/doctor holidays and break windows** (`doctor_exceptions`), and strict appointment status transition validation.
- **Chat, safety & human handoff:** Explicit precedence: **active staff thread → urgent keywords → explicit staff request → approved FAQ match → external RAG → fallback handoff**. Visibility-aware live polling in both patient chat and staff console, immediate message-state clearing when switching threads, atomic handoff acceptance (`409` single-owner lock), **persistent source citations stored on `messages.sources`**, and non-diagnostic disclaimers.
- **FAQ & RAG knowledge base (`backend/app/rag.py`):** Public & admin FAQ CRUD (create, **edit, enable/disable**, delete), PDF/DOCX validation with zip-bomb decompression protection, relaxed `PdfReader(..., strict=False)` parsing, vector L2 normalization for OpenAI-compatible providers, background indexing (`BackgroundTasks`), transactional reprocessing, and live status polling in the UI.
- **WhatsApp Cloud API (`backend/app/whatsapp.py`):** Signed webhook verification (`GET`), HMAC-SHA256 validation (`POST`) with rate limiting and invalid-signature auditing, **async background processing** for fast Meta `200 OK` ACKs, bounded failed-event retry (`attempt_count` / `WHATSAPP_MAX_RETRIES`), non-text message logging (`status="unsupported"`), delivery receipt updates, and admin contact/event console.
- **Modular frontend & dashboards:** Cleanly split React 19 components (`frontend/src/api.ts`, `types.ts`, `components/*`), `ErrorBoundary`, working `Profile & settings` page, working global search + `⌘K`/`Ctrl+K` shortcut, functional notification bell dropdown, rich `Analytics` panel with 7-day SVG/CSS bar chart and formula-safe CSV export, and server-side pagination.

## Requirements

- Python 3.11+ (tested locally on Python 3.14.2; Docker uses Python 3.12-slim).
- Node.js 20+ (tested locally on Node 24.23.0; Docker uses Node 22-alpine).
- Optional: Docker Desktop / Engine for Compose (PostgreSQL 16 + Redis 7).

## Local setup

1. Copy `.env.example` to `.env` and set a unique `SECRET_KEY` (≥ 32 random chars). Do not commit `.env`.
2. Install backend dependencies and apply migrations:
   ```powershell
   cd backend
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements-dev.txt
   alembic upgrade head
   uvicorn app.main:app --reload
   ```
3. Start the frontend:
   ```powershell
   cd frontend
   npm.cmd install
   npm.cmd run dev
   ```
4. Create an initial admin locally:
   ```powershell
   cd backend
   python create_admin.py
   ```
   Public registration only creates `patient` accounts.

## Database migrations (Alembic)

- **Fresh database (SQLite or PostgreSQL):**
  ```powershell
  cd backend
  alembic upgrade head
  ```
- **Upgrading the existing local `backend/vital_carebot.db` (IMPORTANT):**
  Inspection confirmed `backend/vital_carebot.db` has all 12 Phase 3 tables **except** `whatsapp_webhook_events.last_error` and has **no `alembic_version` table** (it was created partially via `Base.metadata.create_all()`). **Do NOT blindly stamp `0001_initial_schema` or `head`.** Instead:
  1. Stop the API and create a verified backup:
     ```powershell
     cd backend
     python backup_db.py
     ```
  2. Add the single missing Phase 3 column:
     ```powershell
     python -c "import sqlite3; c=sqlite3.connect('vital_carebot.db'); c.execute('ALTER TABLE whatsapp_webhook_events ADD COLUMN last_error VARCHAR(160)'); c.commit(); c.close()"
     ```
  3. Stamp the verified Phase 3 revision and upgrade to Phase 4 (`0003_phase4_reliability`):
     ```powershell
     alembic stamp 0002_phase3_security
     alembic upgrade head
     ```
- **PostgreSQL offline SQL check:**
  ```powershell
  cd backend
  alembic -x url=postgresql+psycopg://USER:PASS@HOST:5432/DBNAME upgrade head --sql
  ```
- **Backup & restore:**
  - SQLite online backup: `cd backend; python backup_db.py --include-rag`
  - PostgreSQL backup: `pg_dump --format=custom "$DATABASE_URL" > vital-carebot.dump`
  - PostgreSQL restore: `pg_restore --clean --if-exists --dbname="$DATABASE_URL" vital-carebot.dump`

## Docker Compose (local/staging stack)

```powershell
docker compose up --build
```
Includes PostgreSQL 16, Redis 7, FastAPI API (`AUTO_CREATE_TABLES=false`, runs `alembic upgrade head` on start), and Nginx serving the built frontend. Note: to enable Redis-backed rate limiting inside the container, add `redis>=5,<7` to `backend/requirements.txt` (otherwise the API gracefully uses the bounded in-memory limiter).

## Configuration

| Variable | Purpose |
| --- | --- |
| `APP_ENV` | `development` or `production` (production enforces `SECRET_KEY`, explicit `FRONTEND_ORIGINS`, `AUTO_CREATE_TABLES=false`, and SMTP or `ALLOW_UNVERIFIED_LOGIN=true`) |
| `SECRET_KEY` | Signs HS256 JWT access tokens (≥ 32 chars in production) |
| `DATABASE_URL` | `sqlite:///./vital_carebot.db` local / `postgresql+psycopg://...` production |
| `AUTO_CREATE_TABLES` | Calls `create_all` on startup (`true` default local; **must be `false` in production**) |
| `ALLOW_UNVERIFIED_LOGIN` | Explicit production opt-in if deploying without SMTP |
| `FRONTEND_ORIGINS` | Exact CORS & cookie Origin allowlist (comma-separated, no `*`) |
| `FRONTEND_URL` | Base URL for verification and password-reset email links |
| `TRUSTED_PROXY_IPS` | Comma-separated proxy IPs/CIDRs allowed to supply `X-Forwarded-For` |
| `ACCESS_TOKEN_MINUTES` / `REFRESH_TOKEN_DAYS` | Access token & refresh session lifetimes |
| `RATE_LIMIT_*`, `REDIS_URL` | Per-route limits, `RATE_LIMIT_MAX_KEYS` eviction cap, optional Redis URL |
| `CLINIC_TIMEZONE` | Informational clinic timezone returned by `/api/health` |
| `LLM_API_KEY`, `LLM_MODEL`, `LLM_BASE_URL` | External OpenAI-compatible LLM configuration |
| `EMBEDDING_API_KEY`, `EMBEDDING_MODEL`, `EMBEDDING_BASE_URL` | External embedding provider configuration |
| `RAG_DATA_DIR`, `RAG_MAX_UPLOAD_MB`, `RAG_MAX_ZIP_UNCOMPRESSED_MB`, `RAG_MIN_RELEVANCE`, `RAG_DISTANCE_METRIC`, `RAG_PROVIDER_TIMEOUT_SECONDS` | RAG storage, zip-bomb/size ceilings, retrieval threshold, similarity metric, and timeout |
| `EMAIL_SMTP_HOST`, `EMAIL_SMTP_PORT`, `EMAIL_SMTP_USERNAME`, `EMAIL_SMTP_PASSWORD`, `EMAIL_FROM` | TLS SMTP delivery credentials |
| `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_GRAPH_VERSION`, `WHATSAPP_MAX_RETRIES` | Meta WhatsApp Cloud API credentials & retry cap |

## Tests and build

```powershell
cd backend
python -B -m pytest -p no:cacheprovider ../tests -v

cd ../frontend
npx tsc -b --noEmit
npm.cmd run build
```

## Known limitations & unverified items

- **External services not live-tested:** OpenAI-compatible LLM/embeddings, TLS SMTP, Meta WhatsApp Cloud API, and a live PostgreSQL server require real credentials/hosts; tests mock external boundaries and offline SQL checks verify migration dialect generation.
- **Frontend automated tests & ESLint:** Not yet installed (requires npm package install approval/network for Vitest/Playwright/ESLint).
- **Vector store:** `sqlite-vec` stores embeddings in a local file (`backend/data/knowledge-vectors.sqlite3`), which requires persistent disk storage for single-instance hosting; migrate to `pgvector` for horizontally scaled multi-worker deployments.
- **Healthcare compliance:** Formal privacy/legal/HIPAA/GDPR review and OCR for scanned PDFs remain pending. Do not use with real patient data until independently reviewed.
- **Stale local DB files:** `test_vital_carebot.db` and `backend/vital_carebot_test_suite_v2.db` were left untouched per read/data-preservation policy; review and remove manually when ready.
