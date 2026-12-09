from datetime import datetime, timezone
from pathlib import Path
from openpyxl import load_workbook

from app.excel_tracker import ExcelTracker
from app.models import ApplicationRecord, ApplicationStatus


def test_excel_tracker_upsert_and_update(tmp_path: Path):
    xlsx = tmp_path / "tracker.xlsx"
    tracker = ExcelTracker(xlsx)

    rec = ApplicationRecord(
        job_id="abc123",
        title="Python Developer",
        company="TechNova",
        source="Remotive",
        match_score=84.5,
        matched_skills=["Python", "FastAPI"],
        applied_at=datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc),
        apply_method="Email Auto-Apply",
        expected_result_date="2026-12-08",
        status=ApplicationStatus.APPLIED.value,
        status_channel="Email Reply (IMAP Auto-Tracked)",
        last_checked_at=datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc),
        status_notes="Sent resume",
        job_url="https://example.com/job/abc123",
    )
    warn = tracker.upsert_records([rec])
    assert warn is None
    assert xlsx.exists()

    loaded = tracker.load_records()
    assert len(loaded) == 1
    assert loaded[0].title == "Python Developer"
    assert loaded[0].expected_result_date == "2026-12-08"

    updated = tracker.update_status("abc123", ApplicationStatus.INTERVIEW.value, "HR invite received")
    assert updated is not None
    assert updated.status == ApplicationStatus.INTERVIEW.value

    wb = load_workbook(xlsx, read_only=True)
    assert "Applications" in wb.sheetnames
    assert "Summary" in wb.sheetnames
    wb.close()
