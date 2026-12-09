"""Dedicated ATS connectors for Greenhouse, Lever, Workday, and Ashby.

Reuses shared screening inference, gate detection, and Playwright session
utilities from browser_portal.py without duplicating gate or form logic.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from app.config import AppConfig, AutomationSettings, CandidateSettings
from app.models import ApplicationStatus, JobListing, ResumeProfile
from app.portals.browser_portal import (
    _collect_modal_error_details,
    _detect_gate,
    _detect_login_wall,
    _fill_modal_step_fields,
    _launch_or_attach_context,
    infer_boolean_choice,
    resolve_profile_dir,
)


@dataclass(frozen=True)
class ATSConnectorSpec:
    connector_id: str
    name: str
    host_patterns: Tuple[str, ...]
    scope_selectors: Tuple[str, ...]
    apply_cta_selectors: Tuple[str, ...]
    field_mappings: Tuple[Tuple[str, str], ...]
    resume_selectors: Tuple[str, ...]
    next_selectors: Tuple[str, ...]
    submit_selectors: Tuple[str, ...]
    success_selectors: Tuple[str, ...]
    success_phrases: Tuple[str, ...]
    account_wall_phrases: Tuple[str, ...] = ()
    account_wall_selectors: Tuple[str, ...] = ()


ATS_CONNECTORS: Dict[str, ATSConnectorSpec] = {
    "greenhouse": ATSConnectorSpec(
        connector_id="greenhouse",
        name="Greenhouse",
        host_patterns=(r"(^|\.)boards\.greenhouse\.io$", r"(^|\.)boards\.eu\.greenhouse\.io$", r"(^|\.)job-boards\.greenhouse\.io$"),
        scope_selectors=("form#application_form", "#application", "form[action*='applications' i]", "form", "main"),
        apply_cta_selectors=("a#apply_button:visible", "a:has-text('Apply for this job'):visible", "button:has-text('Apply'):visible"),
        field_mappings=(
            ("first_name", "input#first_name:visible, input[name*='first_name' i]:visible"),
            ("last_name", "input#last_name:visible, input[name*='last_name' i]:visible"),
            ("email", "input#email:visible, input[type='email']:visible, input[name*='email' i]:visible"),
            ("phone", "input#phone:visible, input[type='tel']:visible, input[name*='phone' i]:visible"),
            ("location", "input[id*='location' i]:visible, input[name*='location' i]:visible"),
            ("linkedin", "input[aria-label*='LinkedIn' i]:visible, input[name*='linkedin' i]:visible, input[id*='linkedin' i]:visible"),
            ("github", "input[aria-label*='GitHub' i]:visible, input[name*='github' i]:visible, input[id*='github' i]:visible"),
            ("portfolio", "input[aria-label*='Website' i]:visible, input[aria-label*='Portfolio' i]:visible"),
        ),
        resume_selectors=("input#resume[type='file']", "input[type='file'][name*='resume' i]", "input[type='file']"),
        next_selectors=("button:has-text('Next'):visible", "button:has-text('Continue'):visible"),
        submit_selectors=("input#submit_app:visible", "button#submit_app:visible", "button:has-text('Submit Application'):visible", "button[type='submit']:visible"),
        success_selectors=("#application_confirmation:visible", ".application-confirmation:visible"),
        success_phrases=("thank you for applying", "application has been submitted", "application received", "we have received your application"),
    ),
    "lever": ATSConnectorSpec(
        connector_id="lever",
        name="Lever",
        host_patterns=(r"(^|\.)jobs\.lever\.co$", r"(^|\.)jobs\.eu\.lever\.co$"),
        scope_selectors=("form#application-form", "form.application-form", "div.application-page form", "form", "main"),
        apply_cta_selectors=("a.postings-btn:has-text('Apply'):visible", "a:has-text('Apply for this job'):visible", "button:has-text('Apply'):visible"),
        field_mappings=(
            ("full_name", "input[name='name']:visible, input[placeholder*='Full name' i]:visible"),
            ("email", "input[name='email']:visible, input[type='email']:visible"),
            ("phone", "input[name='phone']:visible, input[type='tel']:visible"),
            ("location", "input[name='location']:visible, input[aria-label*='Current location' i]:visible"),
            ("linkedin", "input[name='urls[LinkedIn]']:visible, input[name*='linkedin' i]:visible"),
            ("github", "input[name='urls[GitHub]']:visible, input[name*='github' i]:visible"),
            ("portfolio", "input[name='urls[Portfolio]']:visible, input[name='urls[Other]']:visible"),
        ),
        resume_selectors=("input#resume-upload-input", "input[name='resume'][type='file']", "input[type='file']"),
        next_selectors=("button:has-text('Next'):visible",),
        submit_selectors=("button#btn-submit:visible", "button:has-text('Submit application'):visible", "button[type='submit']:visible"),
        success_selectors=("[data-qa='application-confirmation']:visible", ".application-confirmation:visible"),
        success_phrases=("application submitted", "thank you for applying", "your application has been received"),
    ),
    "workday": ATSConnectorSpec(
        connector_id="workday",
        name="Workday",
        host_patterns=(r"(^|\.)[^/]+\.myworkdayjobs\.com$", r"(^|\.)[^/]+\.myworkdaysite\.com$"),
        scope_selectors=("[data-automation-id='applyFlowPage']", "[data-automation-id='mainContent']", "form", "main"),
        apply_cta_selectors=(
            "a[data-automation-id='adventureButton']:visible",
            "button[data-automation-id='applyButton']:visible",
            "a:has-text('Apply'):visible",
            "button:has-text('Apply'):visible",
        ),
        field_mappings=(
            ("first_name", "input[data-automation-id='legalNameSection_firstName']:visible, input[name*='firstName' i]:visible"),
            ("last_name", "input[data-automation-id='legalNameSection_lastName']:visible, input[name*='lastName' i]:visible"),
            ("email", "input[data-automation-id='email']:visible, input[type='email']:visible"),
            ("phone", "input[data-automation-id='phone-number']:visible, input[type='tel']:visible"),
            ("location", "input[data-automation-id='addressSection_city']:visible, input[name*='city' i]:visible"),
            ("linkedin", "input[data-automation-id*='linkedin' i]:visible, input[name*='linkedin' i]:visible"),
        ),
        resume_selectors=("input[data-automation-id='file-upload-input-ref']", "input[type='file']"),
        next_selectors=(
            "button[data-automation-id='bottom-navigation-next-button']:visible",
            "button:has-text('Save and Continue'):visible",
            "button:has-text('Next'):visible",
        ),
        submit_selectors=(
            "button[data-automation-id='bottom-navigation-submit-button']:visible",
            "button:has-text('Submit'):visible",
        ),
        success_selectors=("[data-automation-id='applicationSubmitted']:visible", "[data-automation-id='confirmationPage']:visible"),
        success_phrases=("application submitted", "thank you for applying", "your application has been submitted"),
        account_wall_phrases=(
            "create account",
            "create an account",
            "sign in to continue",
            "already have an account",
            "sign in with workday",
        ),
        account_wall_selectors=(
            "button[data-automation-id='createAccountSubmitButton']:visible",
            "a[data-automation-id='createAccountLink']:visible",
            "[data-automation-id='signInContent']:visible",
        ),
    ),
    "ashby": ATSConnectorSpec(
        connector_id="ashby",
        name="Ashby",
        host_patterns=(r"(^|\.)jobs\.ashbyhq\.com$",),
        scope_selectors=("form[class*='ashby-application-form' i]", "div[class*='applicationForm' i]", "form", "main"),
        apply_cta_selectors=("button:has-text('Apply for this job'):visible", "a:has-text('Apply for this job'):visible", "button:has-text('Apply'):visible"),
        field_mappings=(
            ("full_name", "input[name='_systemfield_name']:visible, input[name*='name' i]:visible"),
            ("email", "input[name='_systemfield_email']:visible, input[type='email']:visible"),
            ("phone", "input[name*='phone' i]:visible, input[type='tel']:visible"),
            ("location", "input[name*='location' i]:visible"),
            ("linkedin", "input[name*='linkedin' i]:visible, input[placeholder*='linkedin' i]:visible"),
            ("github", "input[name*='github' i]:visible, input[placeholder*='github' i]:visible"),
            ("portfolio", "input[name*='website' i]:visible, input[name*='portfolio' i]:visible"),
        ),
        resume_selectors=("input[name='_systemfield_resume'][type='file']", "input[type='file']"),
        next_selectors=("button:has-text('Continue'):visible", "button:has-text('Next'):visible"),
        submit_selectors=("button:has-text('Submit Application'):visible", "button[type='submit']:visible"),
        success_selectors=("[class*='success' i]:visible",),
        success_phrases=("application was submitted", "application submitted", "thank you for applying"),
    ),
}


def detect_ats_connector(url: str) -> Optional[ATSConnectorSpec]:
    """Return a matching ATSConnectorSpec if url host belongs to Greenhouse, Lever, Workday, or Ashby."""
    if not url:
        return None
    try:
        host = (urlparse(url).hostname or "").lower().strip()
    except Exception:
        return None
    if not host:
        return None
    for spec in ATS_CONNECTORS.values():
        if any(re.search(pat, host) for pat in spec.host_patterns):
            return spec
    return None


def detect_ats_account_wall(page, spec: ATSConnectorSpec) -> Optional[str]:
    """Detect Workday-style forced account creation or signup gates on ATS portals."""
    try:
        for sel in spec.account_wall_selectors:
            if page.locator(sel).count() > 0:
                return f"{spec.name} forced account signup"
        body_low = (page.inner_text("body") or "")[:4000].lower()
        for phrase in spec.account_wall_phrases:
            if phrase in body_low:
                return phrase
    except Exception:
        pass
    return None


def detect_ats_success(page, spec: ATSConnectorSpec) -> bool:
    """Detect whether the ATS page shows a confirmed post-submit state."""
    try:
        for sel in spec.success_selectors:
            if page.locator(sel).count() > 0:
                return True
        body_low = (page.inner_text("body") or "")[:5000].lower()
        return any(phrase in body_low for phrase in spec.success_phrases)
    except Exception:
        return False


def _candidate_field_values(profile: ResumeProfile, candidate: CandidateSettings) -> Dict[str, str]:
    full = (candidate.full_name or profile.name or "").strip()
    parts = full.split()
    first = parts[0] if parts else ""
    last = " ".join(parts[1:]) if len(parts) > 1 else ""
    loc = (candidate.location or profile.location or "").strip()
    if not loc or loc.lower() in ("remote", "india / remote"):
        loc = "Pune, Maharashtra, India"
    return {
        "full_name": full,
        "first_name": first,
        "last_name": last,
        "email": (candidate.email or profile.email or "").strip(),
        "phone": (candidate.phone or profile.phone or "").strip(),
        "location": loc,
        "linkedin": (candidate.linkedin_url or profile.linkedin_url or "").strip(),
        "github": (candidate.github_url or profile.github_url or "").strip(),
        "portfolio": (candidate.portfolio_url or candidate.github_url or profile.linkedin_url or "").strip(),
    }


def fill_ats_connector_fields(
    page,
    spec: ATSConnectorSpec,
    profile: ResumeProfile,
    candidate: CandidateSettings,
    resume_path: Optional[Path],
    step_ms: int,
    automation: Optional[AutomationSettings] = None,
    llm_audit_log: Optional[List[str]] = None,
) -> bool:
    """Populate ATS-specific selectors then run shared screening/radio/select/checkbox completion."""
    filled = False
    values = _candidate_field_values(profile, candidate)
    type_pause = max(250, step_ms // 3)

    for key, sel in spec.field_mappings:
        val = values.get(key, "")
        if not val:
            continue
        loc = page.locator(sel).first
        if loc.count() > 0:
            try:
                if not (loc.input_value() or "").strip():
                    loc.scroll_into_view_if_needed()
                    loc.click()
                    loc.fill(val)
                    page.wait_for_timeout(type_pause)
                    filled = True
            except Exception:
                pass

    if resume_path and resume_path.exists():
        for rsel in spec.resume_selectors:
            finput = page.locator(rsel).first
            if finput.count() > 0:
                try:
                    finput.set_input_files(str(resume_path))
                    page.wait_for_timeout(max(1200, step_ms))
                    filled = True
                    break
                except Exception:
                    pass

    # Shared screening helper fills remaining selects, work-auth/sponsorship radios, checkboxes, numeric fields
    if _fill_modal_step_fields(
        page,
        profile,
        candidate,
        resume_path,
        step_ms,
        scope_selectors=spec.scope_selectors,
        automation=automation,
        llm_audit_log=llm_audit_log,
    ):
        filled = True

    # Ensure work-auth / sponsorship labels not wrapped in <fieldset> also get answered cleanly
    try:
        groups = page.locator("div.field:visible, div[class*='question' i]:visible, [role='radiogroup']:visible")
        for idx in range(min(12, groups.count())):
            grp = groups.nth(idx)
            if grp.locator("input[type='radio']").count() == 0:
                continue
            if grp.locator("input[type='radio']:checked").count() > 0:
                continue
            q_txt = (grp.inner_text() or "").strip()
            choice = infer_boolean_choice(q_txt, candidate)
            lbl = grp.locator(f"label:has-text('{choice}')").first
            if lbl.count() > 0:
                lbl.scroll_into_view_if_needed()
                lbl.click()
                page.wait_for_timeout(type_pause)
                filled = True
    except Exception:
        pass

    return filled


def apply_with_ats_page(
    page,
    spec: ATSConnectorSpec,
    job: JobListing,
    cfg: AppConfig,
    profile: ResumeProfile,
    resume_path: Optional[Path],
    step_ms: int,
    cleanup_fn: Optional[Callable[[], None]] = None,
    progress_cb: Optional[Callable[[str, str], None]] = None,
) -> Tuple[ApplicationStatus, str, str]:
    """Execute ATS-tailored multi-step apply on an already-navigated Playwright page."""
    def _done():
        if cleanup_fn:
            cleanup_fn()

    def _emit(step_name: str, detail: str = "") -> None:
        if progress_cb:
            try:
                progress_cb(step_name, detail)
            except Exception:
                pass

    gate = _detect_gate(page)
    if gate:
        _done()
        return (
            ApplicationStatus.ACTION_NEEDED_CAPTCHA,
            f"{spec.name} Paused (Gate)",
            f"Detected '{gate}' check on {spec.name}. Complete manually via Apply URL.",
        )

    acct_wall = detect_ats_account_wall(page, spec)
    if acct_wall:
        _done()
        return (
            ApplicationStatus.STOPPED_ATS_ACCOUNT,
            f"{spec.name} Account Required",
            f"{spec.name} requires creating an account ({acct_wall}); open Apply URL to sign up and finish.",
        )

    if _detect_login_wall(page):
        _done()
        return (
            ApplicationStatus.ACTION_NEEDED_CAPTCHA,
            f"{spec.name} Login Required",
            f"{spec.name} requires login before continuing. Open Apply URL to sign in.",
        )

    if detect_ats_success(page, spec):
        _done()
        return (
            ApplicationStatus.APPLIED,
            f"{spec.name} Verified Apply",
            f"Verified existing confirmation on {spec.name}.",
        )

    # Click Apply CTA if landing page shows job overview instead of form
    has_inputs = page.locator("input[type='email']:visible, input[type='file']:visible, form:visible").count() > 0
    if not has_inputs:
        for cta_sel in spec.apply_cta_selectors:
            cta = page.locator(cta_sel).first
            if cta.count() > 0 and cta.is_visible():
                cta.scroll_into_view_if_needed()
                page.wait_for_timeout(max(300, step_ms // 2))
                try:
                    with page.context.expect_page(timeout=2500) as popup_info:
                        cta.click()
                    new_pg = popup_info.value
                    new_pg.wait_for_load_state("domcontentloaded", timeout=20000)
                    page = new_pg
                except Exception:
                    pass
                page.wait_for_timeout(max(1500, step_ms))
                break

    acct_after = detect_ats_account_wall(page, spec)
    if acct_after:
        _done()
        return (
            ApplicationStatus.STOPPED_ATS_ACCOUNT,
            f"{spec.name} Account Required",
            f"{spec.name} requires creating an account ({acct_after}); open Apply URL to sign up.",
        )

    if _detect_gate(page):
        _done()
        return (
            ApplicationStatus.ACTION_NEEDED_CAPTCHA,
            f"{spec.name} Paused (Gate)",
            f"Detected security check on {spec.name} application form.",
        )

    last_err = ""
    submit_joined = ", ".join(spec.submit_selectors)
    next_joined = ", ".join(spec.next_selectors)
    llm_audit_log: List[str] = []

    def _with_llm(note: str) -> str:
        return f"{note} | LLM QA: {'; '.join(llm_audit_log)}" if llm_audit_log else note

    for _ in range(10):
        _emit(f"Filling {spec.name} Step {_ + 1}", job.title)
        fill_ats_connector_fields(
            page,
            spec,
            profile,
            cfg.candidate,
            resume_path,
            step_ms,
            automation=cfg.automation,
            llm_audit_log=llm_audit_log,
        )

        submit_btn = page.locator(submit_joined).first if submit_joined else None
        if submit_btn and submit_btn.count() > 0 and submit_btn.is_visible():
            _emit(f"Submitting {spec.name}", job.title)
            submit_btn.scroll_into_view_if_needed()
            page.wait_for_timeout(max(400, step_ms // 2))
            submit_btn.click()
            page.wait_for_timeout(max(2500, step_ms * 2))

            if _detect_gate(page):
                _done()
                return (
                    ApplicationStatus.ACTION_NEEDED_CAPTCHA,
                    f"{spec.name} Paused (Gate)",
                    f"Detected security check after clicking Submit on {spec.name}.",
                )
            if detect_ats_success(page, spec):
                _done()
                return (
                    ApplicationStatus.APPLIED,
                    f"{spec.name} Auto-Apply",
                    _with_llm(f"Confirmed application submission on {spec.name} ({resume_path.name if resume_path else 'profile'})."),
                )
            err = _collect_modal_error_details(page)
            _done()
            return (
                ApplicationStatus.ACTION_NEEDED_FORM,
                f"{spec.name} Submit Unconfirmed",
                _with_llm(f"Clicked Submit on {spec.name}, not confirmed: {err or 'please verify required fields on Apply URL.'}"),
            )

        next_btn = page.locator(next_joined).first if next_joined else None
        if next_btn and next_btn.count() > 0 and next_btn.is_visible():
            next_btn.scroll_into_view_if_needed()
            page.wait_for_timeout(max(350, step_ms // 2))
            next_btn.click()
            page.wait_for_timeout(max(1400, step_ms))
            if _detect_gate(page):
                _done()
                return (
                    ApplicationStatus.ACTION_NEEDED_CAPTCHA,
                    f"{spec.name} Paused (Gate)",
                    f"Detected security check during {spec.name} multi-step apply.",
                )
            acct_step = detect_ats_account_wall(page, spec)
            if acct_step:
                _done()
                return (
                    ApplicationStatus.STOPPED_ATS_ACCOUNT,
                    f"{spec.name} Account Required",
                    f"{spec.name} paused at account signup ({acct_step}).",
                )
            last_err = _collect_modal_error_details(page)
            if last_err:
                break
        else:
            last_err = _collect_modal_error_details(page)
            break

    if detect_ats_success(page, spec):
        _done()
        return (
            ApplicationStatus.APPLIED,
            f"{spec.name} Verified Apply",
            f"Verified confirmation on {spec.name}.",
        )

    _done()
    return (
        ApplicationStatus.ACTION_NEEDED_FORM,
        f"{spec.name} Form Review",
        _with_llm(f"Pending on {spec.name}: {last_err or 'custom employer questions require review.'}"),
    )


def apply_on_ats_connector(
    spec: ATSConnectorSpec,
    job: JobListing,
    cfg: AppConfig,
    profile: ResumeProfile,
    browser_profiles_dir: Optional[Path] = None,
    resume_override: Optional[Path] = None,
    progress_cb: Optional[Callable[[str, str], None]] = None,
) -> Tuple[ApplicationStatus, str, str]:
    """Open an ATS job URL in Playwright and run its dedicated connector."""
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        return ApplicationStatus.ACTION_NEEDED_SETUP, "Playwright Unavailable", str(exc)

    resume_path = resume_override or (Path(cfg.resume_path) if cfg.resume_path else None)
    profile_dir = resolve_profile_dir(browser_profiles_dir or Path("data/browser_profiles"), "shared_session")
    step_ms = max(600, int(getattr(cfg.automation, "action_delay_ms", 1200) or 1200))

    try:
        with sync_playwright() as p:
            ctx, page, is_cdp = _launch_or_attach_context(
                p,
                profile_dir,
                headless=cfg.automation.browser_headless,
                browser_channel=cfg.automation.browser_channel,
                cdp_url=cfg.automation.cdp_url,
            )

            def _cleanup():
                try:
                    if is_cdp:
                        page.close()
                    else:
                        ctx.close()
                except Exception:
                    pass

            target_url = job.apply_url or job.url
            page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(max(1800, step_ms))
            return apply_with_ats_page(
                page=page,
                spec=spec,
                job=job,
                cfg=cfg,
                profile=profile,
                resume_path=resume_path,
                step_ms=step_ms,
                cleanup_fn=_cleanup,
                progress_cb=progress_cb,
            )
    except Exception as exc:
        return (
            ApplicationStatus.STOPPED_BROWSER_ERROR,
            f"{spec.name} Browser Error",
            f"Could not complete {spec.name} application: {exc}",
        )
