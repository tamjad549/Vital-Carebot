import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from app.main import Appointment, SessionLocal, User, Role, app, password_hash, settings, token_for


def test_patient_registration_login_and_private_appointments():
    with TestClient(app) as client:
        email = f"patient-{uuid4().hex}@example.com"
        response = client.post("/api/auth/register", json={"name":"Test Patient", "email":email, "password":"test-password-123"})
        assert response.status_code == 201
        login = client.post("/api/auth/login", json={"email":email,"password":"test-password-123"})
        assert login.status_code == 200
        token = login.json()["access_token"]
        headers = {"Authorization":f"Bearer {token}"}
        assert client.get("/api/auth/me", headers=headers).json()["role"] == "patient"
        assert client.get("/api/analytics", headers=headers).status_code == 403
        # Verify unauthenticated client (no Bearer header and no HttpOnly cookie) is rejected.
        with TestClient(app) as anon:
            assert anon.get("/api/appointments").status_code == 401
        # Logged-in client succeeds using HttpOnly access cookie as well.
        assert client.get("/api/appointments").status_code == 200
        chat = client.post("/api/chat", headers=headers, json={"text":"Please tell me the moon schedule"})
        assert chat.status_code == 200
        assert chat.json()["handoff"] is True
        follow_up = client.post("/api/chat", headers=headers, json={"text":"Any update?", "conversation_id":chat.json()["conversation_id"]})
        assert follow_up.status_code == 409


def test_health_is_live():
    with TestClient(app) as client:
        result = client.get("/api/health")
        assert result.status_code == 200
        assert result.json()["database"] == "connected"


def test_admin_document_validation_and_pending_configuration():
    with TestClient(app) as client:
        with SessionLocal() as db:
            email = f"admin-{uuid4().hex}@example.com"
            admin = User(name="Test Admin", email=email, password_hash=password_hash.hash("test-password-123"), role=Role.admin)
            db.add(admin)
            db.commit()
            db.refresh(admin)
            from app.main import token_for
            headers = {"Authorization":f"Bearer {token_for(admin)}"}
        bad = client.post("/api/admin/knowledge", headers=headers, files={"upload":("notes.txt",b"not a supported format","text/plain")})
        assert bad.status_code == 415
        pending = client.post("/api/admin/knowledge", headers=headers, files={"upload":("clinic.pdf",b"%PDF-1.7 test fixture","application/pdf")})
        assert pending.status_code == 201
        assert pending.json()["status"] == "pending_configuration"
        assert pending.json()["chunk_count"] == 0
        deleted = client.delete(f"/api/admin/knowledge/{pending.json()['id']}", headers=headers)
        assert deleted.status_code == 204


def test_staff_handoff_accept_reply_resolve_and_ownership():
    with TestClient(app) as client:
        admin_email = f"admin-{uuid4().hex}@example.com"
        with SessionLocal() as db:
            admin = User(name="Test Admin", email=admin_email, password_hash=password_hash.hash("test-password-123"), role=Role.admin)
            db.add(admin)
            db.commit()
            db.refresh(admin)
            from app.main import token_for
            admin_token = token_for(admin)

        staff = client.post("/api/admin/staff", headers={"Authorization":f"Bearer {admin_token}"}, json={"name":"Staff One","email":f"staff-{uuid4().hex}@example.com","password":"staff-password-123"})
        staff_two = client.post("/api/admin/staff", headers={"Authorization":f"Bearer {admin_token}"}, json={"name":"Staff Two","email":f"staff-{uuid4().hex}@example.com","password":"staff-password-456"})
        assert staff.status_code == 201 and staff_two.status_code == 201
        staff_login = client.post("/api/auth/login", json={"email":staff.json()["email"],"password":"staff-password-123"}).json()
        staff_two_login = client.post("/api/auth/login", json={"email":staff_two.json()["email"],"password":"staff-password-456"}).json()
        staff_headers = {"Authorization":f"Bearer {staff_login['access_token']}"}
        staff_two_headers = {"Authorization":f"Bearer {staff_two_login['access_token']}"}

        patient_email = f"patient-{uuid4().hex}@example.com"
        assert client.post("/api/auth/register", json={"name":"Test Patient","email":patient_email,"password":"patient-password-123"}).status_code == 201
        patient_token = client.post("/api/auth/login", json={"email":patient_email,"password":"patient-password-123"}).json()["access_token"]
        handoff = client.post("/api/chat", headers={"Authorization":f"Bearer {patient_token}"}, json={"text":"I need a clinic staff member"}).json()
        conversation_id = handoff["conversation_id"]

        assert client.post(f"/api/conversations/{conversation_id}/accept", headers=staff_headers).status_code == 200
        assert client.post(f"/api/conversations/{conversation_id}/accept", headers=staff_two_headers).status_code == 409
        reply = client.post(f"/api/conversations/{conversation_id}/messages", headers=staff_headers, json={"text":"A member of our team will help you."})
        assert reply.status_code == 201
        patient_messages = client.get(f"/api/conversations/{conversation_id}/messages", headers={"Authorization":f"Bearer {patient_token}"}).json()
        assert any(message["body"] == "A member of our team will help you." for message in patient_messages)
        assert client.patch(f"/api/conversations/{conversation_id}/resolve", headers=staff_headers).json()["status"] == "resolved"


