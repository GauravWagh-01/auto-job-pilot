from datetime import datetime, timezone
from pathlib import Path
from openpyxl import load_workbook

from app.auto_applier import apply_to_job
from app.config import ConfigStore
from app.excel_tracker import ExcelTracker
from app.main import StatusUpdatePayload, create_app
from app.models import ApplicationRecord, ApplicationStatus, JobListing, MatchResult, ResumeProfile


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

    # Changing status with notes=None preserves existing notes
    updated = tracker.update_status("abc123", ApplicationStatus.INTERVIEW.value)
    assert updated is not None
    assert updated.status == ApplicationStatus.INTERVIEW.value
    assert updated.status_notes == "Sent resume"

    # Updating notes + expected date explicitly
    updated2 = tracker.update_status("abc123", ApplicationStatus.INTERVIEW.value, notes="HR invite received", expected_result_date="2026-12-12")
    assert updated2 is not None
    assert updated2.status_notes == "HR invite received"
    assert updated2.expected_result_date == "2026-12-12"

    wb = load_workbook(xlsx, read_only=True)
    assert "Applications" in wb.sheetnames
    assert "Summary" in wb.sheetnames
    summary_text = "\n".join(str(row[0] or "") for row in wb["Summary"].iter_rows(values_only=True))
    assert "Platform / Source" in summary_text
    assert "Resume Profile" in summary_text
    wb.close()


def test_excel_formula_safety_hyperlinks_and_percent_reload(tmp_path: Path):
    xlsx = tmp_path / "safe_tracker.xlsx"
    tracker = ExcelTracker(xlsx)

    rec = ApplicationRecord(
        job_id="sec1",
        title="=HYPERLINK(\"http://evil.com\")",
        company="+Corp\x00Inc",
        source="LinkedIn Jobs",
        match_score=91.2,
        matched_skills=["Java", "Spring"],
        applied_at=datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc),
        apply_method="LinkedIn Easy Apply",
        expected_result_date="2026-12-09",
        status=ApplicationStatus.APPLIED.value,
        status_channel="Portal + Email",
        last_checked_at=datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc),
        status_notes="@note\x07clean",
        job_url="https://linkedin.com/jobs/view/123",
        apply_url="https://linkedin.com/jobs/view/123",
        profile_name="Java Backend",
    )
    tracker.upsert_records([rec])

    wb = load_workbook(xlsx)
    ws = wb["Applications"]
    # Title & company neutralized against Excel formula injection
    assert str(ws["B2"].value).startswith("'=")
    assert str(ws["C2"].value).startswith("'+")
    assert "\x00" not in str(ws["C2"].value)
    assert "\x07" not in str(ws["M2"].value)
    # Valid URLs get Excel hyperlinks
    assert ws["N2"].hyperlink is not None
    assert ws["N2"].hyperlink.target == "https://linkedin.com/jobs/view/123"
    # Simulate manual percent edit in sheet & verify _load_from_xlsx resilience
    ws["E2"].value = "85.5%"
    wb.save(xlsx)
    wb.close()

    tracker.cache_path.unlink()
    reloaded = tracker.load_records()
    assert len(reloaded) == 1
    assert reloaded[0].title == '=HYPERLINK("http://evil.com")'
    assert reloaded[0].match_score == 85.5


def test_excel_lock_fallback_download_and_reconcile(tmp_path: Path, monkeypatch):
    xlsx = tmp_path / "locked.xlsx"
    tracker = ExcelTracker(xlsx)
    rec = ApplicationRecord(
        job_id="lock1",
        title="Backend Engineer",
        company="Acme",
        source="Remotive",
        match_score=77.0,
        matched_skills=["Python"],
        applied_at=datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc),
        apply_method="Pending Setup",
        expected_result_date="",
        status=ApplicationStatus.ACTION_NEEDED_CAPTCHA.value,
        status_channel="Manual",
        last_checked_at=datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc),
        status_notes="Login needed",
        job_url="https://example.com/1",
    )

    import os as _os
    real_replace = _os.replace

    def deny_xlsx_replace(src, dst):
        if Path(dst) == xlsx:
            raise PermissionError("File open in Excel")
        return real_replace(src, dst)

    monkeypatch.setattr("app.excel_tracker.os.replace", deny_xlsx_replace)
    warn = tracker.upsert_records([rec])
    assert warn is not None
    assert tracker.backup_path.exists()
    dl_path, used_backup, _ = tracker.get_download_path()
    assert used_backup is True
    assert dl_path == tracker.backup_path
    assert tracker.get_sync_status()["in_sync"] is False

    # Restore os.replace -> sync_workbook reconciles main file and cleans stale backup
    monkeypatch.setattr("app.excel_tracker.os.replace", real_replace)
    warn2 = tracker.sync_workbook()
    assert warn2 is None
    assert not tracker.backup_path.exists()
    assert tracker.get_sync_status()["in_sync"] is True


def test_non_applied_record_has_blank_expected_date_and_api_sync(tmp_path: Path):
    app = create_app(data_dir=tmp_path, start_scheduler=False)
    route_map = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}
    cfg = app.state.store.load()
    cfg.automation.auto_apply = False
    cfg.automation.dry_run = False
    app.state.store.save(cfg)

    match = MatchResult(
        job=JobListing(
            job_id="unsub1",
            title="Platform Engineer",
            company="CloudCo",
            source="Jobicy",
            url="https://example.com/p1",
        ),
        score=82.0,
        matched_skills=["Python"],
        reason="Skill match",
    )
    rec = apply_to_job(match, cfg, ResumeProfile(skills=["Python"]))
    assert rec.status == ApplicationStatus.MATCHED_READY.value
    assert rec.expected_result_date == ""

    tracker = app.state.service.get_tracker()
    tracker.upsert_records([rec])
    patched = route_map["/api/jobs/{job_id}"]("unsub1", StatusUpdatePayload(status=ApplicationStatus.APPLIED.value))
    assert patched["status"] == ApplicationStatus.APPLIED.value
    assert patched["expected_result_date"] != ""

    sync_res = route_map["/api/excel/sync"]()
    assert sync_res["ok"] is True
    assert sync_res["tracker_sync"]["in_sync"] is True

    dismissed = route_map["/api/jobs/{job_id}/dismiss"]("unsub1")
    assert dismissed["ok"] is True
    assert dismissed["count"] == 0
