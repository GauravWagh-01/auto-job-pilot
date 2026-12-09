import json
from datetime import datetime, timezone
from pathlib import Path

from starlette.requests import Request

from app.main import BulkJobsPayload, create_app
from app.models import ApplicationRecord, ApplicationStatus


def _make_dummy_request(path: str = "/api/events") -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "headers": [],
    }
    return Request(scope)


def test_sse_events_endpoint_and_service_broadcast(tmp_path: Path):
    app = create_app(data_dir=tmp_path, start_scheduler=False)
    service = app.state.service
    route_map = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}
    assert "/api/events" in route_map

    # Verify subscription & emission mechanics on service
    q = service.subscribe_events()
    service.emit_event("job_step", {"title": "Backend Engineer", "step": "Filling Step 1"})
    service.emit_event("cycle_finish", {"cycle_in_progress": False})
    ev1 = q.get_nowait()
    ev2 = q.get_nowait()
    assert ev1["type"] == "job_step"
    assert ev1["step"] == "Filling Step 1"
    assert ev2["type"] == "cycle_finish"
    service.unsubscribe_events(q)

    # Verify SSE endpoint StreamingResponse snapshot frame with once=True
    resp = route_map["/api/events"](_make_dummy_request(), once=True)
    assert resp.media_type == "text/event-stream"

    async def _collect():
        chunks = []
        async for chunk in resp.body_iterator:
            chunks.append(chunk if isinstance(chunk, str) else chunk.decode("utf-8"))
        return "".join(chunks)

    import asyncio

    body = asyncio.run(_collect())
    assert "event: snapshot" in body
    data_line = next(line for line in body.splitlines() if line.startswith("data: "))
    payload = json.loads(data_line.removeprefix("data: "))
    assert payload["type"] == "snapshot"
    assert "cycle_in_progress" in payload


def test_analytics_endpoint_funnel_and_conversions(tmp_path: Path):
    app = create_app(data_dir=tmp_path, start_scheduler=False)
    tracker = app.state.service.get_tracker()
    now = datetime.now(timezone.utc)
    records = [
        ApplicationRecord(
            job_id="a1",
            title="Java Dev",
            company="A",
            source="LinkedIn Jobs",
            match_score=95.0,
            applied_at=now,
            apply_method="Easy Apply",
            expected_result_date="2026-12-16",
            status=ApplicationStatus.OFFER.value,
            status_channel="IMAP",
            last_checked_at=now,
            job_url="https://example.com/1",
            profile_name="Java Resume",
        ),
        ApplicationRecord(
            job_id="a2",
            title="Python Dev",
            company="B",
            source="LinkedIn Jobs",
            match_score=90.0,
            applied_at=now,
            apply_method="Easy Apply",
            expected_result_date="2026-12-16",
            status=ApplicationStatus.INTERVIEW.value,
            status_channel="IMAP",
            last_checked_at=now,
            job_url="https://example.com/2",
            profile_name="Java Resume",
        ),
        ApplicationRecord(
            job_id="a3",
            title="Backend Dev",
            company="C",
            source="Naukri.com",
            match_score=85.0,
            applied_at=now,
            apply_method="Quick Apply",
            expected_result_date="2026-12-16",
            status=ApplicationStatus.APPLIED.value,
            status_channel="Portal",
            last_checked_at=now,
            job_url="https://example.com/3",
            profile_name="Python Resume",
        ),
        ApplicationRecord(
            job_id="a4",
            title="SDE",
            company="D",
            source="Naukri.com",
            match_score=80.0,
            applied_at=now,
            apply_method="Form Review",
            expected_result_date="2026-12-16",
            status=ApplicationStatus.ACTION_NEEDED_FORM.value,
            status_channel="Manual",
            last_checked_at=now,
            job_url="https://example.com/4",
            profile_name="Python Resume",
        ),
    ]
    tracker.upsert_records(records)

    route_map = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}
    res = route_map["/api/analytics"]()
    assert res["total_tracked"] == 4
    funnel = {f["stage"]: f for f in res["funnel"]}
    assert funnel["Applied"]["count"] == 3
    assert funnel["Email Confirmed"]["count"] == 2
    assert funnel["Assessment"]["count"] == 2
    assert funnel["Interview"]["count"] == 2
    assert funnel["Offer"]["count"] == 1

    by_portal = {p["portal"]: p for p in res["by_portal"]}
    assert by_portal["LinkedIn Jobs"]["interviews"] == 2
    assert by_portal["LinkedIn Jobs"]["interview_rate_pct"] == 100.0
    assert by_portal["Naukri.com"]["applied"] == 1
    assert by_portal["Naukri.com"]["stopped"] == 1

    by_profile = {p["profile"]: p for p in res["by_profile"]}
    assert by_profile["Java Resume"]["offers"] == 1
    assert by_profile["Java Resume"]["interview_rate_pct"] == 100.0


def test_bulk_stopped_retry_and_dismiss(tmp_path: Path, monkeypatch):
    app = create_app(data_dir=tmp_path, start_scheduler=False)
    tracker = app.state.service.get_tracker()
    now = datetime.now(timezone.utc)
    tracker.upsert_records(
        [
            ApplicationRecord(
                job_id="b1",
                title="Role 1",
                company="C1",
                source="LinkedIn Jobs",
                match_score=90.0,
                applied_at=now,
                apply_method="Closed",
                expected_result_date="2026-12-16",
                status=ApplicationStatus.STOPPED_CLOSED.value,
                status_channel="Manual",
                last_checked_at=now,
                job_url="https://example.com/1",
            ),
            ApplicationRecord(
                job_id="b2",
                title="Role 2",
                company="C2",
                source="LinkedIn Jobs",
                match_score=88.0,
                applied_at=now,
                apply_method="Form",
                expected_result_date="2026-12-16",
                status=ApplicationStatus.ACTION_NEEDED_FORM.value,
                status_channel="Manual",
                last_checked_at=now,
                job_url="https://example.com/2",
            ),
        ]
    )

    route_map = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}
    monkeypatch.setattr(
        app.state.service,
        "apply_existing_record",
        lambda jid: ApplicationRecord(
            job_id=jid,
            title="Role 2",
            company="C2",
            source="LinkedIn Jobs",
            match_score=88.0,
            applied_at=now,
            apply_method="Auto-Apply",
            expected_result_date="2026-12-16",
            status=ApplicationStatus.APPLIED.value,
            status_channel="Portal",
            last_checked_at=now,
            job_url="https://example.com/2",
        ),
    )
    retried = route_map["/api/jobs/bulk-apply"](BulkJobsPayload(job_ids=["b2"]))
    assert retried["processed"] == 1
    assert retried["applied"] == 1

    dismissed = route_map["/api/jobs/bulk-dismiss"](BulkJobsPayload(job_ids=["b1"]))
    assert dismissed["ok"] is True
    assert dismissed["removed"] == 1
    assert dismissed["count"] == 1


def test_dashboard_html_contains_theme_a11y_sse_and_funnel(tmp_path: Path):
    app = create_app(data_dir=tmp_path, start_scheduler=False)
    route_map = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}
    html = route_map["/"]().body.decode("utf-8")
    assert "theme-toggle-btn" in html
    assert "ajp_theme" in html
    assert 'aria-current="page"' in html
    assert "skeleton-card" in html
    assert "empty-state" in html
    assert "EventSource(\"/api/events\")" in html
    assert "analytics-funnel-wrap" in html
    assert "bulk-retry-btn" in html

