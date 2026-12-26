"""Phase 4 regression tests: cookie+CSRF auth, expired-access logout, security helpers,
doctor normalization/exceptions, status transitions, persistent citations, PDF/DOCX safety,
WhatsApp unsupported events/retry cap, FAQ edit/toggle, profile/password change, CSV safety, IDOR."""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect

from app import rag
from app.main import (
    Role,
    SessionLocal,
    User,
    WhatsAppWebhookEvent,
    app,
    password_hash,
    settings,
    token_for,
)
from app.security import (
    JWTValidationError,
    RateLimiter,
    client_ip,
    jwt_decode,
    jwt_encode,
    normalize_doctor_key,
    sanitize_csv_cell,
)


def _create_user(role: Role, name: str = "Test User") -> tuple[int, str, str]:
    email = f"{role.value}-{uuid4().hex}@example.com"
    with SessionLocal() as db:
        user = User(name=name, email=email, password_hash=password_hash.hash("secure-password-123"), role=role)
        db.add(user)
        db.commit()
        db.refresh(user)
        return user.id, email, token_for(user)


def test_stdlib_hs256_jwt_rejects_tampering_and_alg_confusion():
    secret = "super-secret-test-key-at-least-32-chars"
    tok = jwt_encode({"sub": "42", "ver": 0, "exp": int(datetime.now(timezone.utc).timestamp()) + 60}, secret)
    decoded = jwt_decode(tok, secret)
    assert decoded["sub"] == "42"

    # Reject wrong secret.
    with pytest.raises(JWTValidationError):
        jwt_decode(tok, "wrong-secret")

    # Reject 'none' algorithm token.
    import base64
    head = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').rstrip(b"=").decode()
    body = base64.urlsafe_b64encode(b'{"sub":"1","exp":9999999999}').rstrip(b"=").decode()
    with pytest.raises(JWTValidationError):
        jwt_decode(f"{head}.{body}.", secret)

    # Reject expired token.
    expired = jwt_encode({"sub": "42", "exp": int(datetime.now(timezone.utc).timestamp()) - 10}, secret)
    with pytest.raises(JWTValidationError):
        jwt_decode(expired, secret)


def test_cookie_csrf_protection_and_logout_with_expired_access():
    with TestClient(app) as client:
        _, email, _ = _create_user(Role.patient, name="Cookie Patient")
        login = client.post("/api/auth/login", json={"email": email, "password": "secure-password-123"})
        assert login.status_code == 200
        assert "refresh_token" not in login.json()
        csrf = login.cookies["vc_csrf"]

        # GET works via HttpOnly vc_access cookie without Bearer header.
        me = client.get("/api/auth/me")
        assert me.status_code == 200 and me.json()["email"] == email
        assert "no-store" in me.headers.get("Cache-Control", "")
        assert me.headers.get("Permissions-Policy")
        assert me.headers.get("Content-Security-Policy")

        # State-changing request with cookie auth MUST fail without matching X-CSRF-Token.
        blocked = client.patch("/api/auth/me", json={"name": "Blocked Change"})
        assert blocked.status_code == 403

        # Matching X-CSRF-Token succeeds.
        ok = client.patch("/api/auth/me", json={"name": "Updated Patient"}, headers={"X-CSRF-Token": csrf})
        assert ok.status_code == 200 and ok.json()["name"] == "Updated Patient"

        # Simulate expired access cookie; logout MUST still succeed (204) and revoke refresh cookie.
        client.cookies.set("vc_access", "expired.invalid.jwt", path="/api")
        logout = client.post("/api/auth/logout")
        assert logout.status_code == 204
        assert client.post("/api/auth/refresh").status_code == 401


def test_change_password_revokes_previous_sessions():
    with TestClient(app) as client:
        _, email, old_token = _create_user(Role.patient, name="PW Patient")
        old_headers = {"Authorization": f"Bearer {old_token}"}
        bad = client.post(
            "/api/auth/change-password",
            headers=old_headers,
            json={"current_password": "wrong-password", "new_password": "brand-new-password-123"},
        )
        assert bad.status_code == 400
        changed = client.post(
            "/api/auth/change-password",
            headers=old_headers,
            json={"current_password": "secure-password-123", "new_password": "brand-new-password-123"},
        )
        assert changed.status_code == 200
        # Previous token is invalidated immediately.
        assert client.get("/api/auth/me", headers=old_headers).status_code == 401
        new_headers = {"Authorization": f"Bearer {changed.json()['access_token']}"}
        assert client.get("/api/auth/me", headers=new_headers).status_code == 200


def test_trusted_proxy_client_ip_and_rate_limiter_eviction():
    req = SimpleNamespace(
        client=SimpleNamespace(host="198.51.100.10"),
        headers={"X-Forwarded-For": "203.0.113.5, 10.0.0.2"},
    )
    # Untrusted peer: X-Forwarded-For MUST be ignored.
    assert client_ip(req, trusted_proxies=["10.0.0.0/8"]) == "198.51.100.10"
    # Trusted proxy peer: resolve rightmost untrusted client hop.
    proxy_req = SimpleNamespace(
        client=SimpleNamespace(host="10.0.0.2"),
        headers={"X-Forwarded-For": "203.0.113.5, 10.0.0.1"},
    )
    assert client_ip(proxy_req, trusted_proxies=["10.0.0.0/8"]) == "203.0.113.5"

    # Eviction caps tracked keys.
    limiter = RateLimiter(max_keys=100)
    for idx in range(160):
        limiter.check(f"key-{idx}", limit=5, window_seconds=60)
    assert limiter.tracked_key_count() <= 100


