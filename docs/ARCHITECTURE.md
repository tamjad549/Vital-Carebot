# Architecture and implementation status

## Request flow

```text
React 19 + Vite (HttpOnly cookies + X-CSRF-Token)
        │
        ▼
FastAPI (backend/app/main.py)
  ├── Shared settings & prod validator (backend/app/config.py)
  ├── Stdlib HS256 JWT, CSRF, trusted-proxy IP, bounded/Redis RateLimiter (backend/app/security.py)
  ├── SQLAlchemy 2 + Alembic 0001..0003 (SQLite local / PostgreSQL target)
  ├── Non-sensitive AuditLog writer (audit_logs)
  ├── Appointments & Exceptions (normalized doctor_key, status transitions)
  ├── Chat router: Active thread → Urgent → Human request → FAQ → RAG → Handoff
  ├── LangChain + sqlite-vec RAG (normalized vectors, zip-bomb checks, BackgroundTasks)
  ├── SMTP verification & reset emails (backend/app/email.py)
  └── Meta WhatsApp webhook (BackgroundTasks async ACK, bounded retries, unsupported-event log)
```

### Authentication & CSRF model

- **Browser flow:** `POST /api/auth/login` and `POST /api/auth/refresh` set `HttpOnly; SameSite=Lax` cookies (`vc_access` scoped to `/api`, `vc_refresh` scoped to `/api/auth`) plus a readable `vc_csrf` cookie echoed as `X-CSRF-Token` on state-changing requests. Refresh tokens are **never** returned in JSON for browser sessions.
- **API client compatibility:** Non-browser clients may use `Authorization: Bearer <token>` and opt into JSON refresh tokens by passing `X-Auth-Client: api`.
- **Token safety:** Custom strict HS256 JWT (`security.jwt_encode`/`jwt_decode`) eliminates `python-jose`. `refresh_tokens` rotation, `one_time_tokens` consumption, and `accept_conversation` use atomic conditional `UPDATE ... WHERE ...` queries to prevent TOCTOU race conditions.
- **Logout:** `POST /api/auth/logout` works even when the access token has already expired, revoking the `vc_refresh` cookie server-side and clearing all auth cookies.

### Database schema (`0001` → `0003`)

- `0001_initial_schema`: `users`, `appointments`, `conversations`, `messages`, `faqs`, `knowledge_documents`, `whatsapp_contacts`, `whatsapp_webhook_events`, `one_time_tokens`.
- `0002_phase3_security`: `whatsapp_webhook_events.last_error`, `refresh_tokens`, `audit_logs`, `doctor_availability`.
- `0003_phase4_reliability`: normalized `doctor_key` on `appointments` (with `uq_active_doctor_key_slot`) and `doctor_availability` (`uq_doctor_key_availability_window`), `doctor_exceptions` (holidays/leave/breaks), `messages.sources` (persistent citations JSON), `whatsapp_webhook_events.attempt_count`, and `faqs.updated_at`.
- `backend/data/knowledge-vectors.sqlite3`: `sqlite-vec` embeddings and chunk metadata (not tracked in Git).

### Known limits

- Live external LLM/embeddings, SMTP, Meta WhatsApp Cloud API, and live PostgreSQL runtime remain unverified without credentials/servers.
- Vector storage (`sqlite-vec`) requires persistent single-instance storage until migrated to `pgvector`.
- Frontend unit/E2E testing (`vitest`/`playwright`) and ESLint are not yet installed.
- Multi-tenant clinic isolation and formal healthcare privacy/security compliance review remain pending.
