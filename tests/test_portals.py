from pathlib import Path

from app.config import AutomationSettings, CandidateSettings, ConfigStore
from app.job_searchers import search_all_sources
from app.main import CustomPortalPayload, ImportCookiesPayload, create_app
from app.models import ApplicationRecord, ApplicationStatus, ResumeProfile, classify_stop_category
from app.portals.browser_portal import (
    infer_boolean_choice,
    infer_screening_text_answer,
    normalize_cookies,
    pick_select_option,
    query_grounded_ollama_answer,
    resolve_profile_dir,
)
from app.portals.registry import PORTAL_REGISTRY, get_portal_spec


def test_portal_registry_includes_major_job_sites():
    for pid in ("naukri", "linkedin", "indeed", "internshala", "wellfound", "foundit", "glassdoor", "cutshort", "instahyre", "unstop"):
        assert pid in PORTAL_REGISTRY
        spec = get_portal_spec(pid)
        assert spec is not None
        url = spec.build_search_url("Java Developer", "Pune")
        assert "java" in url.lower()


def test_portal_config_masking_and_custom_portal_routes(tmp_path: Path):
    app = create_app(data_dir=tmp_path, start_scheduler=False)
    route_map = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}

    # Update Naukri login_via + password and check masking
    res = route_map["/api/portals/{portal_id}"](
        "naukri",
        {"enabled": True, "login_via": "credentials", "username": "gaurav@example.com", "password": "mypassword123"},
    )
    naukri = next(item for item in res["items"] if item["portal_id"] == "naukri")
    assert naukri["enabled"] is True
    assert naukri["login_via"] == "credentials"
    assert naukri["password"] == "********"

    # Re-saving masked placeholder preserves real password
    route_map["/api/portals/{portal_id}"]("naukri", {"password": "********"})
    assert app.state.store.load().portals["naukri"].password == "mypassword123"
    assert "naukri" in app.state.store.load().automation.enable_sources

    # Add custom portal plugin
    added = route_map["/api/portals/custom"](
        CustomPortalPayload(
            name="Hirist",
            login_url="https://www.hirist.tech/login",
            search_url_template="https://www.hirist.tech/search/{query}",
            login_via="google",
        )
    )
    assert added["ok"] is True
    assert any(p["portal_id"] == "custom_hirist" for p in added["items"])


def test_browser_portal_skips_cleanly_without_login_session(tmp_path: Path):
    store = ConfigStore(data_dir=tmp_path)
    cfg = store.load()
    profile = ResumeProfile(skills=["Java", "Spring Boot"], target_roles=["Java Developer"])

    jobs, errors = search_all_sources(
        ["glassdoor", "linkedin"],
        profile,
        cfg=cfg,
        browser_profiles_dir=store.browser_profiles_dir,
    )
    assert jobs == []
    assert any("Glassdoor" in e for e in errors)
    assert any("LinkedIn Jobs" in e for e in errors)


def test_shared_profile_dir_and_cookie_import(tmp_path: Path, monkeypatch):
    profiles_dir = tmp_path / "browser_profiles"
    profiles_dir.mkdir(parents=True)
    # Unified shared_session path across portals
    assert resolve_profile_dir(profiles_dir, "naukri") == profiles_dir / "shared_session"
    assert resolve_profile_dir(profiles_dir, "linkedin") == profiles_dir / "shared_session"

    app = create_app(data_dir=tmp_path, start_scheduler=False)
    route_map = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}
    monkeypatch.setattr("app.main.import_cookies_to_profile", lambda d, c, browser_channel="chromium", domain_url="": len(c))
    monkeypatch.setattr("app.main.verify_portal_session", lambda spec, d, browser_channel="chromium", cdp_url="": (True, "OK"))
    res = route_map["/api/portals/{portal_id}/import-cookies"](
        "naukri",
        ImportCookiesPayload(cookies_json='[{"name":"sid","value":"abc","domain":".naukri.com"}]'),
    )
    assert res["ok"] is True
    assert res["imported"] == 1

    res_li = route_map["/api/portals/{portal_id}/import-cookies"](
        "linkedin",
        ImportCookiesPayload(cookies_json="AQEDATestSampleLinkedInSessionToken123456"),
    )
    assert res_li["ok"] is True
    assert res_li["imported"] == 1

    # Logout on LinkedIn must not delete shared_session folder used by other portals
    shared = profiles_dir / "shared_session"
    shared.mkdir(parents=True, exist_ok=True)
    marker = shared / "keep_me.txt"
    marker.write_text("naukri", encoding="utf-8")
    monkeypatch.setattr("app.main.clear_portal_cookies_in_profile", lambda *a, **kw: None)
    route_map["/api/portals/{portal_id}/logout"]("linkedin")
    assert marker.exists()


