import hashlib
import hmac
import json
from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import SessionLocal, User, Role, WhatsAppContact, WhatsAppWebhookEvent, app, password_hash, settings
from app import whatsapp


def test_signed_whatsapp_inbound_is_linked_and_idempotent(monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_app_secret", "test-meta-secret")
    wa_id = "923001234567"
    with TestClient(app) as client:
        with SessionLocal() as db:
            patient = User(name="WhatsApp Patient", email=f"wa-{uuid4().hex}@example.com", password_hash=password_hash.hash("patient-password-123"), role=Role.patient)
            db.add(patient)
            db.flush()
            db.add(WhatsAppContact(wa_id=wa_id, patient_id=patient.id))
            db.commit()

        payload = {"entry":[{"changes":[{"value":{"messages":[{"from":wa_id,"id":"wamid-test-inbound-1","type":"text","text":{"body":"Please connect me with staff"}}]}}]}]}
        body = json.dumps(payload, separators=(",", ":")).encode()
        signature = "sha256=" + hmac.new(b"test-meta-secret", body, hashlib.sha256).hexdigest()
        first = client.post("/api/whatsapp/webhook", content=body, headers={"X-Hub-Signature-256":signature,"Content-Type":"application/json"})
        second = client.post("/api/whatsapp/webhook", content=body, headers={"X-Hub-Signature-256":signature,"Content-Type":"application/json"})
        assert first.status_code == 200 and first.json()["accepted"] is True and first.json()["queued"] is True
        assert second.status_code == 200 and second.json()["accepted"] is True
        with SessionLocal() as db:
            ev = db.get(WhatsAppWebhookEvent, "wamid-test-inbound-1")
            assert ev.status == "processed" and ev.attempt_count == 1


def test_whatsapp_rejects_invalid_signature(monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_app_secret", "test-meta-secret")
    with TestClient(app) as client:
        response = client.post("/api/whatsapp/webhook", content=b"{}", headers={"X-Hub-Signature-256":"sha256=bad"})
        assert response.status_code == 403


def test_whatsapp_send_uses_configured_cloud_api_values(monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_access_token", "test-token")
    monkeypatch.setattr(settings, "whatsapp_phone_number_id", "phone-id-1")
    monkeypatch.setattr(settings, "whatsapp_graph_version", "v27.0")
    captured = {}

    class FakeResponse:
        is_error = False
        def json(self):
            return {"messages":[{"id":"wamid-test-outbound-1"}]}

    def fake_post(url, **kwargs):
        captured.update(url=url, **kwargs)
        return FakeResponse()

    monkeypatch.setattr(whatsapp.httpx, "post", fake_post)
    assert whatsapp.send_text("923001234567", "Clinic reply") == "wamid-test-outbound-1"
    assert captured["url"].endswith("/v27.0/phone-id-1/messages")
    assert captured["headers"]["Authorization"] == "Bearer test-token"
    assert captured["json"]["text"]["body"] == "Clinic reply"

def test_whatsapp_webhook_verification_success(monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_verify_token", "test-verify-token")

    with TestClient(app) as client:
        response = client.get(
            "/api/whatsapp/webhook",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "test-verify-token",
                "hub.challenge": "test-challenge-123",
            },
        )

    assert response.status_code == 200
    assert response.text == "test-challenge-123"


def test_whatsapp_webhook_verification_rejects_invalid_token(monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_verify_token", "correct-token")

    with TestClient(app) as client:
        response = client.get(
            "/api/whatsapp/webhook",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "wrong-token",
                "hub.challenge": "test-challenge",
            },
        )

    assert response.status_code == 403

def test_whatsapp_parser_handles_unsupported_message_types():
    payload = {
        "entry": [{
            "changes": [{
                "value": {
                    "messages": [{
                        "from": "923001234567",
                        "id": "wamid-image-1",
                        "type": "image",
                    }]
                }
            }]
        }]
    }

    events = list(whatsapp.incoming_text_messages(payload))

    assert len(events) == 1
    assert events[0]["unsupported_event"] is True
    assert events[0]["message_type"] == "image"


def test_whatsapp_parser_handles_delivery_status_callbacks():
    payload = {
        "entry": [{
            "changes": [{
                "value": {
                    "statuses": [{
                        "id": "wamid-outbound-1",
                        "status": "delivered",
                        "recipient_id": "923001234567",
                    }]
                }
            }]
        }]
    }

    events = list(whatsapp.incoming_text_messages(payload))

    assert len(events) == 1
    assert events[0]["status_event"] is True
    assert events[0]["status"] == "delivered"
    assert events[0]["message_id"] == "wamid-outbound-1"

def test_whatsapp_failed_delivery_preserves_meta_error():
    from app.main import process_whatsapp_events
    from uuid import uuid4

    message_id = f"wamid-{uuid4().hex}"
    db = SessionLocal()
    try:
        db.add(WhatsAppWebhookEvent(
            message_id=message_id,
            wa_id="923001234567",
            direction="outbound",
            status="sent",
        ))
        db.commit()
    finally:
        db.close()

    payload = {
        "entry": [{
            "changes": [{
                "value": {
                    "statuses": [{
                        "id": message_id,
                        "status": "failed",
                        "recipient_id": "923001234567",
                        "errors": [{
                            "code": 131047,
                            "title": "Delivery failed",
                            "error_data": {"details": "Test delivery failure"}
                        }]
                    }]
                }
            }]
        }]
    }

    process_whatsapp_events(payload)

    db = SessionLocal()
    try:
        event = db.get(WhatsAppWebhookEvent, message_id)
        assert event.status == "failed"
        assert event.last_error == "Test delivery failure"
    finally:
        db.close()


def test_whatsapp_successful_delivery_clears_old_error():
    from app.main import process_whatsapp_events
    from uuid import uuid4

    message_id = f"wamid-{uuid4().hex}"
    db = SessionLocal()
    try:
        db.add(WhatsAppWebhookEvent(
            message_id=message_id,
            wa_id="923001234567",
            direction="outbound",
            status="failed",
            last_error="Previous delivery error",
        ))
        db.commit()
    finally:
        db.close()

    payload = {
        "entry": [{
            "changes": [{
                "value": {
                    "statuses": [{
                        "id": message_id,
                        "status": "delivered",
                        "recipient_id": "923001234567"
                    }]
                }
            }]
        }]
    }

    process_whatsapp_events(payload)

    db = SessionLocal()
    try:
        event = db.get(WhatsAppWebhookEvent, message_id)
        assert event.status == "delivered"
        assert event.last_error is None
    finally:
        db.close()
