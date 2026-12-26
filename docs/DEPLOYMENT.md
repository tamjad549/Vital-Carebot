# Deployment preparation

Keep frontend and API portable: deploy static frontend assets (`frontend/dist/` or Nginx container) and one API container backed by managed PostgreSQL (plus optional Redis for multi-worker rate limiting).

## Production checklist

1. Set `APP_ENV=production`, a unique random `SECRET_KEY` (≥ 32 chars), and explicit `FRONTEND_ORIGINS` (no wildcard `*`).
2. Set `DATABASE_URL=postgresql+psycopg://USER:PASS@HOST:5432/DBNAME` with TLS enabled via secret manager, and set `AUTO_CREATE_TABLES=false`.
3. Configure `EMAIL_SMTP_HOST` and `EMAIL_FROM` (or explicitly opt in to `ALLOW_UNVERIFIED_LOGIN=true` only for isolated staging).
4. Set `TRUSTED_PROXY_IPS` to your exact reverse proxy / load balancer IP(s) or CIDR(s) so `X-Forwarded-For` is resolved safely.
5. Back up the database before upgrading, then run `cd backend && alembic upgrade head`.
6. Terminate HTTPS at the host/proxy so `HttpOnly; Secure; SameSite=Lax` cookies and HSTS headers operate safely.
7. Enable `REDIS_URL` (and install `redis>=5,<7`) before scaling API workers > 1.
8. Mount persistent protected storage for `backend/data/` (uploaded docs + `knowledge-vectors.sqlite3`) and include it in backups (`python backup_db.py --include-rag` for SQLite).
9. Supply AI, SMTP, and WhatsApp secrets exclusively through your secret manager.

Initial planning budget: ~150–300 MB API RAM at low traffic (measure under expected load before selecting instance size); static frontend requires negligible server memory.

## Backup & restore

- **SQLite:** `cd backend && python backup_db.py --include-rag`
- **PostgreSQL backup:** `pg_dump --format=custom "$DATABASE_URL" > vital-carebot.dump`
- **PostgreSQL restore:** `pg_restore --clean --if-exists --dbname="$DATABASE_URL" vital-carebot.dump`

Do not deploy with real patient data until independent security, privacy, and regulatory reviews are complete.
