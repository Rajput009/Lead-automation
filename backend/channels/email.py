"""Submit a plain-text email over authenticated SMTP with implicit TLS."""
from email.message import EmailMessage
import smtplib
import ssl

from .base import Message


class Email:
    name = "smtp"

    def __init__(self, host, port, username, password, sender):
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.sender = sender

    def send(self, message: Message) -> str:
        mail = EmailMessage()
        mail["From"] = self.sender
        mail["To"] = message.recipient
        mail["Subject"] = message.subject
        mail["Message-ID"] = f"<{message.id}@{self.sender.rsplit('@', 1)[1]}>"
        mail.set_content(message.body)
        with smtplib.SMTP_SSL(self.host, self.port, timeout=8, context=ssl.create_default_context()) as smtp:
            smtp.login(self.username, self.password)
            smtp.send_message(mail)
        return str(mail["Message-ID"])
