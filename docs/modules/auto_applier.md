# Module: `app/auto_applier.py`

## Purpose
Executes the application strategy for a matched job (`MatchResult`) and returns a populated `ApplicationRecord`.

## Source Path
`app/auto_applier.py`

## Entry Point
`apply_to_job(match, cfg, profile, browser_profiles_dir=None, resume_override=None, profile_name="", force_apply=False) -> ApplicationRecord`

## Execution Priority Paths
1. **Dry Run (`cfg.automation.dry_run`)**: Returns `ApplicationStatus.DRY_RUN` without external requests.
2. **Search-Only Gate (`not cfg.automation.auto_apply and not force_apply`)**: Returns `ApplicationStatus.MATCHED_READY` so the user can review and click `⚡ Apply` manually.
3. **Path A — Direct Email Apply (`match.job.apply_email` + SMTP configured)**:
   - Calls `_send_email_application(...)` via `smtplib.SMTP(..., 587).starttls()`, attaching `resume_override or cfg.resume_path`.
   - Returns `APPLIED` (`Email Reply (IMAP Auto-Tracked)`), or `ACTION_NEEDED_SETUP` on SMTP failure.
4. **Path B — Portal-Specific Authenticated Session (`_find_browser_spec`)**:
   - Delegates to `apply_on_browser_portal(...)` (with optional `progress_cb`).
5. **Path B2 — Dedicated ATS Connectors (`detect_ats_connector`)**:
   - Runs before the generic 1-hop fallback for `boards.greenhouse.io`, `jobs.lever.co`, `*.myworkdayjobs.com`, and `jobs.ashbyhq.com`, delegating to `apply_on_ats_connector(...)`.
6. **Path C — Generic ATS / Web Form Auto-Apply (`enable_browser_apply or force_apply`)**:
   - Calls `_try_browser_apply(...)` (supports `cdp_url` or Chromium headless).
   - Checks visible gates (`_check_gate`, never bypassing) and direct employer `mailto:` links (`_find_mailto`).
   - Delegates form completion to `run_smart_multi_step_apply(...)` from `app/portals/browser_portal.py`, giving Remotive/Arbeitnow/RemoteOK/Himalayas/Jobicy and external ATS pages the same cross-platform screening-question answering, multi-step navigation, slower pacing, post-submit verification, and stop-category classification.
7. **Path D — Setup Fallback**: Returns `ACTION_NEEDED_SETUP` with actionable notes.
