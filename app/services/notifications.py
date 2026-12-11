from abc import ABC, abstractmethod
from datetime import datetime, timedelta
import json
import logging
from email.message import EmailMessage
from smtplib import SMTP_SSL
from ssl import create_default_context

import httpx

from app.config import env

from app.services.clock import iso


class NotificationProvider(ABC):
    @abstractmethod
    def send(self, key, message, severity, now):
        pass


class DashboardNotificationProvider(NotificationProvider):
    def __init__(self, repo, cooldown_minutes=60):
        self.repo = repo
        self.cooldown = timedelta(minutes=cooldown_minutes)

    def send(self, key, message, severity, now):
        prior = self.repo.get("AuditLog", key)
        if prior and now - datetime.fromisoformat(prior["at"]) < self.cooldown:
            return
        self.repo.put("AuditLog", key, iso(now), {"message": message, "severity": severity})


class LogNotificationProvider(NotificationProvider):
    def send(self, key, message, severity, now):
        level = {"critical": logging.CRITICAL, "warning": logging.WARNING}.get(severity, logging.INFO)
        logging.getLogger("notifications").log(level, json.dumps({"event": key, "message": message,
                                                                    "severity": severity, "at": iso(now)}))


class EmailNotificationProvider(NotificationProvider):
    def send(self, key, message, severity, now):
        if not all((env.smtp_host, env.smtp_from, env.smtp_to)):
            raise ValueError("Configure the SMTP host, sender and recipient")
        mail = EmailMessage()
        mail["From"], mail["To"] = env.smtp_from, env.smtp_to
        mail["Subject"] = f"Paper trading agent · {severity}"
        mail.set_content(f"{iso(now)}\n{message}")
        with SMTP_SSL(env.smtp_host, env.smtp_port, timeout=8, context=create_default_context()) as server:
            if env.smtp_username:
                server.login(env.smtp_username, env.smtp_password)
            server.send_message(mail)


class TelegramNotificationProvider(NotificationProvider):
    def send(self, key, message, severity, now):
        if not all((env.telegram_bot_token, env.telegram_chat_id)):
            raise ValueError("Configure Telegram bot token and chat ID")
        response = httpx.post(f"https://api.telegram.org/bot{env.telegram_bot_token}/sendMessage",
                              json={"chat_id": env.telegram_chat_id,
                                    "text": f"{severity.upper()} · Paper trading agent\n{message}"}, timeout=8)
        if not response.is_success:
            raise RuntimeError("Telegram notification delivery failed")


def dispatch(store, now):
    with store.transaction(write=True) as repo:
        settings = repo.settings()
        providers = {"log": LogNotificationProvider()}
        if settings.enable_email_notifications:
            providers["email"] = EmailNotificationProvider()
        if settings.enable_telegram_notifications:
            providers["telegram"] = TelegramNotificationProvider()
        jobs = []
        for row in repo.list("AuditLog", 50):
            stamp = datetime.fromisoformat(row["at"])
            if not 0 <= (now - stamp).total_seconds() <= 3600:
                continue
            for name, provider in providers.items():
                delivery = f"delivery:{name}:{row['id']}:{row['at']}"
                if repo.get("ApplicationSetting", delivery):
                    continue
                repo.put("ApplicationSetting", delivery, iso(now), {"provider": name}, "attempting")
                jobs.append((delivery, row, provider))
    for delivery, row, provider in jobs:
        error = None
        try:
            provider.send(row["id"], row["message"], row.get("severity", "info"), now)
        except Exception as exc:
            error = type(exc).__name__
            logging.getLogger("notifications").warning("Notification delivery failed (%s)", error)
        with store.transaction(write=True) as repo:
            repo.put("ApplicationSetting", delivery, iso(now), {"error": error}, "failed" if error else "sent")
