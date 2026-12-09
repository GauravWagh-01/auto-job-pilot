"""Shared data models for Auto Job Pilot."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import List, Optional
from pydantic import BaseModel, Field


class ApplicationStatus(str, Enum):
    APPLIED = "Applied"
    EMAIL_CONFIRMED = "Email Confirmed"
    INTERVIEW = "Interview Scheduled"
    ASSESSMENT = "Assessment / Test"
    OFFER = "Offer Received"
    REJECTED = "Rejected"
    FOLLOW_UP_DUE = "Follow-up Due"
    ACTION_NEEDED_CAPTCHA = "Action Needed (CAPTCHA/Login)"
    ACTION_NEEDED_FORM = "Action Needed (Form Review)"
    ACTION_NEEDED_EXTERNAL = "Stopped (External Company Site)"
    STOPPED_ATS_ACCOUNT = "Stopped (ATS Account Required)"
    ACTION_NEEDED_SETUP = "Action Needed (Email/Browser Setup)"
    STOPPED_CLOSED = "Stopped (Job Closed / No Apply)"
    STOPPED_BROWSER_ERROR = "Stopped (Browser / Network Error)"
    STOPPED_DAILY_LIMIT = "Stopped (Portal Busy / Daily Limit)"
    MATCHED_READY = "Matched (Ready to Apply)"
    DRY_RUN = "Simulated (Dry Run)"


def classify_stop_category(status: str, notes: str = "", method: str = "") -> str:
    """Map an application outcome status and reason text into a stop-reason category."""
    s = (status or "").strip()
    n = f"{method} {notes}".lower()
    if s in (
        ApplicationStatus.APPLIED.value,
        ApplicationStatus.EMAIL_CONFIRMED.value,
        ApplicationStatus.INTERVIEW.value,
        ApplicationStatus.ASSESSMENT.value,
        ApplicationStatus.OFFER.value,
        ApplicationStatus.DRY_RUN.value,
    ):
        return ""
    if s == ApplicationStatus.REJECTED.value:
        return "Employer Rejected"
    if s == ApplicationStatus.FOLLOW_UP_DUE.value:
        return "Follow-up Due"
    if s == ApplicationStatus.MATCHED_READY.value:
        return "Matched (Awaiting Apply)"
    if s == ApplicationStatus.ACTION_NEEDED_CAPTCHA.value:
        return "Login / Session Expired" if any(k in n for k in ("login", "sign in", "session")) else "CAPTCHA / Security Gate"
    if s == ApplicationStatus.STOPPED_ATS_ACCOUNT.value:
        return "ATS Account Required"
    if s == ApplicationStatus.ACTION_NEEDED_EXTERNAL.value:
        if any(k in n for k in ("ats account", "create account", "signup", "sign up")):
            return "ATS Account Required"
        return "External Company Site"
    if s == ApplicationStatus.STOPPED_CLOSED.value:
        return "Job Closed / No Apply Button"
    if s == ApplicationStatus.STOPPED_BROWSER_ERROR.value:
        return "Browser / Network Error"
    if s == ApplicationStatus.STOPPED_DAILY_LIMIT.value:
        return "Portal Busy / Daily Limit"
    if s == ApplicationStatus.ACTION_NEEDED_SETUP.value:
        return "Email / Browser Setup"
    if s == ApplicationStatus.ACTION_NEEDED_FORM.value:
        if "unconfirmed" in n:
            return "Submit Unconfirmed"
        return "Screening Questions / Form Review"
    return s or "Other Stopped Reason"


class ResumeProfile(BaseModel):
    filename: str = ""
    raw_text: str = ""
    name: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    linkedin_url: str = ""
    github_url: str = ""
    portfolio_url: str = ""
    skills: List[str] = Field(default_factory=list)
    target_roles: List[str] = Field(default_factory=list)
    experience_years: Optional[float] = None
    summary: str = ""
    parsed_at: Optional[datetime] = None


class ResumeSlot(BaseModel):
    """Represents one resume profile (uploaded file and/or LaTeX source template)."""

    profile_id: str
    profile_name: str
    active: bool = True
    target_roles: List[str] = Field(default_factory=list)
    extra_skills: List[str] = Field(default_factory=list)
    resume_path: Optional[str] = None
    latex_code: str = ""
    tailor_latex_per_jd: bool = True
    parsed_profile: Optional[ResumeProfile] = None


class LoginMethod(str, Enum):
    BROWSER_SESSION = "browser_session"
    GOOGLE = "google"
    LINKEDIN = "linkedin"
    CREDENTIALS = "credentials"
    NONE = "none"


class PortalAccountConfig(BaseModel):
    enabled: bool = False
    login_via: str = LoginMethod.BROWSER_SESSION.value
    username: str = ""
    password: str = ""
    session_saved: bool = False
    last_login_at: Optional[str] = None


class CustomPortalConfig(BaseModel):
    portal_id: str
    name: str
    login_url: str
    search_url_template: str
    enabled: bool = True
    login_via: str = LoginMethod.BROWSER_SESSION.value
    username: str = ""
    password: str = ""
    session_saved: bool = False
    last_login_at: Optional[str] = None


class JobListing(BaseModel):
    job_id: str
    title: str
    company: str
    source: str
    url: str
    apply_url: str = ""
    apply_email: str = ""
    location: str = "Remote"
    remote: bool = True
    job_type: str = ""
    salary: str = ""
    description: str = ""
    tags: List[str] = Field(default_factory=list)
    published_at: Optional[datetime] = None


class MatchResult(BaseModel):
    job: JobListing
    score: float
    matched_skills: List[str] = Field(default_factory=list)
    reason: str = ""


class ApplicationRecord(BaseModel):
    job_id: str
    title: str
    company: str
    source: str
    match_score: float
    matched_skills: List[str] = Field(default_factory=list)
    applied_at: datetime
    apply_method: str
    expected_result_date: str
    status: str
    status_channel: str
    last_checked_at: datetime
    status_notes: str = ""
    job_url: str
    apply_url: str = ""
    profile_name: str = ""
    resume_used: str = ""
    stop_category: str = ""


class CycleSummary(BaseModel):
    started_at: datetime
    finished_at: Optional[datetime] = None
    jobs_fetched: int = 0
    jobs_matched: int = 0
    jobs_applied: int = 0
    jobs_action_needed: int = 0
    emails_checked: int = 0
    statuses_updated: int = 0
    errors: List[str] = Field(default_factory=list)