def test_screening_question_inference_and_pacing_defaults():
    auto = AutomationSettings()
    assert auto.apply_delay_seconds == 4.0
    assert auto.action_delay_ms == 1200

    cand = CandidateSettings(
        email="gaurav@example.com",
        location="India",
        notice_period_days=0,
        expected_ctc_lpa="6",
        current_ctc_lpa="0",
    )
    prof = ResumeProfile(experience_years=1.0, skills=["Java", "Spring Boot"])

    assert infer_screening_text_answer("How many years of work experience do you have with Java?", prof, cand) == "1"
    assert infer_screening_text_answer("Notice Period (in days)", prof, cand) == "0"
    assert infer_screening_text_answer("Expected CTC in LPA", prof, cand) == "6"
    assert infer_screening_text_answer("Expected Annual Salary (INR)", prof, cand) == "600000"
    assert infer_screening_text_answer("CGPA", prof, cand) == "7.5"
    assert infer_screening_text_answer("City", prof, cand) == "Pune, Maharashtra, India"

    assert infer_boolean_choice("Will you now or in the future require sponsorship for employment visa status?", cand) == "No"
    assert infer_boolean_choice("Are you legally authorized to work in India?", cand) == "Yes"
    assert infer_boolean_choice("Are you comfortable commuting or relocating to Bangalore?", cand) == "Yes"

    assert pick_select_option("Email address", ["Select an option", "gaurav@example.com", "other@example.com"], cand, prof) == "gaurav@example.com"
    assert pick_select_option("Phone country code", ["Select an option", "United States (+1)", "India (+91)"], cand, prof) == "India (+91)"
    assert pick_select_option("Do you require sponsorship?", ["Select an option", "Yes", "No"], cand, prof) == "No"
    assert pick_select_option("Notice period", ["Select an option", "Immediate", "15 days", "30 days"], cand, prof) == "Immediate"
    assert pick_select_option("English proficiency", ["Select an option", "Conversational", "Professional"], cand, prof) == "Professional"