def test_email_verification_and_password_reset_tokens_are_single_use(monkeypatch):
    from app import email as email_service
    delivered = []
    monkeypatch.setattr(settings, "email_smtp_host", "smtp.test.invalid")
    monkeypatch.setattr(settings, "email_from", "clinic@example.invalid")
    monkeypatch.setattr(email_service, "send_security_email", lambda recipient, subject, body: delivered.append((recipient,subject,body)))

    with TestClient(app) as client:
        email = f"verify-{uuid4().hex}@example.com"
        created = client.post("/api/auth/register", json={"name":"Verified Patient","email":email,"password":"patient-password-123"})
        assert created.status_code == 201
        assert created.json()["verification_required"] is True and created.json()["verification_sent"] is True
        assert client.post("/api/auth/login", json={"email":email,"password":"patient-password-123"}).status_code == 403
        verify_token = re.search(r"verify_token=([A-Za-z0-9_-]+)", delivered[-1][2]).group(1)
        assert client.post("/api/auth/verify-email", json={"token":verify_token}).status_code == 200
        assert client.post("/api/auth/verify-email", json={"token":verify_token}).status_code == 400
        old_access = client.post("/api/auth/login", json={"email":email,"password":"patient-password-123"}).json()["access_token"]

        reset_request = client.post("/api/auth/password-reset/request", json={"email":email})
        assert reset_request.status_code == 202
        reset_token = re.search(r"reset_token=([A-Za-z0-9_-]+)", delivered[-1][2]).group(1)
        assert client.post("/api/auth/password-reset/confirm", json={"token":reset_token,"password":"new-patient-password-456"}).status_code == 200
        assert client.post("/api/auth/password-reset/confirm", json={"token":reset_token,"password":"another-password-789"}).status_code == 400
        assert client.get("/api/auth/me", headers={"Authorization":f"Bearer {old_access}"}).status_code == 401
        assert client.post("/api/auth/login", json={"email":email,"password":"new-patient-password-456"}).status_code == 200


def test_urgent_message_sets_handoff_and_skips_rag(monkeypatch):
    from app import rag

    def fail_rag(_question):
        raise AssertionError("RAG must not be called for urgent messages")

    monkeypatch.setattr(rag, "answer", fail_rag)
    with TestClient(app) as client:
        email = f"urgent-{uuid4().hex}@example.com"
        assert client.post("/api/auth/register", json={"name":"Urgent Patient","email":email,"password":"patient-password-123"}).status_code == 201
        token = client.post("/api/auth/login", json={"email":email,"password":"patient-password-123"}).json()["access_token"]
        headers = {"Authorization":f"Bearer {token}"}
        response = client.post("/api/chat", headers=headers, json={"text":"I have severe chest pain right now"})
        assert response.status_code == 200
        body = response.json()
        assert body["handoff"] is True
        assert body["status"] == "handoff"
        convs = client.get("/api/conversations", headers=headers).json()
        assert any(c["id"] == body["conversation_id"] and c["status"] == "handoff" for c in convs)


