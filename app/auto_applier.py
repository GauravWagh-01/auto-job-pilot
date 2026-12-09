"""Auto-apply engine supporting Email (SMTP) and Playwright web forms.

Strictly respects anti-bot / CAPTCHA / login gates: if detected, never attempts
to solve or bypass them; marks the job 'Action Needed (CAPTCHA/Login)' so the
user can complete it manually from the dashboard or Excel tracker.
"""

from __future__ import annotations

import mimetypes
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Callable, Optional

from app.config import AppConfig
from app.models import ApplicationRecord, ApplicationStatus, MatchResult, ResumeProfile, classify_stop_category
from app.portals.ats_connectors import apply_on_ats_connector, detect_ats_connector
from app.portals.browser_portal import (
    apply_on_browser_portal,
    has_saved_session,
    resolve_profile_dir,
    run_smart_multi_step_apply,
)
from app.portals.registry import list_all_portal_specs


GATE_INDICATORS = (
    "captcha",
    "recaptcha",
    "hcaptcha",
    "turnstile",
    "verify you are human",
    "are you a robot",
    "checking your browser",
    "cloudflare",
    "sign in to apply",
    "log in to apply",
    "create an account to apply",
)


def _build_cover_note(match: MatchResult, cfg: AppConfig, profile: ResumeProfile) -> str:
    c = cfg.candidate
    name = c.full_name or profile.name or "Applicant"
    email = c.email or profile.email or cfg.email.smtp_user
    phone = c.phone or profile.phone or ""
    matched_str = ", ".join(match.matched_skills[:6]) if match.matched_skills else "relevant technical & domain skills"

    return c.cover_note_template.format(
        job_title=match.job.title,
        company=match.job.company,
        matched_skills=matched_str,
        candidate_name=name,
        candidate_email=email,
        candidate_phone=phone,
    )


def _send_email_application(
    match: MatchResult,
    cfg: AppConfig,
    profile: ResumeProfile,
    resume_path: Optional[Path],
) -> None:
    msg = EmailMessage()
    c = cfg.candidate
    sender = cfg.email.smtp_user or c.email or profile.email
    candidate_name = c.full_name or profile.name or "Candidate"

    msg["From"] = f"{candidate_name} <{sender}>" if sender else candidate_name
    msg["To"] = match.job.apply_email
    msg["Subject"] = f"Application for {match.job.title} - {candidate_name}"
    msg.set_content(_build_cover_note(match, cfg, profile))

    if resume_path and resume_path.exists():
        ctype, _ = mimetypes.guess_type(str(resume_path))
        maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
        msg.add_attachment(
            resume_path.read_bytes(),
            maintype=maintype,
            subtype=subtype,
            filename=resume_path.name,
        )

    with smtplib.SMTP(cfg.email.smtp_host, cfg.email.smtp_port, timeout=25) as server:
        server.starttls()
        server.login(cfg.email.smtp_user, cfg.email.smtp_password)
        server.send_message(msg)


