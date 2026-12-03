"""SMTP e-mail (configured in .env; disabled until SMTP_HOST is set)."""
import smtplib
import ssl
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr

from config import settings


class MailError(Exception):
    pass


def enabled() -> bool:
    return bool(settings.smtp_host)


def send(to: list[str], subject: str, body: str, attachments=(), sender_name: str | None = None) -> None:
    """attachments: iterable of (filename, bytes, mime type). Raises MailError."""
    if not enabled():
        raise MailError("لم يتم إعداد البريد (SMTP) في الخادم")
    from_addr = settings.smtp_from or settings.smtp_user
    msg = MIMEMultipart()
    msg["From"] = formataddr((sender_name or settings.smtp_from_name or "Bayan POS", from_addr))
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    msg.attach(MIMEText(body, "plain", "utf-8"))
    for name, data, mime in attachments:
        main_, _, sub = (mime or "application/octet-stream").partition("/")
        part = MIMEApplication(data, _subtype=sub or "octet-stream")
        part.add_header("Content-Disposition", "attachment", filename=("utf-8", "", name))
        msg.attach(part)
    try:
        server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30)
        if settings.smtp_tls:
            server.starttls(context=ssl.create_default_context())
        if settings.smtp_user:
            server.login(settings.smtp_user, settings.smtp_password)
        server.sendmail(from_addr, list(to), msg.as_string())
        server.quit()
    except Exception as e:  # noqa: BLE001
        raise MailError(f"تعذّر إرسال البريد: {e}")