def test_faq_precedence_and_active_staff_conversation_skip_rag(monkeypatch):
    from app import rag

    rag_calls = []
    monkeypatch.setattr(rag, "answer", lambda q: (rag_calls.append(q), {"text":"RAG reply","sources":["doc.pdf"]})[1])

    with TestClient(app) as client:
        with SessionLocal() as db:
            admin = User(name="FAQ Admin", email=f"faqadmin-{uuid4().hex}@example.com", password_hash=password_hash.hash("admin-password-123"), role=Role.admin)
            staff = User(name="Assigned Staff", email=f"staffactive-{uuid4().hex}@example.com", password_hash=password_hash.hash("staff-password-123"), role=Role.staff)
            patient = User(name="History Patient", email=f"faqpat-{uuid4().hex}@example.com", password_hash=password_hash.hash("patient-password-123"), role=Role.patient)
            db.add_all([admin, staff, patient])
            db.commit()
            db.refresh(admin)
            db.refresh(staff)
            db.refresh(patient)
            admin_headers = {"Authorization":f"Bearer {token_for(admin)}"}
            staff_headers = {"Authorization":f"Bearer {token_for(staff)}"}
            patient_headers = {"Authorization":f"Bearer {token_for(patient)}"}

        faq = client.post("/api/admin/faqs", headers=admin_headers, json={"question":"What are your clinic visiting hours?","answer":"Monday to Friday, 9 AM to 5 PM."})
        assert faq.status_code == 201
        faq_reply = client.post("/api/chat", headers=patient_headers, json={"text":"What are your clinic visiting hours?"})
        assert faq_reply.status_code == 200
        assert "Monday to Friday" in faq_reply.json()["reply"]
        assert faq_reply.json()["sources"] == ["Approved clinic FAQ"]
        assert rag_calls == []

        # Request human handoff, accept as staff, then verify subsequent patient messages skip bot/RAG.
        handoff = client.post("/api/chat", headers=patient_headers, json={"text":"Please connect me with clinic staff"}).json()
        cid = handoff["conversation_id"]
        assert client.post(f"/api/conversations/{cid}/accept", headers=staff_headers).status_code == 200
        follow_up = client.post("/api/chat", headers=patient_headers, json={"text":"Thanks, I am waiting here.", "conversation_id":cid})
        assert follow_up.status_code == 200
        assert follow_up.json()["reply"] is None
        assert follow_up.json()["bot_replied"] is False
        assert follow_up.json()["status"] == "active"
        assert rag_calls == []

        # Verify sender role/name and ownership metadata.
        convs = client.get("/api/conversations", headers=staff_headers).json()
        conv_row = next(c for c in convs if c["id"] == cid)
        assert conv_row["patient_name"] == "History Patient"
        assert conv_row["assigned_staff_name"] == "Assigned Staff"
        msgs = client.get(f"/api/conversations/{cid}/messages", headers=staff_headers).json()
        assert any(m["sender_role"] == "patient" and m["sender_name"] == "History Patient" for m in msgs)
        assert any(m["sender_role"] == "bot" and m["sender_name"] == "CareBot" for m in msgs)


def test_appointment_utc_normalization_and_rebooking_after_cancel():
    with TestClient(app) as client:
        with SessionLocal() as db:
            p1 = User(name="Pat One", email=f"p1-{uuid4().hex}@example.com", password_hash=password_hash.hash("patient-password-123"), role=Role.patient)
            p2 = User(name="Pat Two", email=f"p2-{uuid4().hex}@example.com", password_hash=password_hash.hash("patient-password-123"), role=Role.patient)
            db.add_all([p1, p2])
            db.commit()
            db.refresh(p1)
            db.refresh(p2)
            h1 = {"Authorization":f"Bearer {token_for(p1)}"}
            h2 = {"Authorization":f"Bearer {token_for(p2)}"}

        slot_utc = (datetime.now(timezone.utc) + timedelta(days=5)).replace(microsecond=0, second=0, minute=0)
        slot_plus5 = slot_utc.astimezone(timezone(timedelta(hours=5)))
        doctor = f"Dr. Slot {uuid4().hex[:6]}"

        first = client.post("/api/appointments", headers=h1, json={"doctor":doctor,"starts_at":slot_utc.isoformat(),"reason":"Checkup"})
        assert first.status_code == 201
        first_id = first.json()["id"]

        # Same instant supplied with a different timezone offset must be rejected as a conflict.
        duplicate = client.post("/api/appointments", headers=h2, json={"doctor":doctor,"starts_at":slot_plus5.isoformat(),"reason":"Conflict"})
        assert duplicate.status_code == 409

        # Cancel and verify the same slot can be booked again safely.
        assert client.patch(f"/api/appointments/{first_id}/cancel", headers=h1).status_code == 200
        rebooked = client.post("/api/appointments", headers=h2, json={"doctor":doctor,"starts_at":slot_plus5.isoformat(),"reason":"Rebooked"})
        assert rebooked.status_code == 201
        with SessionLocal() as db:
            stored = db.get(Appointment, rebooked.json()["id"])
            stored_utc = stored.starts_at if stored.starts_at.tzinfo else stored.starts_at.replace(tzinfo=timezone.utc)
            assert stored_utc == slot_utc


def test_inactive_user_cannot_login():
    with TestClient(app) as client:
        email = f"inactive-{uuid4().hex}@example.com"
        with SessionLocal() as db:
            db.add(User(name="Inactive User", email=email, password_hash=password_hash.hash("patient-password-123"), role=Role.patient, active=False))
            db.commit()
        res = client.post("/api/auth/login", json={"email":email,"password":"patient-password-123"})
        assert res.status_code == 403
        assert "inactive" in res.json()["detail"].lower()


def test_settings_module_is_independent():
    from app import config, email, rag, whatsapp
    assert config.settings is email.settings
    assert config.settings is rag.settings
    assert config.settings is whatsapp.settings
