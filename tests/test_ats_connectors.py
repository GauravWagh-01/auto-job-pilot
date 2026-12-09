from pathlib import Path

from app.auto_applier import apply_to_job
from app.config import AutomationSettings, CandidateSettings, ConfigStore
from app.models import ApplicationStatus, JobListing, MatchResult, ResumeProfile, classify_stop_category
from app.portals.ats_connectors import (
    ATS_CONNECTORS,
    apply_with_ats_page,
    detect_ats_account_wall,
    detect_ats_connector,
    detect_ats_success,
)


def test_detect_ats_connector_hosts():
    gh = detect_ats_connector("https://boards.greenhouse.io/stripe/jobs/12345")
    assert gh is not None and gh.connector_id == "greenhouse"

    gh_eu = detect_ats_connector("https://job-boards.greenhouse.io/acme/jobs/99")
    assert gh_eu is not None and gh_eu.connector_id == "greenhouse"

    lv = detect_ats_connector("https://jobs.lever.co/openai/abc-123")
    assert lv is not None and lv.connector_id == "lever"

    wd = detect_ats_connector("https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite/job/Senior-Eng")
    assert wd is not None and wd.connector_id == "workday"

    ash = detect_ats_connector("https://jobs.ashbyhq.com/notion/role-123")
    assert ash is not None and ash.connector_id == "ashby"

    assert detect_ats_connector("https://www.linkedin.com/jobs/view/12345/") is None


def test_ats_account_required_stop_category():
    assert classify_stop_category(ApplicationStatus.STOPPED_ATS_ACCOUNT.value, "Workday create account", "") == "ATS Account Required"
    assert classify_stop_category(ApplicationStatus.ACTION_NEEDED_EXTERNAL.value, "Forced signup to apply", "") == "ATS Account Required"
    assert classify_stop_category(ApplicationStatus.ACTION_NEEDED_EXTERNAL.value, "External redirect", "") == "External Company Site"


class _FakeLocator:
    def __init__(self, page, selector: str):
        self.page = page
        self.selector = selector

    @property
    def first(self):
        return self

    def count(self) -> int:
        return self.page.counts.get(self.selector, 0)

    def is_visible(self) -> bool:
        return self.count() > 0

    def scroll_into_view_if_needed(self) -> None:
        pass

    def click(self) -> None:
        self.page.clicked.append(self.selector)
        if any(tok in self.selector for tok in ("submit_app", "btn-submit", "Submit")):
            self.page.submitted = True

    def fill(self, value: str) -> None:
        self.page.filled[self.selector] = value

    def input_value(self) -> str:
        return self.page.filled.get(self.selector, "")

    def set_input_files(self, path: str) -> None:
        self.page.uploaded_resume = path

    def get_attribute(self, _name: str) -> str:
        return ""

    def evaluate(self, _js: str):
        return ""

    def all(self):
        return []


class _FakePage:
    def __init__(self, url: str, body: str = "", counts: dict | None = None):
        self.url = url
        self._body = body
        self.counts = counts or {}
        self.filled: dict[str, str] = {}
        self.clicked: list[str] = []
        self.uploaded_resume: str = ""
        self.submitted = False
        self.context = self

    def title(self) -> str:
        return "Application"

    def inner_text(self, _sel: str = "body") -> str:
        if self.submitted:
            return "Thank you for applying! Your application has been submitted."
        return self._body

    def wait_for_timeout(self, _ms: int) -> None:
        pass

    def locator(self, selector: str):
        return _FakeLocator(self, selector)


def test_workday_forced_account_wall_returns_ats_account_required(tmp_path: Path):
    cfg = ConfigStore(data_dir=tmp_path).load()
    profile = ResumeProfile(name="Gaurav Wagh", email="g@example.com")
    job = JobListing(
        job_id="wd-1",
        title="Software Engineer",
        company="WorkdayCorp",
        source="RemoteOK",
        url="https://acme.wd1.myworkdayjobs.com/en-US/Careers/job/SE_1",
        apply_url="https://acme.wd1.myworkdayjobs.com/en-US/Careers/job/SE_1",
    )
    page = _FakePage(
        url=job.url,
        body="Create Account or Sign In to Continue with Workday",
        counts={"button[data-automation-id='createAccountSubmitButton']:visible": 1},
    )
    status, method, notes = apply_with_ats_page(
        page=page,
        spec=ATS_CONNECTORS["workday"],
        job=job,
        cfg=cfg,
        profile=profile,
        resume_path=None,
        step_ms=500,
    )
    assert status == ApplicationStatus.STOPPED_ATS_ACCOUNT
    assert "Account Required" in method
    assert classify_stop_category(status.value, notes, method) == "ATS Account Required"


