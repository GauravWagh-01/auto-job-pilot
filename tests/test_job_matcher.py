from app.config import AutomationSettings, CandidateSettings
from app.job_matcher import match_jobs
from app.models import JobListing, ResumeProfile


def test_job_matcher_ranking_and_filtering():
    profile = ResumeProfile(
        raw_text="Python FastAPI Docker PostgreSQL backend engineer",
        skills=["Python", "FastAPI", "Docker", "PostgreSQL"],
        target_roles=["Backend Developer"],
    )
    candidate = CandidateSettings(
        preferred_roles=["Python Developer"],
        excluded_keywords=["director"],
        remote_only=True,
    )
    automation = AutomationSettings(use_ollama_scoring=False)

    jobs = [
        JobListing(
            job_id="1",
            title="Senior Python Backend Developer",
            company="Acme Cloud",
            source="Remotive",
            url="https://example.com/1",
            remote=True,
            description="Looking for Python, FastAPI, Docker, and PostgreSQL experience.",
            tags=["Python", "FastAPI"],
        ),
        JobListing(
            job_id="2",
            title="Engineering Director",
            company="BigCorp",
            source="Arbeitnow",
            url="https://example.com/2",
            remote=True,
            description="Lead 100 engineers with Python.",
        ),
        JobListing(
            job_id="3",
            title="Python Developer",
            company="LocalOffice",
            source="Arbeitnow",
            url="https://example.com/3",
            remote=False,
            location="Berlin",
            description="Onsite Python role.",
        ),
    ]

    results = match_jobs(jobs, profile, candidate, automation)
    assert results[0].job.job_id == "1"
    assert results[0].score >= 60.0
    assert "Python" in results[0].matched_skills
    assert all(r.score == 0.0 for r in results if r.job.job_id in ("2", "3"))


def test_india_location_scoring_prefers_india_over_us_only():
    profile = ResumeProfile(
        raw_text="Java Spring Boot PostgreSQL backend developer",
        skills=["Java", "Spring Boot", "PostgreSQL"],
        target_roles=["Java Developer"],
    )
    candidate = CandidateSettings(location="India", preferred_roles=["Java Developer"])
    automation = AutomationSettings(use_ollama_scoring=False)

    india_job = JobListing(
        job_id="in-1",
        title="Java Developer",
        company="PuneTech",
        source="Naukri.com",
        url="https://example.com/in-1",
        location="Pune, India",
        remote=False,
        description="Java Spring Boot PostgreSQL",
    )
    us_only_job = JobListing(
        job_id="us-1",
        title="Java Developer",
        company="USCorp",
        source="Remotive",
        url="https://example.com/us-1",
        location="USA Only",
        remote=True,
        description="Java Spring Boot PostgreSQL",
    )

    ranked = match_jobs([us_only_job, india_job], profile, candidate, automation)
    assert ranked[0].job.job_id == "in-1"
    assert ranked[0].score > ranked[1].score
