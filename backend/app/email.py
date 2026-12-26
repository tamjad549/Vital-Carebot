"""SMTP delivery for verification and recovery links; never logs token contents."""
import smtplib
import ssl
from email.message import EmailMessage

from .config import settings


def configured() -> bool:
    return bool(settings.email_smtp_host and settings.email_from)


def send_security_email(recipient: str, subject: str, body: str) -> None:
    if not configured():
        raise RuntimeError("SMTP email delivery is not configured")
    message = EmailMessage()
    message["From"] = settings.email_from
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body)
    context = ssl.create_default_context()
    if settings.email_smtp_port == 465:
        with smtplib.SMTP_SSL(settings.email_smtp_host, settings.email_smtp_port, timeout=12, context=context) as smtp:
            if settings.email_smtp_username:
                smtp.login(settings.email_smtp_username, settings.email_smtp_password)
            smtp.send_message(message)
    else:
        with smtplib.SMTP(settings.email_smtp_host, settings.email_smtp_port, timeout=12) as smtp:
            smtp.ehlo()
            smtp.starttls(context=context)
            if settings.email_smtp_username:
                smtp.login(settings.email_smtp_username, settings.email_smtp_password)
            smtp.send_message(message)
