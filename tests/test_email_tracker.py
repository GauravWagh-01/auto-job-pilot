from datetime import datetime, timedelta, timezone

from app.config import EmailSettings
from app.email_tracker import classify_email_status, match_email_to_record, sync_statuses_from_email
from app.models import ApplicationRecord, ApplicationStatus


def _sample_record(expected_date: str) -> ApplicationRecord:
    return ApplicationRecord(
        job_id="j1",
        title="Backend Engineer",
        company="BrightLabs Inc.",
        source="Remotive",
        match_score=78.0,
        matched_skills=["Python"],
        applied_at=datetime.now(timezone.utc) - timedelta(days=10),
        apply_method="Email Auto-Apply",
        expected_result_date=expected_date,
        status=ApplicationStatus.APPLIED.value,
        status_channel="Email Reply",
        last_checked_at=datetime.now(timezone.utc) - timedelta(days=10),
        job_url="https://example.com/j1",
    )


def test_email_classification_and_company_match():
    rec = _sample_record("2026-12-20")
    matched = match_email_to_record(
        sender="recruiting@brightlabs.io",
        subject="Interview invitation for Backend Engineer",
        body="We would love to schedule an interview with you via Google Meet.",
        records=[rec],
    )
    assert matched is not None
    assert matched.job_id == "j1"

    status = classify_email_status(
        "Interview invitation",
        "Please pick a time on Calendly to schedule an interview.",
    )
    assert status == ApplicationStatus.INTERVIEW.value
    assert classify_email_status("Update", "Unfortunately we are not moving forward.") == ApplicationStatus.REJECTED.value
    assert classify_email_status("Offer", "We are pleased to offer you the position!") == ApplicationStatus.OFFER.value


def test_overdue_expected_result_marks_followup_due():
    past_date = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y-%m-%d")
    rec = _sample_record(past_date)
    updated, scanned, changed, err = sync_statuses_from_email([rec], EmailSettings(imap_enabled=False))
    assert err is None
    assert scanned == 0
    assert changed == 1
    assert updated[0].status == ApplicationStatus.FOLLOW_UP_DUE.value