def test_greenhouse_field_mapping_and_submit_verification(tmp_path: Path):
    store = ConfigStore(data_dir=tmp_path)
    cfg = store.load()
    cfg.candidate = CandidateSettings(
        full_name="Gaurav Wagh",
        email="gaurav@example.com",
        phone="+91 9876543210",
        linkedin_url="https://linkedin.com/in/gaurav",
        github_url="https://github.com/gaurav",
    )
    resume = tmp_path / "cv.pdf"
    resume.write_bytes(b"%PDF-1.4")
    profile = ResumeProfile(name="Gaurav Wagh", email="gaurav@example.com", skills=["Python", "Java"])
    job = JobListing(
        job_id="gh-1",
        title="Backend Developer",
        company="Stripe",
        source="Remotive",
        url="https://boards.greenhouse.io/stripe/jobs/1234",
        apply_url="https://boards.greenhouse.io/stripe/jobs/1234",
    )
    gh_spec = ATS_CONNECTORS["greenhouse"]
    submit_joined = ", ".join(gh_spec.submit_selectors)
    page = _FakePage(
        url=job.url,
        body="Apply for Backend Developer at Stripe",
        counts={
            "form:visible": 1,
            "input#first_name:visible, input[name*='first_name' i]:visible": 1,
            "input#last_name:visible, input[name*='last_name' i]:visible": 1,
            "input#email:visible, input[type='email']:visible, input[name*='email' i]:visible": 1,
            "input#resume[type='file']": 1,
            submit_joined: 1,
        },
    )
    status, method, notes = apply_with_ats_page(
        page=page,
        spec=gh_spec,
        job=job,
        cfg=cfg,
        profile=profile,
        resume_path=resume,
        step_ms=500,
    )
    assert status == ApplicationStatus.APPLIED
    assert method == "Greenhouse Auto-Apply"
    assert page.uploaded_resume == str(resume)
    assert page.filled["input#first_name:visible, input[name*='first_name' i]:visible"] == "Gaurav"
    assert page.filled["input#last_name:visible, input[name*='last_name' i]:visible"] == "Wagh"
    assert page.filled["input#email:visible, input[type='email']:visible, input[name*='email' i]:visible"] == "gaurav@example.com"


def test_auto_applier_routes_ats_before_generic_fallback(tmp_path: Path, monkeypatch):
    store = ConfigStore(data_dir=tmp_path)
    cfg = store.load()
    cfg.automation = AutomationSettings(auto_apply=True, dry_run=False, enable_browser_apply=True)
    profile = ResumeProfile(name="Gaurav Wagh", email="g@example.com")
    job = JobListing(
        job_id="ash-1",
        title="Software Engineer",
        company="Notion",
        source="RemoteOK",
        url="https://jobs.ashbyhq.com/notion/111",
        apply_url="https://jobs.ashbyhq.com/notion/111",
    )
    match = MatchResult(job=job, score=92.0, matched_skills=["Python"], reason="Strong match")

    called = {}

    def _fake_ats(spec, j, c, p, **kw):
        called["ats"] = spec.connector_id
        return ApplicationStatus.APPLIED, f"{spec.name} Auto-Apply", "Submitted via Ashby"

    monkeypatch.setattr("app.auto_applier.apply_on_ats_connector", _fake_ats)
    rec = apply_to_job(match, cfg, profile, browser_profiles_dir=tmp_path / "profiles")
    assert called.get("ats") == "ashby"
    assert rec.status == ApplicationStatus.APPLIED.value
    assert rec.apply_method == "Ashby Auto-Apply"