def _try_browser_apply(
    match: MatchResult,
    cfg: AppConfig,
    profile: ResumeProfile,
    resume_path: Optional[Path],
    browser_profiles_dir: Optional[Path] = None,
) -> tuple[ApplicationStatus, str, str]:
    """Attempt standard web form application via Playwright; pause on CAPTCHA/login gates."""
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        return (
            ApplicationStatus.ACTION_NEEDED_SETUP,
            "Browser Unavailable",
            f"Playwright import failed: {exc}",
        )

    c = cfg.candidate
    name = (c.full_name or profile.name or "").strip()
    name_parts = name.split()
    first_name = name_parts[0] if name_parts else ""
    last_name = " ".join(name_parts[1:]) if len(name_parts) > 1 else ""
    email = c.email or profile.email
    phone = c.phone or profile.phone

    def _check_gate(pg) -> Optional[str]:
        title_low = (pg.title() or "").lower()
        body_text = (pg.inner_text("body") or "")[:5000].lower()
        combined = f"{title_low} {body_text}"
        text_gates = (
            "just a moment",
            "verify you are human",
            "are you a robot",
            "checking your browser",
            "attention required",
            "security verification",
            "sign in to apply",
            "log in to apply",
            "create an account to apply",
        )
        for indicator in text_gates:
            if indicator in combined:
                return indicator
        for sel in (
            "iframe[src*='recaptcha' i]:visible",
            "iframe[src*='hcaptcha' i]:visible",
            "iframe[src*='turnstile' i]:visible",
            ".g-recaptcha:visible",
            ".h-captcha:visible",
            ".cf-turnstile:visible",
        ):
            try:
                if pg.locator(sel).count() > 0:
                    return "captcha"
            except Exception:
                pass
        return None

    def _find_mailto(pg) -> str:
        ignored_addrs = (
            "noreply@", "no-reply@", "donotreply@", "support@", "privacy@",
            "hello@remotive", "contact@remotive", "jobs@remotive",
            "hello@remoteok", "hi@remoteok", "hello@jobicy", "hello@himalayas",
        )
        loc = pg.locator("a[href^='mailto:' i]").first
        if loc.count() > 0:
            href = (loc.get_attribute("href") or "").strip()
            addr = href.split(":", 1)[1].split("?", 1)[0].strip() if ":" in href else ""
            low_addr = addr.lower()
            if addr and not any(low_addr.startswith(p) for p in ignored_addrs):
                return addr
        return ""

    try:
        with sync_playwright() as p:
            if cfg.automation.cdp_url:
                browser = p.chromium.connect_over_cdp(cfg.automation.cdp_url.strip())
                ctx = browser.contexts[0] if browser.contexts else browser.new_context()
                page = ctx.new_page()
                is_cdp = True
            else:
                browser = p.chromium.launch(headless=cfg.automation.browser_headless)
                ctx = browser
                page = browser.new_page()
                is_cdp = False

            def _cleanup():
                if is_cdp:
                    page.close()
                else:
                    ctx.close()

            page.goto(match.job.apply_url or match.job.url, wait_until="domcontentloaded", timeout=25000)
            page.wait_for_timeout(1500)

            gate = _check_gate(page)
            if gate:
                _cleanup()
                return (
                    ApplicationStatus.ACTION_NEEDED_CAPTCHA,
                    "Browser Paused (Gate Detected)",
                    f"Detected '{gate}' gate on apply page. Complete manually via Job URL.",
                )

            # Check if landing page exposes a direct HR mailto: link
            found_email = _find_mailto(page)
            if found_email and cfg.email.smtp_enabled and cfg.email.smtp_user and cfg.email.smtp_password:
                match.job.apply_email = found_email
                _send_email_application(match, cfg, profile, resume_path)
                _cleanup()
                return (
                    ApplicationStatus.APPLIED,
                    f"Email Auto-Apply ({found_email})",
                    f"Found {found_email} on job page and sent resume via SMTP.",
                )

            step_ms = max(600, int(getattr(cfg.automation, "action_delay_ms", 1200) or 1200))
            ats_apply_selectors = (
                "a:has-text('Apply for this position'):visible",
                "a:has-text('Apply for this job'):visible",
                "button:has-text('Apply for this job'):visible",
                "a:has-text('Apply Now'):visible",
                "button:has-text('Apply Now'):visible",
                "a.btn:has-text('Apply'):visible",
            )
            has_form = page.locator("input[type='file']:visible, input[type='email']:visible, input[name*='email' i]:visible").count() > 0
            if not has_form:
                for sel in ats_apply_selectors:
                    cta = page.locator(sel).first
                    if cta.count() > 0 and cta.is_visible():
                        href = (cta.get_attribute("href") or "").strip()
                        if href.lower().startswith("mailto:") and cfg.email.smtp_enabled and cfg.email.smtp_user and cfg.email.smtp_password:
                            addr = href.split(":", 1)[1].split("?", 1)[0].strip()
                            match.job.apply_email = addr
                            _send_email_application(match, cfg, profile, resume_path)
                            _cleanup()
                            return (
                                ApplicationStatus.APPLIED,
                                f"Email Auto-Apply ({addr})",
                                f"Sent application email to {addr}.",
                            )
                        break

            return run_smart_multi_step_apply(
                page=page,
                portal_name=match.job.source or "ATS Web Form",
                portal_id="ats",
                cfg=cfg,
                profile=profile,
                resume_path=resume_path,
                target_url=match.job.apply_url or match.job.url,
                step_ms=step_ms,
                easy_apply_selectors=ats_apply_selectors if not has_form else (),
                cleanup_fn=_cleanup,
                requires_login=True,
            )
    except Exception as exc:
        return (
            ApplicationStatus.STOPPED_BROWSER_ERROR,
            "Browser Error",
            f"Could not complete web form automatically: {exc}",
        )


def _find_browser_spec(source_name: str, cfg: AppConfig):
    low = source_name.lower().strip()
    for spec in list_all_portal_specs(cfg.custom_portals):
        if spec.kind == "browser" and (spec.portal_id == low or spec.name.lower() == low):
            return spec
    return None