def test_doctor_case_insensitive_slots_holidays_breaks_and_status_transitions():
    with TestClient(app) as client:
        _, _, staff_token = _create_user(Role.staff, name="Sched Staff")
        _, _, p1_token = _create_user(Role.patient, name="Patient One")
        _, _, p2_token = _create_user(Role.patient, name="Patient Two")
        sh = {"Authorization": f"Bearer {staff_token}"}
        p1h = {"Authorization": f"Bearer {p1_token}"}
        p2h = {"Authorization": f"Bearer {p2_token}"}

        doctor_mixed = f"Dr. Case {uuid4().hex[:6]}"
        doctor_lower = doctor_mixed.lower()
        assert normalize_doctor_key(f"  {doctor_mixed}  ") == doctor_lower

        future_day = (datetime.now(timezone.utc) + timedelta(days=10)).replace(hour=10, minute=0, second=0, microsecond=0)
        date_str = future_day.strftime("%Y-%m-%d")

        # Book with mixed case, attempt duplicate with lowercase -> MUST return 409.
        b1 = client.post("/api/appointments", headers=p1h, json={"doctor": doctor_mixed, "starts_at": future_day.isoformat()})
        assert b1.status_code == 201
        b2 = client.post("/api/appointments", headers=p2h, json={"doctor": doctor_lower, "starts_at": future_day.isoformat()})
        assert b2.status_code == 409

        # Cross-patient isolation: p2 cannot cancel or reschedule p1's appointment.
        appt_id = b1.json()["id"]
        assert client.patch(f"/api/appointments/{appt_id}/cancel", headers=p2h).status_code == 404
        assert client.patch(f"/api/appointments/{appt_id}/reschedule", headers=p2h, json={"starts_at": (future_day + timedelta(hours=2)).isoformat()}).status_code == 404

        # Add clinic holiday for date_str -> booking blocked with 422.
        holiday = client.post(
            "/api/admin/availability/exceptions",
            headers=sh,
            json={"all_providers": True, "exception_date": date_str, "reason": "Public holiday"},
        )
        assert holiday.status_code == 201
        blocked = client.post("/api/appointments", headers=p2h, json={"doctor": doctor_mixed, "starts_at": (future_day + timedelta(hours=3)).isoformat()})
        assert blocked.status_code == 422
        assert client.delete(f"/api/admin/availability/exceptions/{holiday.json()['id']}", headers=sh).status_code == 204

        # Add partial break window 12:00-13:00 UTC -> 12:30 blocked, 14:00 allowed.
        brk = client.post(
            "/api/admin/availability/exceptions",
            headers=sh,
            json={"doctor": doctor_mixed, "exception_date": date_str, "start_time": "12:00", "end_time": "13:00", "reason": "Lunch"},
        )
        assert brk.status_code == 201
        assert client.post("/api/appointments", headers=p2h, json={"doctor": doctor_lower, "starts_at": future_day.replace(hour=12, minute=30).isoformat()}).status_code == 422
        assert client.post("/api/appointments", headers=p2h, json={"doctor": doctor_lower, "starts_at": future_day.replace(hour=14, minute=0).isoformat()}).status_code == 201

        # Valid status transitions: pending -> confirmed -> completed; completed -> confirmed MUST fail (409).
        assert client.patch(f"/api/admin/appointments/{appt_id}/status", headers=sh, json={"status": "confirmed"}).status_code == 200
        assert client.patch(f"/api/admin/appointments/{appt_id}/status", headers=sh, json={"status": "completed"}).status_code == 200
        assert client.patch(f"/api/admin/appointments/{appt_id}/status", headers=sh, json={"status": "confirmed"}).status_code == 409


