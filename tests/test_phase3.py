"""Phase 3 regression tests: migrations, security, audit logs, WhatsApp, availability, rescheduling."""
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect

from app.config import Settings, validate_production_settings
from app.main import (
    AuditLog,
    Role,
    SessionLocal,
    User,
    WhatsAppContact,
    WhatsAppWebhookEvent,
    app,
    password_hash,
    settings,
    token_for,
)
from app.security import rate_limiter


def _create_user(role: Role, active: bool = True, name: str = "Test User") -> tuple[int, str, str]:
    email = f"{role.value}-{uuid4().hex}@example.com"
    with SessionLocal() as db:
        user = User(
            name=name,
            email=email,
            password_hash=password_hash.hash("secure-password-123"),
            role=role,
            active=active,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return user.id, email, token_for(user)


def test_alembic_migrations_upgrade_downgrade_and_preserve_indexes(tmp_path):
    db_path = tmp_path / "migrated.sqlite3"
    backend_dir = Path(__file__).resolve().parents[1] / "backend"
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")

    command.upgrade(cfg, "head")
    eng = create_engine(f"sqlite:///{db_path.as_posix()}")
    inspector = inspect(eng)
    tables = set(inspector.get_table_names())
    assert {
        "users",
        "appointments",
        "conversations",
        "messages",
        "faqs",
        "knowledge_documents",
        "whatsapp_contacts",
        "whatsapp_webhook_events",
        "one_time_tokens",
        "refresh_tokens",
        "audit_logs",
        "doctor_availability",
    }.issubset(tables)
    appt_indexes = {idx["name"] for idx in inspector.get_indexes("appointments")}
    assert "uq_active_doctor_key_slot" in appt_indexes
    wa_cols = {col["name"] for col in inspector.get_columns("whatsapp_webhook_events")}
    assert "last_error" in wa_cols
    assert "attempt_count" in wa_cols
    msg_cols = {col["name"] for col in inspector.get_columns("messages")}
    assert "sources" in msg_cols
    assert "doctor_exceptions" in tables

    command.downgrade(cfg, "base")
    inspector_after_down = inspect(eng)
    assert "refresh_tokens" not in inspector_after_down.get_table_names()
    assert "doctor_exceptions" not in inspector_after_down.get_table_names()
    assert "users" not in inspector_after_down.get_table_names()

    command.upgrade(cfg, "head")
    assert "audit_logs" in inspect(eng).get_table_names()
    eng.dispose()


def test_production_settings_reject_weak_secret_and_wildcard_cors():
    with pytest.raises(RuntimeError):
        validate_production_settings(
            Settings(app_env="production", secret_key="short", frontend_origins="https://clinic.example", auto_create_tables=False, allow_unverified_login=True)
        )
    with pytest.raises(RuntimeError):
        validate_production_settings(
            Settings(app_env="production", secret_key="x" * 40, frontend_origins="*", auto_create_tables=False, allow_unverified_login=True)
        )
    with pytest.raises(RuntimeError):
        validate_production_settings(
            Settings(app_env="production", secret_key="x" * 40, frontend_origins="https://clinic.example", auto_create_tables=True, allow_unverified_login=True)
        )
    with pytest.raises(RuntimeError):
        validate_production_settings(
            Settings(app_env="production", secret_key="x" * 40, frontend_origins="https://clinic.example", auto_create_tables=False, allow_unverified_login=False)
        )
    # Valid config passes.
    validate_production_settings(
        Settings(
            app_env="production",
            secret_key="x" * 40,
            frontend_origins="https://clinic.example",
            auto_create_tables=False,
            email_smtp_host="smtp.clinic.example",
            email_from="noreply@clinic.example",
        )
    )


def test_refresh_token_rotation_reuse_detection_and_origin_check():
    with TestClient(app) as client:
        _, email, _ = _create_user(Role.patient, name="Rotate Patient")
        # Browser login must NOT expose refresh_token in JSON.
        browser_login = client.post("/api/auth/login", json={"email": email, "password": "secure-password-123"})
        assert browser_login.status_code == 200
        assert "refresh_token" not in browser_login.json()
        assert "vc_refresh" in browser_login.cookies
        assert "vc_access" in browser_login.cookies
        assert "vc_csrf" in browser_login.cookies
        assert browser_login.headers.get("X-Content-Type-Options") == "nosniff"
        assert browser_login.headers.get("X-Frame-Options") == "DENY"
        assert "no-store" in browser_login.headers.get("Cache-Control", "")

        # Explicit API-client login supports refresh_token in JSON for non-browser tests.
        login = client.post(
            "/api/auth/login",
            json={"email": email, "password": "secure-password-123"},
            headers={"X-Auth-Client": "api"},
        )
        assert login.status_code == 200
        old_refresh = login.json()["refresh_token"]

        # Disallowed Origin on cookie-based refresh is rejected (CSRF protection).
        bad_origin = client.post("/api/auth/refresh", headers={"Origin": "https://evil.example"})
        assert bad_origin.status_code == 403

        # Valid refresh rotates token and returns new pair.
        rotated = client.post("/api/auth/refresh", json={"refresh_token": old_refresh}, headers={"X-Auth-Client": "api"})
        assert rotated.status_code == 200
        new_access = rotated.json()["access_token"]
        new_refresh = rotated.json()["refresh_token"]
        assert new_refresh != old_refresh

        # Reusing old refresh token triggers replay protection and revokes all sessions.
        reused = client.post("/api/auth/refresh", json={"refresh_token": old_refresh})
        assert reused.status_code == 401
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {new_access}"}).status_code == 401
        assert client.post("/api/auth/refresh", json={"refresh_token": new_refresh}).status_code == 401


def test_rate_limiting_blocks_login_bursts(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_auth_per_minute", 3)
    rate_limiter.reset()
    with TestClient(app) as client:
        email = f"rl-{uuid4().hex}@example.com"
        for _ in range(3):
            res = client.post("/api/auth/login", json={"email": email, "password": "wrong-password"})
            assert res.status_code == 401
        blocked = client.post("/api/auth/login", json={"email": email, "password": "wrong-password"})
        assert blocked.status_code == 429
        assert int(blocked.headers["Retry-After"]) >= 1


def test_admin_user_status_integration_status_and_audit_logs():
    with TestClient(app) as client:
        admin_id, _, admin_token = _create_user(Role.admin, name="Chief Admin")
        staff_id, _, staff_token = _create_user(Role.staff, name="Nurse Staff")
        patient_id, patient_email, patient_token = _create_user(Role.patient, name="Status Patient")
        admin_headers = {"Authorization": f"Bearer {admin_token}"}
        staff_headers = {"Authorization": f"Bearer {staff_token}"}
        patient_headers = {"Authorization": f"Bearer {patient_token}"}

        # Non-admins cannot access admin audit logs, integration status, or user deactivation.
        assert client.get("/api/admin/audit-logs", headers=staff_headers).status_code == 403
        assert client.get("/api/admin/audit-logs", headers=patient_headers).status_code == 403
        assert client.get("/api/admin/integrations/status", headers=staff_headers).status_code == 403
        assert client.patch(f"/api/admin/users/{patient_id}/status", headers=staff_headers, json={"active": False}).status_code == 403

        # Admin cannot deactivate themselves.
        assert client.patch(f"/api/admin/users/{admin_id}/status", headers=admin_headers, json={"active": False}).status_code == 409

        # Deactivating a patient revokes existing tokens and blocks login.
        deact = client.patch(f"/api/admin/users/{patient_id}/status", headers=admin_headers, json={"active": False})
        assert deact.status_code == 200 and deact.json()["active"] is False
        assert client.get("/api/auth/me", headers=patient_headers).status_code == 401
        assert client.post("/api/auth/login", json={"email": patient_email, "password": "secure-password-123"}).status_code == 403

        # Reactivating restores login access.
        react = client.patch(f"/api/admin/users/{patient_id}/status", headers=admin_headers, json={"active": True})
        assert react.status_code == 200 and react.json()["active"] is True
        assert client.post("/api/auth/login", json={"email": patient_email, "password": "secure-password-123"}).status_code == 200

        # Integration status exposes booleans only (never secrets).
        status = client.get("/api/admin/integrations/status", headers=admin_headers).json()
        assert set(status.keys()) == {"database", "ai_rag", "email", "whatsapp", "rate_limiting"}
        serialized = json.dumps(status)
        assert "secret" not in serialized.lower() or "webhook_secret_set" in serialized.lower()

        # Audit logs record sensitive actions and never contain passwords.
        logs = client.get("/api/admin/audit-logs?action=user.", headers=admin_headers).json()
        actions = {row["action"] for row in logs}
        assert {"user.deactivated", "user.activated"}.issubset(actions)
        assert all("secure-password-123" not in row["detail"] for row in logs)


def test_whatsapp_failed_processing_retries_and_contact_management(monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_app_secret", "test-secret-phase3")
    monkeypatch.setattr(settings, "whatsapp_access_token", "")
    monkeypatch.setattr(settings, "whatsapp_phone_number_id", "")

    with TestClient(app) as client:
        _, _, admin_token = _create_user(Role.admin, name="WA Admin")
        patient_id, _, _ = _create_user(Role.patient, name="WA Patient")
        admin_headers = {"Authorization": f"Bearer {admin_token}"}
        wa_id = f"wa_{uuid4().hex[:10]}"

        link = client.post("/api/admin/whatsapp/contacts", headers=admin_headers, json={"wa_id": wa_id, "patient_id": patient_id})
        assert link.status_code == 201
        contacts = client.get("/api/admin/whatsapp/contacts", headers=admin_headers).json()
        assert any(c["wa_id"] == wa_id and c["patient_name"] == "WA Patient" for c in contacts)

        # Simulate a transient failure during chat processing: event must be marked failed, NOT processed.
        import app.main as main_mod
        real_chat = main_mod._process_chat_message
        calls = {"count": 0}

        def flaky_chat(data, user, db):
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("transient error")
            return real_chat(data, user, db)

        monkeypatch.setattr(main_mod, "_process_chat_message", flaky_chat)
        msg_id = f"wamid-retry-{uuid4().hex[:8]}"
        payload = {"entry": [{"changes": [{"value": {"messages": [{"from": wa_id, "id": msg_id, "type": "text", "text": {"body": "Need clinic staff"}}]}}]}]}
        body = json.dumps(payload, separators=(",", ":")).encode()
        sig = "sha256=" + hmac.new(b"test-secret-phase3", body, hashlib.sha256).hexdigest()

        first = client.post("/api/whatsapp/webhook", content=body, headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"})
        assert first.status_code == 200 and first.json()["accepted"] is True
        with SessionLocal() as db:
            ev = db.get(WhatsAppWebhookEvent, msg_id)
            assert ev.status == "failed" and ev.last_error == "RuntimeError" and ev.attempt_count == 1

        # Redelivery of a failed event retries cleanly and records outbound not_configured honestly.
        second = client.post("/api/whatsapp/webhook", content=body, headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"})
        assert second.status_code == 200 and second.json()["accepted"] is True
        events = client.get("/api/admin/whatsapp/events", headers=admin_headers).json()
        assert any(e["message_id"] == msg_id and e["status"] == "processed" and e["attempt_count"] == 2 for e in events)
        assert any(e["wa_id"] == wa_id and e["direction"] == "outbound" and e["status"] == "not_configured" for e in events)

        # Staff reply honestly reports whatsapp_delivered=False when credentials are absent.
        with SessionLocal() as db:
            conv_id = db.get(WhatsAppContact, wa_id).conversation_id
        assert client.post(f"/api/conversations/{conv_id}/accept", headers=admin_headers).status_code == 200
        reply = client.post(f"/api/conversations/{conv_id}/messages", headers=admin_headers, json={"text": "Hello from clinic"})
        assert reply.status_code == 201
        assert reply.json()["whatsapp_delivered"] is False

        # Admin can unlink contact.
        assert client.delete(f"/api/admin/whatsapp/contacts/{wa_id}", headers=admin_headers).status_code == 204
        assert not any(c["wa_id"] == wa_id for c in client.get("/api/admin/whatsapp/contacts", headers=admin_headers).json())


def test_doctor_availability_and_appointment_rescheduling():
    with TestClient(app) as client:
        _, _, staff_token = _create_user(Role.staff, name="Schedule Staff")
        _, _, p1_token = _create_user(Role.patient, name="Patient A")
        _, _, p2_token = _create_user(Role.patient, name="Patient B")
        staff_headers = {"Authorization": f"Bearer {staff_token}"}
        p1_headers = {"Authorization": f"Bearer {p1_token}"}
        p2_headers = {"Authorization": f"Bearer {p2_token}"}

        doctor = f"Dr. Avail {uuid4().hex[:6]}"
        # Pick a future Monday at 10:00 UTC.
        now = datetime.now(timezone.utc)
        days_ahead = (0 - now.weekday()) % 7 or 7
        monday_10 = (now + timedelta(days=days_ahead)).replace(hour=10, minute=0, second=0, microsecond=0)
        monday_18 = monday_10.replace(hour=18, minute=0)
        monday_11 = monday_10.replace(hour=11, minute=0)

        # Configure Monday 09:00-17:00 UTC window.
        rule = client.post("/api/admin/availability", headers=staff_headers, json={"doctor": doctor, "day_of_week": 0, "start_time": "09:00", "end_time": "17:00"})
        assert rule.status_code == 201
        assert client.get(f"/api/doctors/availability?doctor={doctor}", headers=p1_headers).status_code == 200

        # Booking outside window fails with 422.
        outside = client.post("/api/appointments", headers=p1_headers, json={"doctor": doctor, "starts_at": monday_18.isoformat(), "reason": "Late"})
        assert outside.status_code == 422

        # Booking inside window succeeds.
        booked = client.post("/api/appointments", headers=p1_headers, json={"doctor": doctor, "starts_at": monday_10.isoformat(), "reason": "Checkup"})
        assert booked.status_code == 201
        appt_id = booked.json()["id"]

        # Staff confirms appointment.
        assert client.patch(f"/api/admin/appointments/{appt_id}/status", headers=staff_headers, json={"status": "confirmed"}).status_code == 200

        # Another patient books 11:00 UTC.
        second = client.post("/api/appointments", headers=p2_headers, json={"doctor": doctor, "starts_at": monday_11.isoformat(), "reason": "Followup"})
        assert second.status_code == 201

        # Rescheduling onto an occupied slot returns 409; outside availability returns 422.
        assert client.patch(f"/api/appointments/{appt_id}/reschedule", headers=p1_headers, json={"starts_at": monday_11.isoformat()}).status_code == 409
        assert client.patch(f"/api/appointments/{appt_id}/reschedule", headers=p1_headers, json={"starts_at": monday_18.isoformat()}).status_code == 422

        # Valid reschedule by patient moves to 12:00 UTC and resets status from confirmed -> pending.
        monday_12 = monday_10.replace(hour=12, minute=0)
        rescheduled = client.patch(f"/api/appointments/{appt_id}/reschedule", headers=p1_headers, json={"starts_at": monday_12.isoformat()})
        assert rescheduled.status_code == 200
        assert rescheduled.json()["status"] == "pending"

        # Original 10:00 slot is now free to book again.
        assert client.post("/api/appointments", headers=p2_headers, json={"doctor": doctor, "starts_at": monday_10.isoformat(), "reason": "Open slot"}).status_code == 201

        # Clean up rule.
        assert client.delete(f"/api/admin/availability/{rule.json()['id']}", headers=staff_headers).status_code == 204


def test_root_endpoint_and_public_registration_cannot_escalate_role():
    with TestClient(app) as client:
        root = client.get("/")
        assert root.status_code == 200
        assert root.json()["service"] == "Vital CareBot API"
        assert root.json()["health"] == "/api/health"

        # Attempting to inject admin or staff role on public signup must always create a patient.
        for attempted_role in ("admin", "staff"):
            email = f"signup-{attempted_role}-{uuid4().hex}@example.com"
            created = client.post(
                "/api/auth/register",
                json={"name": "Role Test", "email": email, "password": "secure-password-123", "role": attempted_role},
            )
            assert created.status_code == 201
            assert created.json()["role"] == "patient"
            login = client.post("/api/auth/login", json={"email": email, "password": "secure-password-123"})
            assert login.status_code == 200
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
            assert client.get("/api/auth/me", headers=headers).json()["role"] == "patient"
            assert client.post(
                "/api/admin/staff",
                headers=headers,
                json={"name": "Sneaky Staff", "email": f"sneaky-{uuid4().hex}@example.com", "password": "secure-password-123"},
            ).status_code == 403
