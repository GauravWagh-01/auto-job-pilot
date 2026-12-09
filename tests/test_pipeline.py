from pathlib import Path

from app.config import ConfigStore
from app.main import StatusUpdatePayload, create_app
from app.models import ApplicationStatus, JobListing
from app.scheduler_service import JobPilotService


def test_end_to_end_pipeline_and_routes(tmp_path: Path, monkeypatch):
    # 1. Initialize store & service
    store = ConfigStore(data_dir=tmp_path)
    service = JobPilotService(store=store)

    resume_file = tmp_path / "rohan_cv.txt"
    resume_file.write_text(
        "Rohan Mehta\nrohan@example.com\n+91 9988776655\n"
        "Python Developer skilled in Python, FastAPI, SQL, Docker.\n",
        encoding="utf-8",
    )
    profile = service.load_and_parse_resume(resume_file)
    assert "Python" in profile.skills

    # 2. Update config & verify secret masking
    updated = store.update_from_payload(
        {
            "email": {"smtp_user": "rohan@gmail.com", "smtp_password": "secret-app-password"},
            "automation": {"dry_run": True, "min_match_score": 30.0},
        }
    )
    assert updated.masked_dict()["email"]["smtp_password"] == "********"

    store.update_from_payload({"email": {"smtp_password": "********"}})
    assert store.load().email.smtp_password == "secret-app-password"

    # 3. Mock job fetcher and run search+apply cycle
    fake_jobs = [
        JobListing(
            job_id="rem-101",
            title="Python FastAPI Developer",
            company="CloudScale",
            source="Remotive",
            url="https://example.com/rem-101",
            apply_url="https://example.com/rem-101/apply",
            apply_email="jobs@cloudscale.example",
            remote=True,
            description="Build microservices using Python, FastAPI, SQL, and Docker.",
            tags=["Python", "FastAPI"],
        )
    ]
    monkeypatch.setattr("app.scheduler_service.search_all_sources", lambda *a, **kw: (fake_jobs, []))

    summary = service.run_search_and_apply_cycle(force=True)
    assert summary.jobs_fetched == 1
    assert summary.jobs_matched == 1
    assert summary.jobs_applied == 1

    # 4. Verify Excel & deduplication on second run
    records = service.get_tracker().load_records()
    assert len(records) == 1
    assert records[0].company == "CloudScale"
    assert records[0].status == ApplicationStatus.DRY_RUN.value

    summary2 = service.run_search_and_apply_cycle(force=True)
    assert summary2.jobs_applied == 0  # already tracked, never duplicates

    # 5. Verify FastAPI app routes & handlers bind cleanly
    app = create_app(data_dir=tmp_path, start_scheduler=False)
    route_map = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}
    assert "/api/health" in route_map
    assert "/api/jobs" in route_map
    assert "/api/excel/download" in route_map
    assert route_map["/api/health"]()["ok"] is True
    assert route_map["/api/jobs"]()["count"] == 1
    patched = route_map["/api/jobs/{job_id}"]("rem-101", StatusUpdatePayload(status="Interview Scheduled", notes="Call set"))
    assert patched["status"] == "Interview Scheduled"
