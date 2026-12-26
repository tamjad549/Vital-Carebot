"""Minimal Meta WhatsApp Cloud API client; no credentials are bundled."""
from typing import Any

import httpx

from .config import settings


def configured() -> bool:
    return bool(
        settings.whatsapp_access_token
        and settings.whatsapp_phone_number_id
        and settings.whatsapp_app_secret
        and settings.whatsapp_verify_token
    )


def send_text(recipient: str, text: str) -> str:
    if not settings.whatsapp_access_token or not settings.whatsapp_phone_number_id:
        raise RuntimeError("WhatsApp Cloud API credentials are not configured")
    url = f"https://graph.facebook.com/{settings.whatsapp_graph_version}/{settings.whatsapp_phone_number_id}/messages"
    try:
        response = httpx.post(
            url,
            headers={"Authorization": f"Bearer {settings.whatsapp_access_token}"},
            json={
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": recipient,
                "type": "text",
                "text": {"preview_url": False, "body": text[:4000]},
            },
            timeout=httpx.Timeout(15.0, connect=5.0),
        )
    except httpx.TimeoutException as exc:
        raise TimeoutError("WhatsApp API request timed out") from exc
    if response.is_error:
        if getattr(response, "status_code", None) == 429:
            raise RuntimeError("WhatsApp API rate limit exceeded")
        raise RuntimeError(f"WhatsApp send failed with HTTP {response.status_code}")
    result: dict[str, Any] = response.json()
    messages = result.get("messages") or []
    if not messages or not messages[0].get("id"):
        raise RuntimeError("WhatsApp did not confirm the outgoing message")
    return str(messages[0]["id"])


def incoming_text_messages(payload: dict[str, Any]):
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            for message in value.get("messages", []):
                msg_id = message.get("id")
                sender = message.get("from")
                if not msg_id or not sender:
                    continue
                msg_type = str(message.get("type", "unknown"))[:24]
                if msg_type == "text":
                    yield {
                        "wa_id": str(sender),
                        "message_id": str(msg_id),
                        "text": str(message.get("text", {}).get("body", ""))[:4000],
                    }
                else:
                    yield {
                        "unsupported_event": True,
                        "wa_id": str(sender),
                        "message_id": str(msg_id),
                        "message_type": msg_type,
                    }
            for status in value.get("statuses", []):
                if status.get("id") and status.get("status"):
                    errors = status.get("errors") or []
                    error = errors[0] if errors and isinstance(errors[0], dict) else {}
                    error_data = error.get("error_data") or {}
                    error_detail = (
                        error_data.get("details")
                        or error.get("message")
                        or error.get("title")
                        or (f"Meta error code: {error['code']}" if error.get("code") else "")
                    )
                    yield {
                        "status_event": True,
                        "message_id": str(status["id"]),
                        "status": str(status["status"])[:24],
                        "wa_id": str(status.get("recipient_id", "")),
                        "last_error": str(error_detail)[:160] or None,
                    }