def test_faq_edit_toggle_citations_persisted_and_csv_sanitization():
    assert sanitize_csv_cell("=CMD|' /C calc'!A0").startswith("'")
    assert sanitize_csv_cell("+1+1").startswith("'")
    assert sanitize_csv_cell("normal text") == "normal text"

    with TestClient(app) as client:
        _, _, admin_token = _create_user(Role.admin, name="FAQ Admin")
        _, _, pat_token = _create_user(Role.patient, name="Cite Patient")
        _, _, other_pat_token = _create_user(Role.patient, name="Other Patient")
        ah = {"Authorization": f"Bearer {admin_token}"}
        ph = {"Authorization": f"Bearer {pat_token}"}
        oh = {"Authorization": f"Bearer {other_pat_token}"}

        faq = client.post("/api/admin/faqs", headers=ah, json={"question": "What are the lab testing fees?", "answer": "Standard panel is $40."})
        assert faq.status_code == 201
        fid = faq.json()["id"]

        # Chat matches FAQ and persists citation in stored messages.
        res = client.post("/api/chat", headers=ph, json={"text": "What are the lab testing fees?"})
        assert res.status_code == 200
        assert res.json()["sources"] == ["Approved clinic FAQ"]
        cid = res.json()["conversation_id"]
        msgs = client.get(f"/api/conversations/{cid}/messages", headers=ph).json()
        assert any(m["sources"] == ["Approved clinic FAQ"] for m in msgs)

        # Cross-patient isolation: other patient cannot read messages.
        assert client.get(f"/api/conversations/{cid}/messages", headers=oh).status_code == 404

        # Edit FAQ and disable it -> disappears from public list.
        updated = client.patch(f"/api/admin/faqs/{fid}", headers=ah, json={"answer": "Standard panel is $45.", "active": False})
        assert updated.status_code == 200 and updated.json()["active"] is False
        assert not any(f["id"] == fid for f in client.get("/api/faqs").json())
        assert any(f["id"] == fid for f in client.get("/api/admin/faqs", headers=ah).json())

        # Audit log CSV export & analytics export return valid CSV headers.
        csv_audit = client.get("/api/admin/audit-logs/export", headers=ah)
        assert csv_audit.status_code == 200 and "text/csv" in csv_audit.headers["content-type"]
        csv_analytics = client.get("/api/analytics/export", headers=ah)
        assert csv_analytics.status_code == 200 and "handoff_rate_percent" in csv_analytics.text
        notif = client.get("/api/notifications", headers=ah)
        assert notif.status_code == 200 and "items" in notif.json()


def test_docx_zip_bomb_and_unnormalized_vector_similarity(tmp_path, monkeypatch):
    # Zip missing word/document.xml rejected.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("hello.txt", "not a docx")
    with pytest.raises(ValueError):
        rag.validate_docx_bytes(buf.getvalue())

    # Oversized uncompressed limit rejected.
    monkeypatch.setattr(rag.settings, "rag_max_zip_uncompressed_mb", 1)
    bomb_buf = io.BytesIO()
    with zipfile.ZipFile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", "A" * (2 * 1024 * 1024))
    with pytest.raises(ValueError, match="uncompressed"):
        rag.validate_docx_bytes(bomb_buf.getvalue())

    # Cosine normalization preserves similarity for scaled unnormalized vectors.
    v1 = rag._normalize_vector([10.0, 0.0, 0.0, 0.0])
    v2 = rag._normalize_vector([1.0, 0.0, 0.0, 0.0])
    assert v1 == v2
    assert rag._distance_to_similarity(0.0, "cosine") == 1.0


def test_whatsapp_unsupported_message_and_invalid_signature_audited(monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_app_secret", "secret-phase4")
    with TestClient(app) as client:
        _, _, admin_token = _create_user(Role.admin, name="WA Audit Admin")
        ah = {"Authorization": f"Bearer {admin_token}"}

        # Invalid signature rejected and audited.
        bad = client.post("/api/whatsapp/webhook", content=b"{}", headers={"X-Hub-Signature-256": "sha256=deadbeef"})
        assert bad.status_code == 403
        logs = client.get("/api/admin/audit-logs?action=whatsapp.webhook_invalid_signature", headers=ah).json()
        assert len(logs) >= 1

        # Unsupported non-text message logged as status="unsupported".
        msg_id = f"wamid-img-{uuid4().hex[:8]}"
        payload = {"entry": [{"changes": [{"value": {"messages": [{"from": "923001112233", "id": msg_id, "type": "image"}]}}]}]}
        body = json.dumps(payload, separators=(",", ":")).encode()
        sig = "sha256=" + hmac.new(b"secret-phase4", body, hashlib.sha256).hexdigest()
        res = client.post("/api/whatsapp/webhook", content=body, headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"})
        assert res.status_code == 200 and res.json()["queued"] is True
        with SessionLocal() as db:
            ev = db.get(WhatsAppWebhookEvent, msg_id)
            assert ev is not None and ev.status == "unsupported"


def test_alembic_0002_to_0003_upgrade_preserves_existing_rows(tmp_path):
    db_path = tmp_path / "upgrade0002.sqlite3"
    backend_dir = Path(__file__).resolve().parents[1] / "backend"
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")

    command.upgrade(cfg, "0002_phase3_security")
    eng = create_engine(f"sqlite:///{db_path.as_posix()}")
    with eng.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO users (name,email,password_hash,role,active,email_verified,auth_version) VALUES ('Legacy','legacy@example.com','hash','patient',1,1,0)"
        )
        conn.exec_driver_sql(
            "INSERT INTO appointments (patient_id,doctor,starts_at,status,reason) VALUES (1,'Dr. Legacy','2027-01-01 10:00:00','pending','Checkup')"
        )
    command.upgrade(cfg, "head")
    with eng.connect() as conn:
        row = conn.exec_driver_sql("SELECT doctor, doctor_key FROM appointments WHERE id=1").fetchone()
        assert row == ("Dr. Legacy", "dr. legacy")
    assert "doctor_exceptions" in inspect(eng).get_table_names()
    eng.dispose()
