# Module: `app/portals/browser_portal.py`

## Purpose
Unified Playwright session manager for browser-based job portals: interactive multi-tab login, cookie normalization/import, CDP attachment to running Edge/Chrome, authenticated job searching, and multi-step Easy/Quick Apply.

## Source Path
`app/portals/browser_portal.py`

## Session & Profile Resolution
- **`resolve_profile_dir(browser_profiles_dir, portal_id) -> Path`**:
  - Prefers legacy `browser_profiles_dir / portal_id` if it already holds a Chromium `Cookies` SQLite DB; otherwise uses unified `browser_profiles_dir / "shared_session"` so SSO logins carry across portals.
- **`_launch_or_attach_context(playwright_obj, profile_dir, headless, browser_channel="chromium", cdp_url="")`**:
  - If `cdp_url` is set, attaches via `connect_over_cdp(cdp_url)` and opens a new tab (`is_cdp=True`, never closes user's browser).
  - Otherwise launches persistent context with `channel` (`"chrome"` / `"msedge"`) and automatically retries with built-in Playwright Chromium if a branded browser channel fails (e.g. Edge `exitCode=21` profile lock).

## Interactive Login & Cookie Import
- **`open_interactive_login(spec, portal_cfg, profile_dir, browser_channel="chromium", cdp_url="", timeout_seconds=240, on_complete=None)`**:
  - Uses `_INTERACTIVE_TAB_QUEUE` + `_INTERACTIVE_ACTIVE` so clicking Login on multiple portals opens new tabs inside the **same** browser window instead of spawning separate browsers.
  - Supports `LoginMethod.GOOGLE`, `LoginMethod.LINKEDIN`, `LoginMethod.CREDENTIALS` (prefill only), and manual `BROWSER_SESSION`.
  - Before closing `linkedin`, checks `ctx.cookies("https://www.linkedin.com")` for `li_at` AND verifies both `/feed` and `/jobs/search` load authenticated (`_verify_linkedin_feed_on_context`), catching lone-`li_at` redirect loops before marking connected.
- **`verify_portal_session(...) -> Tuple[bool, str]`** & **`clear_portal_cookies_in_profile(...)`**:
  - Live `/feed` verification after cookie import and domain-scoped cookie clearing on single-portal logout (never wiping `shared_session` used by other portals).
- **`normalize_cookies(raw_cookies) -> List[dict]`** & **`import_cookies_to_profile(profile_dir, raw_cookies, browser_channel="chromium", domain_url="") -> int`**:
  - Clears stale cookies for `domain_url` first (preventing `ERR_TOO_MANY_REDIRECTS`) and assigns a 30-day future `expires` timestamp when missing or `<= 0`.

## Gate Detection (Strict Non-Bypass)
- **`_detect_gate(page) -> Optional[str]`**: Checks visible text/title and **visible** CAPTCHA iframes — avoiding false positives on hidden `<script>` tags.
- **`_detect_login_wall(page) -> bool`**: Checks `/login`, `/nlogin`, `/auth`, `authwall`, `uas/login`, `/checkpoint` URLs, login wall phrases, and signed-out LinkedIn guest job pages (`Sign in` + `Join now` / sign-in modal).

## Search & Multi-Step Apply
- **`search_browser_portal(...) -> Tuple[List[JobListing], Optional[str]]`**: Locks per resolved `profile_dir`, waits up to 6.5s for `spec.card_selectors`, aborts on gate/login wall, extracts job cards.
- **`run_smart_multi_step_apply(...) -> Tuple[ApplicationStatus, str, str]`** & **`apply_on_browser_portal(...) -> Tuple[ApplicationStatus, str, str]`**:
  - Cross-platform apply engine shared across all 10+ browser portals (`LinkedIn`, `Naukri`, `Indeed`, `Internshala`, `Wellfound`, `Foundit`, `Glassdoor`, `Cutshort`, `Instahyre`, `Unstop`, custom websites) AND external ATS forms (`auto_applier._try_browser_apply`).
  - Resolves dynamic container scope (`_resolve_form_scope`: LinkedIn modal, Naukri chatbot drawer, dialogs, forms, `main`), handles popup tabs on Apply click, and attempts 1-hop external company ATS form fills.
  - Classifies stopped outcomes into granular categories (`ACTION_NEEDED_CAPTCHA`, `ACTION_NEEDED_EXTERNAL`, `STOPPED_CLOSED`, `STOPPED_BROWSER_ERROR`, `STOPPED_DAILY_LIMIT`, `ACTION_NEEDED_FORM`).
  - Uses human-paced delays (`cfg.automation.action_delay_ms`), 12-step modal navigation (`Next` / `Save & Next` / `Review` → `Submit application`), smart screening answers (`First/Last Name`, Cover Note textarea, Naukri chatbot inputs, City typeahead, numeric/years/notice/CTC/CGPA inputs, `<select>`, `<fieldset>`/`[role='radiogroup']` radios, checkboxes, resume upload), and `_verify_submission_outcome` post-submit verification. Also hands off 1-hop external redirects to `ats_connectors.py` when landing on Greenhouse, Lever, Workday, or Ashby.
- **`query_grounded_ollama_answer(...) -> Optional[str]`**: Strict grounded fallback in `infer_screening_text_answer()` when `cfg.automation.use_ollama_scoring` is `True` and no deterministic rule matches; refuses ungrounded facts (`grounded=false` -> `None`) and records every LLM-answered question in `llm_audit_log` / `status_notes`.
