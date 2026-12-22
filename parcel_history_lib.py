"""Shared helpers and pure logic for Genealogy_Update.py and
Parcel_History_Attributed_Update.py.

No arcpy import here, so everything in this module can be tested with plain pytest.
"""
import datetime
import logging
import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import pandas as pd


def clean_apn(value) -> str | None:
    """Return the APN as a stripped string, or None for null, NaN, or blank."""
    if value is None or (pd.api.types.is_scalar(value) and pd.isna(value)):
        return None
    return str(value).strip() or None


def load_credentials(path: str) -> dict[str, str]:
    """Read key=value lines; blank lines and lines without '=' are skipped."""
    creds = {}
    with open(path, "r") as f:
        for line in f:
            line = line.strip()
            if not line or "=" not in line:
                continue
            key, value = line.split("=", 1)
            creds[key.strip()] = value.strip()
    return creds


def get_logger(name: str, log_dir: str = "logs") -> logging.Logger:
    """Logger that writes to the console and a timestamped file in log_dir."""
    os.makedirs(log_dir, exist_ok=True)
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    handlers = [
        logging.StreamHandler(),
        logging.FileHandler(os.path.join(log_dir, f"{name}_{stamp}.log"), encoding="utf-8"),
    ]
    for handler in handlers:
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger


def dated_output_path(stem: str, out_dir: str = "outputs",
                      today: datetime.date | None = None) -> str:
    """Return <out_dir>/<stem>_<YYYY-MM-DD>.csv, creating out_dir."""
    os.makedirs(out_dir, exist_ok=True)
    today = today or datetime.date.today()
    return os.path.join(out_dir, f"{stem}_{today:%Y-%m-%d}.csv")


def send_email(subject: str, body: str, receiver: str,
               sender: str = "infosys@trpa.org") -> None:
    """Email a result. A mail problem is logged and never raised."""
    try:
        msg = MIMEMultipart()
        msg["From"] = sender
        msg["To"] = receiver
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))
        with smtplib.SMTP("mail.smtp2go.com", 25) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.sendmail(sender, receiver, msg.as_string())
        logging.getLogger(__name__).info("Email sent to %s", receiver)
    except Exception as e:
        logging.getLogger(__name__).warning("Could not send email: %s", e)
