from pathlib import Path

from app.config import ConfigStore
from app.latex_resume import DEFAULT_SAMPLE_LATEX
from app.main import FolderSyncPayload, create_app
from app.models import ApplicationStatus, JobListing
from app.scheduler_service import JobPilotService


def test_resume_folder_auto_profile_and_auto_apply_toggle(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "data"
    resumes_folder = tmp_path / "my_resumes"
    resumes_folder.mkdir(parents=True)

    (resumes_folder / "data_analyst_cv.txt").write_text(
        "Asha Patil\nasha@example.com\n+91 9876500001\n"
        "Data Analyst skilled in SQL, Power BI, Python, Excel, Tableau.\n",
        encoding="utf-8",
    )
    (resumes_folder / "java_backend_cv.tex").write_text(DEFAULT_SAMPLE_LATEX, encoding="utf-8")

    app = create_app(data_dir=data_dir, start_scheduler=False)
    route_map = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}

    # 1. Scan Resume Folder -> auto-create profiles
    sync_res = route_map["/api/profiles/sync-folder"](
        FolderSyncPayload(folder_path=str(resumes_folder), auto_sync=True)
    )
    assert sync_res["files_scanned"] == 2
    assert sync_res["profiles_created"] == 2
    pids = {p["profile_id"] for p in sync_res["profiles"]}
    assert "folder_data_analyst_cv_txt" in pids
    assert "folder_java_backend_cv_tex" in pids

    # 2. Turn Auto Apply OFF (Search & Match Only) and run cycle
    store: ConfigStore = app.state.store
    store.update_from_payload({"automation": {"auto_apply": False, "dry_run": False, "min_match_score": 30.0}})

    fake_jobs = [
        JobListing(
            job_id="ind-data-1",
            title="Data Analyst",
            company="PuneInsights",
            source="Himalayas",
            url="https://example.com/ind-data-1",
            location="Pune, India",
            description="SQL, Power BI, Python, Excel reporting.",
            tags=["SQL", "Power BI"],
        )
    ]
    service: JobPilotService = app.state.service
    monkeypatch.setattr("app.scheduler_service.search_all_sources", lambda *a, **kw: (fake_jobs, []))

    summary = service.run_search_and_apply_cycle(force=True)
    assert summary.jobs_matched == 1
    assert summary.jobs_applied == 0

    records = service.get_tracker().load_records()
    assert len(records) == 1
    assert records[0].status == ApplicationStatus.MATCHED_READY.value
    assert records[0].profile_name == "Data Analyst Cv (TXT)"

    # 3. Trigger single-job Apply button (POST /api/jobs/{job_id}/apply)
    store.update_from_payload({"automation": {"dry_run": True}})
    applied = route_map["/api/jobs/{job_id}/apply"]("ind-data-1")
    assert applied["status"] == ApplicationStatus.DRY_RUN.value
    assert applied["profile_name"] == "Data Analyst Cv (TXT)"
