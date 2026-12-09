from pathlib import Path

from app.config import ConfigStore
from app.latex_resume import DEFAULT_SAMPLE_LATEX, latex_to_html, tailor_latex_to_jd
from app.main import ProfileSlotPayload, create_app
from app.models import JobListing
from app.scheduler_service import JobPilotService


def test_tailor_latex_with_placeholders_and_standard_sections():
    job = JobListing(
        job_id="j1",
        title="Backend & Cloud Engineer",
        company="FinTech 100%",
        source="Remotive",
        url="https://example.com/j1",
        description="Needs Java, Spring Boot, PostgreSQL, Docker, CI/CD.",
        tags=["Java", "Spring Boot"],
    )

    # 1. Placeholder template
    tailored = tailor_latex_to_jd(DEFAULT_SAMPLE_LATEX, job, ["Java", "Spring Boot"])
    assert r"Backend \& Cloud Engineer" in tailored
    assert "PostgreSQL" in tailored

    # 2. Standard LaTeX without placeholders
    plain_tex = (
        r"\documentclass{article}\begin{document}"
        r"\section*{Summary}Experienced developer."
        r"\section*{Technical Skills}Java, SQL"
        r"\end{document}"
    )
    tailored_plain = tailor_latex_to_jd(plain_tex, job, ["Java", "Spring Boot"])
    assert "Target Focus" in tailored_plain
    assert "JD Key Match:" in tailored_plain

    # 3. HTML conversion produces clean structured markup
    html_out = latex_to_html(tailored)
    assert "<h2>Summary</h2>" in html_out
    assert "<strong>" in html_out


def test_multi_profile_selects_best_profile_and_generates_tailored_pdf(tmp_path: Path, monkeypatch):
    store = ConfigStore(data_dir=tmp_path)
    app = create_app(data_dir=tmp_path, start_scheduler=False)
    route_map = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}

    # Add two different profiles: Java Backend (LaTeX) and Frontend React (TXT resume)
    route_map["/api/profiles"](
        ProfileSlotPayload(
            profile_name="Java Backend",
            target_roles=["Java Developer", "Backend Engineer"],
            extra_skills=["Java", "Spring Boot", "PostgreSQL"],
            latex_code=DEFAULT_SAMPLE_LATEX,
            tailor_latex_per_jd=True,
        )
    )

    fe_resume = tmp_path / "frontend.txt"
    fe_resume.write_text("Frontend Developer skilled in React, TypeScript, CSS, Tailwind CSS.", encoding="utf-8")
    route_map["/api/profiles"](
        ProfileSlotPayload(
            profile_name="Frontend React",
            target_roles=["Frontend Developer", "React Developer"],
            extra_skills=["React", "TypeScript"],
            latex_code="",
            tailor_latex_per_jd=False,
        )
    )
    cfg = store.load()
    fe_slot = next(p for p in cfg.profiles if p.profile_id == "frontend_react")
    fe_slot.resume_path = str(fe_resume)
    store.save(cfg)

    store.update_from_payload({"automation": {"dry_run": True, "min_match_score": 25.0}})

    fake_jobs = [
        JobListing(
            job_id="job-java",
            title="Java Spring Boot Backend Developer",
            company="ServerCorp",
            source="Remotive",
            url="https://example.com/java",
            description="Java, Spring Boot, PostgreSQL, Docker.",
            tags=["Java", "Spring Boot"],
        ),
        JobListing(
            job_id="job-react",
            title="React Frontend Developer",
            company="PixelUI",
            source="Remotive",
            url="https://example.com/react",
            description="React, TypeScript, Tailwind CSS.",
            tags=["React", "TypeScript"],
        ),
    ]

    def _fake_compile(latex_code, job, matched_skills, output_pdf_path, **kwargs):
        output_pdf_path.parent.mkdir(parents=True, exist_ok=True)
        output_pdf_path.write_bytes(b"%PDF-1.4\n%fake\n")
        return output_pdf_path, latex_code, "test-mock"

    service = JobPilotService(store=store)
    monkeypatch.setattr("app.scheduler_service.search_all_sources", lambda *a, **kw: (fake_jobs, []))
    monkeypatch.setattr("app.scheduler_service.tailor_and_compile_resume", _fake_compile)

    summary = service.run_search_and_apply_cycle(force=True)
    assert summary.jobs_matched == 2
    assert summary.jobs_applied == 2

    records = {r.job_id: r for r in service.get_tracker().load_records()}
    assert records["job-java"].profile_name == "Java Backend"
    assert records["job-java"].resume_used == "job-java_java_backend.pdf"
    assert records["job-react"].profile_name == "Frontend React"
    assert records["job-react"].resume_used == "frontend.txt"