def test_stop_categories_capabilities_and_category_filtering(tmp_path: Path):
    from datetime import datetime, timezone

    assert classify_stop_category(ApplicationStatus.ACTION_NEEDED_CAPTCHA.value, "Login required", "") == "Login / Session Expired"
    assert classify_stop_category(ApplicationStatus.ACTION_NEEDED_CAPTCHA.value, "Detected captcha gate", "") == "CAPTCHA / Security Gate"
    assert classify_stop_category(ApplicationStatus.ACTION_NEEDED_EXTERNAL.value, "External site", "") == "External Company Site"
    assert classify_stop_category(ApplicationStatus.STOPPED_CLOSED.value, "Closed", "") == "Job Closed / No Apply Button"
    assert classify_stop_category(ApplicationStatus.STOPPED_BROWSER_ERROR.value, "Timeout", "") == "Browser / Network Error"
    assert classify_stop_category(ApplicationStatus.APPLIED.value, "Submitted", "") == ""

    app = create_app(data_dir=tmp_path, start_scheduler=False)
    tracker = app.state.service.get_tracker()
    now = datetime.now(timezone.utc)
    tracker.upsert_records(
        [
            ApplicationRecord(
                job_id="stop-1",
                title="Backend Engineer",
                company="CorpA",
                source="LinkedIn Jobs",
                match_score=90.0,
                applied_at=now,
                apply_method="LinkedIn External",
                expected_result_date="2026-12-16",
                status=ApplicationStatus.ACTION_NEEDED_EXTERNAL.value,
                status_channel="Manual",
                last_checked_at=now,
                status_notes="External ATS",
                job_url="https://example.com/1",
            ),
            ApplicationRecord(
                job_id="stop-2",
                title="Java Dev",
                company="CorpB",
                source="Naukri",
                match_score=85.0,
                applied_at=now,
                apply_method="Naukri Closed",
                expected_result_date="2026-12-16",
                status=ApplicationStatus.STOPPED_CLOSED.value,
                status_channel="Manual",
                last_checked_at=now,
                status_notes="Expired",
                job_url="https://example.com/2",
            ),
        ]
    )

    route_map = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}
    jobs_res = route_map["/api/jobs"](category="External Company Site")
    assert jobs_res["count"] == 1
    assert jobs_res["items"][0]["job_id"] == "stop-1"
    assert jobs_res["categories"]["External Company Site"] == 1
    assert jobs_res["categories"]["Job Closed / No Apply Button"] == 1

    caps = route_map["/api/system/capabilities"]()
    assert "latex_engine" in caps
    assert "playwright_ready" in caps

    del_endpoint = route_map["/api/jobs/{job_id}/dismiss"]
    deleted = del_endpoint("stop-2")
    assert deleted["ok"] is True
    assert deleted["count"] == 1


def test_grounded_ollama_screening_fallback(monkeypatch):
    cand = CandidateSettings(full_name="Gaurav Wagh", email="g@example.com", location="Pune, India")
    prof = ResumeProfile(
        name="Gaurav Wagh",
        skills=["Java", "Spring Boot", "PostgreSQL"],
        summary="Built REST APIs with Java and Spring Boot.",
    )

    class _FakeResp:
        def __init__(self, payload: dict):
            self._payload = payload

        def raise_for_status(self):
            pass

        def json(self):
            return {"response": __import__("json").dumps(self._payload)}

    # 1. Grounded answer succeeds & logs to audit list
    monkeypatch.setattr(
        "app.portals.browser_portal.httpx.post",
        lambda *a, **kw: _FakeResp({"grounded": True, "answer": "Yes, I built production REST APIs in Java and Spring Boot."}),
    )
    audit = []
    ans = infer_screening_text_answer(
        "Describe your backend API project experience",
        prof,
        cand,
        use_ollama=True,
        llm_audit_log=audit,
    )
    assert ans == "Yes, I built production REST APIs in Java and Spring Boot."
    assert len(audit) == 1
    assert "Describe your backend API" in audit[0]

    # 2. Ungrounded answer returns None (never fabricates credentials)
    monkeypatch.setattr(
        "app.portals.browser_portal.httpx.post",
        lambda *a, **kw: _FakeResp({"grounded": False, "answer": ""}),
    )
    audit2 = []
    ans2 = infer_screening_text_answer(
        "What is your US Active Top Secret clearance ID?",
        prof,
        cand,
        use_ollama=True,
        llm_audit_log=audit2,
    )
    assert ans2 is None
    assert audit2 == []

    # 3. Ollama unreachable fails safe to None
    def _boom(*a, **kw):
        raise ConnectionError("Ollama down")

    monkeypatch.setattr("app.portals.browser_portal.httpx.post", _boom)
    assert query_grounded_ollama_answer("Any question?", prof, cand) is None

    norm = normalize_cookies([{"name": "li_at", "value": '"AQED123"', "domain": ".linkedin.com"}])
    assert norm[0]["value"] == "AQED123"
    assert norm[0]["expires"] > 1700000000
