import os
import smtplib
import ssl
from pathlib import Path

from dotenv import load_dotenv


load_dotenv(Path(__file__).resolve().parent / ".env")
username = os.getenv("MAIL_USERNAME")
password = os.getenv("MAIL_PASSWORD")

if not username or not password:
    raise SystemExit("Set MAIL_USERNAME and MAIL_PASSWORD in .env before running this script.")

try:
    with smtplib.SMTP(os.getenv("MAIL_SERVER", "smtp.gmail.com"), 587, timeout=15) as server:
        server.ehlo()
        server.starttls(context=ssl.create_default_context())
        server.ehlo()
        server.login(username, password)
    print("SMTP authentication succeeded.")
except (OSError, smtplib.SMTPException) as exc:
    raise SystemExit(f"SMTP connection failed: {exc}") from exc