def apply_to_job(
    match: MatchResult,
    cfg: AppConfig,
    profile: ResumeProfile,
    browser_profiles_dir: Optional[Path] = None,
    resume_override: Optional[Path] = None,
    profile_name: str = "",
    force_apply: bool = False,
    progress_cb: Optional[Callable[[str, str], None]] = None,
) -> ApplicationRecord:
    """Apply to a matched job using the best compliant method available."""
    def _step(name: str, detail: str = "") -> None:
        if progress_cb:
            try:
                progress_cb(name, detail)
            except Exception:
                pass
    now = datetime.now(timezone.utc)
    expected_dt = (now + timedelta(days=cfg.automation.expected_result_days)).strftime("%Y-%m-%d")
    resume_path = resume_override or (Path(cfg.resume_path) if cfg.resume_path else None)
    resume_name = resume_path.name if resume_path else ""
    prof_label = profile_name or "Default"

    def _record(method: str, status: ApplicationStatus, channel: str, notes: str) -> ApplicationRecord:
        submitted_statuses = {
            ApplicationStatus.APPLIED,
            ApplicationStatus.EMAIL_CONFIRMED,
            ApplicationStatus.ASSESSMENT,
            ApplicationStatus.INTERVIEW,
            ApplicationStatus.OFFER,
            ApplicationStatus.FOLLOW_UP_DUE,
        }
        return ApplicationRecord(
            job_id=match.job.job_id,
            title=match.job.title,
            company=match.job.company,
            source=match.job.source,
            match_score=match.score,
            matched_skills=match.matched_skills,
            applied_at=now,
            apply_method=method,
            expected_result_date=expected_dt if status in submitted_statuses else "",
            status=status.value,
            status_channel=channel,
            last_checked_at=now,
            status_notes=notes,
            job_url=match.job.url,
            apply_url=match.job.apply_url,
            profile_name=prof_label,
            resume_used=resume_name,
            stop_category=classify_stop_category(status.value, notes, method),
        )

    if cfg.automation.dry_run:
        return _record(
            "Simulated (Dry Run)",
            ApplicationStatus.DRY_RUN,
            "Dry Run Mode (No real submission)",
            f"Matched: {match.reason} | Profile: {prof_label} | Resume: {resume_name or 'N/A'}",
        )

    if not cfg.automation.auto_apply and not force_apply:
        return _record(
            "Auto-Apply Off (Search Only)",
            ApplicationStatus.MATCHED_READY,
            "Click '⚡ Apply' or turn Auto Apply ON",
            f"Matched ({match.score}%): {match.reason} | Profile: {prof_label}",
        )

    # Path A: Direct Email Apply
    if match.job.apply_email and cfg.email.smtp_enabled and cfg.email.smtp_user and cfg.email.smtp_password:
        _step("Sending Email Application", match.job.apply_email)
        try:
            _send_email_application(match, cfg, profile, resume_path)
            return _record(
                f"Email Auto-Apply ({match.job.apply_email})",
                ApplicationStatus.APPLIED,
                "Email Reply (IMAP Auto-Tracked)",
                f"Sent {resume_name or 'resume'} & cover note to {match.job.apply_email}.",
            )
        except Exception as exc:
            return _record(
                "Email Failed",
                ApplicationStatus.ACTION_NEEDED_SETUP,
                "Manual Email / Portal",
                f"SMTP send failed: {exc}",
            )

    # Path B: Portal-specific Authenticated Browser Session Apply (Naukri, LinkedIn, Indeed, etc.)
    spec = _find_browser_spec(match.job.source, cfg)
    if spec and browser_profiles_dir is not None:
        profile_dir = resolve_profile_dir(browser_profiles_dir, spec.portal_id)
        if cfg.automation.cdp_url or has_saved_session(profile_dir) or cfg.automation.enable_browser_apply:
            _step(f"Opening {spec.name}", match.job.title)
            status, method, notes = apply_on_browser_portal(
                spec,
                match.job,
                cfg,
                profile,
                profile_dir,
                resume_override=resume_path,
                progress_cb=progress_cb,
            )
            channel = (
                "Email + Portal Tracker (IMAP Auto-Tracked)"
                if status == ApplicationStatus.APPLIED
                else f"Manual {spec.name} Action Required"
            )
            return _record(method, status, channel, notes)

    # Path B2: Dedicated ATS Connectors (Greenhouse, Lever, Workday, Ashby) before generic form fill
    ats_url = match.job.apply_url or match.job.url
    ats_spec = detect_ats_connector(ats_url)
    if ats_spec and (cfg.automation.enable_browser_apply or force_apply):
        _step(f"Opening {ats_spec.name} ATS", ats_url)
        status, method, notes = apply_on_ats_connector(
            ats_spec,
            match.job,
            cfg,
            profile,
            browser_profiles_dir=browser_profiles_dir,
            resume_override=resume_path,
            progress_cb=progress_cb,
        )
        channel = (
            "Email Reply (IMAP Auto-Tracked)"
            if status == ApplicationStatus.APPLIED
            else f"Manual {ats_spec.name} Action Required"
        )
        return _record(method, status, channel, notes)

    # Path C: Generic Browser Form Auto-Apply (when enabled or explicitly clicked)
    if (cfg.automation.enable_browser_apply or force_apply) and (match.job.apply_url or match.job.url):
        _step("Opening ATS Form", match.job.apply_url or match.job.url)
        status, method, notes = _try_browser_apply(
            match, cfg, profile, resume_path, browser_profiles_dir=browser_profiles_dir
        )
        channel = (
            "Email Reply (IMAP Auto-Tracked)"
            if status == ApplicationStatus.APPLIED
            else "Manual Portal Action Required"
        )
        return _record(method, status, channel, notes)

    # Path D: No automated channel available yet -> save to Excel for 1-click user completion
    if match.job.apply_email:
        note = f"Job accepts email ({match.job.apply_email}) — enable SMTP App Password in Settings to auto-send."
    else:
        note = "External portal link — enable Browser Auto-Apply or open Job URL to apply."

    return _record(
        "Pending Setup / Manual",
        ApplicationStatus.ACTION_NEEDED_SETUP,
        "Portal + Email (IMAP Tracked once applied)",
        note,
    )
