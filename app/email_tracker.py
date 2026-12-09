"""IMAP email status tracker for automatic interview, rejection, and ack detection."""

from __future__ import annotations

import email
import imaplib
import re
from datetime import datetime, timedelta, timezone
from email.header import decode_header
from typing import List, Optional, Tuple

from app.config import EmailSettings
from app.models import ApplicationRecord, ApplicationStatus


FINAL_STATUSES = {
    ApplicationStatus.OFFER.value,
    ApplicationStatus.REJECTED.value,
}

STATUS_RULES: List[Tuple[str, Tuple[str, ...]]] = [
    (
        ApplicationStatus.OFFER.value,
        ("offer letter", "pleased to offer", "formal offer", "job offer", "compensation package"),
    ),
    (
        ApplicationStatus.INTERVIEW.value,
        ("schedule an interview", "interview invitation", "invite you to interview", "zoom link", "google meet", "calendly", "technical round", "hr round", "interview with"),
    ),
    (
        ApplicationStatus.ASSESSMENT.value,
        ("coding challenge", "online assessment", "technical assessment", "hackerrank", "codility", "take-home assignment"),
    ),
    (
        ApplicationStatus.REJECTED.value,
        ("unfortunately", "not moving forward", "moved forward with other candidates", "not selected", "regret to inform", "decided not to proceed", "position has been filled"),
    ),
    (
        ApplicationStatus.EMAIL_CONFIRMED.value,
        ("application received", "thank you for applying", "thanks for applying", "received your application", "application confirmation"),
    ),
]


def _decode_mime_header(value: Optional[str]) -> str:
    if not value:
        return ""
    parts = decode_header(value)
    decoded = []
    for raw, enc in parts:
        if isinstance(raw, bytes):
            decoded.append(raw.decode(enc or "utf-8", errors="ignore"))
        else:
            decoded.append(str(raw))
    return "".join(decoded)


def _extract_plain_text(msg: email.message.Message) -> str:
    if msg.is_multipart():
        chunks = []
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get("Content-Disposition") or "")
            if ctype == "text/plain" and "attachment" not in disp.lower():
                payload = part.get_payload(decode=True)
                if payload:
                    chunks.append(payload.decode(part.get_content_charset() or "utf-8", errors="ignore"))
        return "\n".join(chunks)
    payload = msg.get_payload(decode=True)
    if isinstance(payload, bytes):
        return payload.decode(msg.get_content_charset() or "utf-8", errors="ignore")
    return str(payload or "")


def classify_email_status(subject: str, body: str) -> Optional[str]:
    """Classify job application email text into a tracked ApplicationStatus."""
    combined = f"{subject}\n{body}".lower()
    for status, keywords in STATUS_RULES:
        if any(kw in combined for kw in keywords):
            return status
    return None


def match_email_to_record(
    sender: str,
    subject: str,
    body: str,
    records: List[ApplicationRecord],
) -> Optional[ApplicationRecord]:
    """Match an email message to one of the tracked job applications."""
    haystack = f"{sender} {subject} {body[:1500]}".lower()
    for rec in records:
        company = re.sub(r"\b(inc|llc|ltd|pvt|corp|gmbh|technologies|labs)\b\.?", "", rec.company.lower()).strip()
        if len(company) >= 3 and company in haystack:
            return rec
        if len(rec.title) >= 5 and rec.title.lower() in haystack:
            return rec
    return None


def sync_statuses_from_email(
    records: List[ApplicationRecord],
    email_cfg: EmailSettings,
) -> Tuple[List[ApplicationRecord], int, int, Optional[str]]:
    """Poll IMAP inbox and check expected-result deadlines.

    Returns (updated_records, emails_scanned, statuses_updated, error_msg).
    """
    now = datetime.now(timezone.utc)
    updated: List[ApplicationRecord] = []
    emails_scanned = 0
    statuses_updated = 0
    error_msg: Optional[str] = None

    # First check overdue expected result dates even if IMAP is off
    today_str = now.strftime("%Y-%m-%d")
    for rec in records:
        if rec.status in (ApplicationStatus.APPLIED.value, ApplicationStatus.EMAIL_CONFIRMED.value):
            if rec.expected_result_date and rec.expected_result_date < today_str:
                rec.status = ApplicationStatus.FOLLOW_UP_DUE.value
                rec.last_checked_at = now
                if "Follow-up due" not in rec.status_notes:
                    rec.status_notes = f"Expected result date ({rec.expected_result_date}) passed — follow-up recommended. {rec.status_notes}".strip()
                updated.append(rec)
                statuses_updated += 1

    if not (email_cfg.imap_enabled and email_cfg.imap_user and email_cfg.imap_password):
        return updated, emails_scanned, statuses_updated, None

    since_date = (now - timedelta(days=max(1, email_cfg.imap_lookback_days))).strftime("%d-%b-%Y")
    try:
        mail = imaplib.IMAP4_SSL(email_cfg.imap_host, email_cfg.imap_port)
        mail.login(email_cfg.imap_user, email_cfg.imap_password)
        mail.select("INBOX")
        status, data = mail.search(None, f'(SINCE "{since_date}")')
        if status == "OK" and data and data[0]:
            msg_ids = data[0].split()[-100:]  # inspect latest 100 matching messages
            for msg_id in reversed(msg_ids):
                res, msg_data = mail.fetch(msg_id, "(RFC822)")
                if res != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                    continue
                emails_scanned += 1
                msg = email.message_from_bytes(msg_data[0][1])
                subject = _decode_mime_header(msg.get("Subject"))
                sender = _decode_mime_header(msg.get("From"))
                body = _extract_plain_text(msg)

                matched_rec = match_email_to_record(sender, subject, body, records)
                if not matched_rec or matched_rec.status in FINAL_STATUSES:
                    continue

                detected_status = classify_email_status(subject, body)
                if not detected_status or detected_status == matched_rec.status:
                    continue

                matched_rec.status = detected_status
                matched_rec.last_checked_at = now
                matched_rec.status_notes = f"Email from {sender}: '{subject[:90]}'"
                if matched_rec not in updated:
                    updated.append(matched_rec)
                statuses_updated += 1
        mail.logout()
    except Exception as exc:
        error_msg = f"IMAP sync error: {exc}"

    return updated, emails_scanned, statuses_updated, error_msg
