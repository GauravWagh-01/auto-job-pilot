# Auto Job Pilot — Latest Website Architecture & Gemini Argon Improvement Guide

> **Last Updated:** 2026-12-09  
> **Target Audience:** Gemini Argon and future AI coding agents extending Auto Job Pilot (`http://127.0.0.1:8765/`).

---

## 1. Latest System & Website Upgrades (Completed)

### A. User-Friendly UI with 9 Independent Functional Sections
`app/static/index.html` was restructured from crowded multi-purpose views into **independent single-responsibility sections**, each reachable via the enhanced grouped sidebar, dynamic top navbar, or URL hash:

| Sidebar Group | Hash / Section | Function & Responsibility |
|---|---|---|
| **Monitor** | `#overview` | Command Overview: KPI cards, **Stop-Reason Category cards**, Setup Checklist, recent applications, and recent background logs |
| **Monitor** | `#engine` | Search & Auto-Apply Engine: active sources, last cycle metrics (`fetched`, `matched`, `applied`, `action_needed`), quick execution toggles (`enabled`, `auto_apply`, `dry_run`, `enable_browser_apply`), and cycle errors |
| **Prepare Resumes** | `#resumes` | Default Resume upload + Resume Folder sync (`Scan Folder` / `Pick Local Folder`) + Active/Paused profile cards with 1-click **Pause/Activate** |
| **Prepare Resumes** | `#latex` | Dedicated LaTeX Tailor & PDF Studio: `.tex` editor, Target Roles, Extra Skills, Sample LaTeX loader, live **Preview Tailored PDF** |
| **Connect & Track** | `#portals` | Job Portals & Login: filter/search 15+ portals, `Open Tab`, `Shared Tab`, cookie JSON/token import, custom website builder, and **✓ Verify Sessions** |
| **Connect & Track** | `#stopped` | **Stopped Applications by Category**: visual breakdown of every non-applied/paused application grouped by stop reason (`CAPTCHA / Security Gate`, `Login / Session Expired`, `Screening Questions / Form Review`, `Submit Unconfirmed`, `External Company Site`, `Job Closed / No Apply Button`, `Browser / Network Error`, `Portal Busy / Daily Limit`, `Email / Browser Setup`), with **Retry Category**, per-row **⚡ Retry**, **Open ↗**, and **✕ Dismiss** |
| **Connect & Track** | `#tracker` | Excel Applications Tracker: full-width table with Status filter, Stop Category filter, search box, inline status dropdown, `📂 Open Excel`, `⬇ .xlsx` |
| **System** | `#settings` | Candidate Profile, **Screening Question Auto-Answers** (Notice Period, Current/Expected CTC, LinkedIn/GitHub URLs, Work Auth, Relocation, Sponsorship), Gmail SMTP/IMAP, and 24/7 Schedule + Pacing + CDP Engine |
| **System** | `#logs` | Live System Capabilities Health grid (`Playwright`, `LaTeX Engine`, `CDP Reachability`, `SMTP/IMAP`, `Active Profiles`, `Connected Portals`) + severity-filtered log viewer |

### B. Enhanced Sidebar, Top Navbar & Dynamic Web UX
- **Collapsible Grouped Sidebar (`☰`)**: Organizes all 9 independent functions under `Monitor`, `Prepare Resumes`, `Connect & Track`, and `System`, with live counts for Profiles, Portals, Stopped Jobs, and Tracked Jobs, plus a mobile slide-out drawer below `980px`.
- **Dynamic Top Navbar**:
  - Live pulsing **Cycle Running** indicator (`Cycle Running Live...` vs `Idle · 24/7 Ready`) powered by adaptive polling (`3s` while a cycle is running, `18s` when idle).
  - Global Quick Search bar (`Press /` shortcut anywhere) that jumps straight to `#tracker` and filters tracked jobs live.
  - Keyboard shortcuts: `/` focuses Quick Search; `Esc` closes modals and mobile drawer.

### C. Cross-Platform Smart Multi-Step Apply (`app/portals/browser_portal.py` & `app/auto_applier.py`)
The LinkedIn Easy Apply screening-question, pacing, and submission-verification engine (`run_smart_multi_step_apply` + `_fill_modal_step_fields`) now powers **all portals and generic ATS links**:
1. **Cross-Portal Scope Detection (`_resolve_form_scope`)**: Automatically adapts across LinkedIn (`.jobs-easy-apply-modal`), Naukri (`.chatbot_DrawerContent`, `.drawer-wrapper`), Indeed/Glassdoor/Internshala/Wellfound/Foundit/Cutshort/Instahyre/Unstop (`[role='dialog']`, `form`), and 1-hop external ATS forms (`Remotive`, `RemoteOK`, `Jobicy`, `Arbeitnow`, `Himalayas`).
2. **Screening Question Auto-Answering**:
   - Text/numeric inputs (`infer_screening_text_answer`): experience years per skill, notice period days, current/expected CTC (LPA or INR annual), CGPA/percentage, First/Last Name, LinkedIn/GitHub/Portfolio URLs, City autocomplete dropdown selection (`.basic-typeahead__selectable`), and Cover Letter / Why-join `textarea` responses.
   - Naukri conversational chatbot drawer support (`.chatbot_InputContainer` + `.sendMsg`).
   - `<select>` dropdowns (`pick_select_option`) and `<fieldset>` / `[role='radiogroup']` radio groups (`infer_boolean_choice`: visa sponsorship → `No`, work authorization / relocation → `Yes`).
   - Required checkboxes (terms, consent, company follow) and `<input type="file">` resume upload confirmation.
3. **Human-Paced Timing & Submission Verification**:
   - Configurable `apply_delay_seconds` (between jobs) and `action_delay_ms` (between form interactions).
   - Post-submit verification (`_verify_submission_outcome` & `_page_shows_applied_badge`): checks confirmation banners, `"Application submitted"` / `"Your application was sent"`, inline errors, and reloads LinkedIn job URLs to ensure the `"Application submitted"` badge is genuinely present before marking `Applied`.

### D. Automatic Stop-Reason Categorization (`app/models.py` & `app/excel_tracker.py`)
Whenever an application stops for any reason, `classify_stop_category()` and `ApplicationStatus` assign it a concrete category mirrored into `stop_category` in `job_applications.json` and Column 18 (**Stop Category**) in `job_applications.xlsx`:
- `CAPTCHA / Security Gate` (`Action Needed (CAPTCHA/Login)`)
- `Login / Session Expired` (`Action Needed (CAPTCHA/Login)`)
- `Screening Questions / Form Review` (`Action Needed (Form Review)`)
- `Submit Unconfirmed` (`Action Needed (Form Review)`)
- `External Company Site` (`Stopped (External Company Site)`)
- `Job Closed / No Apply Button` (`Stopped (Job Closed / No Apply)`)
- `Browser / Network Error` (`Stopped (Browser / Network Error)`)
- `Portal Busy / Daily Limit` (`Stopped (Portal Busy / Daily Limit)`)
- `Email / Browser Setup` (`Action Needed (Email/Browser Setup)`)

---

### E. Dedicated ATS Connectors (`app/portals/ats_connectors.py`)
- Added tailored connectors for **Greenhouse** (`boards.greenhouse.io`), **Lever** (`jobs.lever.co`), **Workday** (`*.myworkdayjobs.com`), and **Ashby** (`jobs.ashbyhq.com`), invoked in `auto_applier.py` before the generic 1-hop fallback and on 1-hop portal redirects.
- Added `STOPPED_ATS_ACCOUNT` (`"Stopped (ATS Account Required)"`) for Workday-style forced candidate signup gates cleanly mapped by `classify_stop_category()`.

### F. Live SSE Stream, Analytics Funnel, Grounded LLM QA & UI Polish
- **`GET /api/events`** (`app/main.py` + `JobPilotService.subscribe_events`): Real-time Server-Sent Events streaming `snapshot`, `cycle_start`, `job_step`, `job_status`, `cycle_finish`, and `log` frames into the Engine/Logs tabs and navbar `Cycle Running` indicator, with automatic polling fallback.
- **`GET /api/analytics`** (`compute_application_analytics` in `app/excel_tracker.py` + inline SVG funnel on `#overview`): Cumulative conversion funnel (`Applied > Email Confirmed > Assessment > Interview > Offer`) plus per-portal and per-profile conversion rates.
- **Grounded Ollama QA (`query_grounded_ollama_answer`)**: Optional strict fact-grounded fallback in `infer_screening_text_answer()` that never fabricates credentials/degrees and logs answered prompts to `status_notes`.
- **Stopped Tab Bulk Actions & Guidance**: Multi-select checkboxes, **Retry Selected** (`POST /api/jobs/bulk-apply`), **Dismiss Selected** (`POST /api/jobs/bulk-dismiss`), per-category **How to Fix** hints, and 1-click recommended fix actions.
- **UI Polish**: Dark/light theme toggle persisted in `localStorage` (`ajp_theme`), skeleton shimmer loaders, inline-SVG empty-state illustrations + CTAs, `aria-current="page"`, and sidebar keyboard arrow navigation.

## 2. Backend API Additions (`app/main.py`)
- `GET /api/events` — real-time SSE stream of cycles, job steps, statuses, and logs.
- `GET /api/analytics` — funnel stages and per-portal / per-profile conversion aggregates.
- `GET /api/jobs?status=&category=&source=` — returns filtered items plus `categories` breakdown counts.
- `POST /api/jobs/{job_id}/dismiss`, `POST /api/jobs/bulk-dismiss`, `POST /api/jobs/bulk-apply` — single or bulk retry/dismiss of stopped jobs.
- `POST /api/jobs/apply-pending?limit=10&status=&category=` — retries stopped jobs globally or by exact stop category/status.
- `POST /api/profiles/{profile_id}/toggle` — activates/pauses individual resume profiles.
- `GET /api/system/capabilities` — returns Playwright, LaTeX compiler, CDP reachability, SMTP/IMAP, active profiles, connected portals, and Excel lock/backup health.
- `POST /api/portals/verify-all` — runs session checks across enabled login portals.

---

## 3. Future Extension Notes for Gemini Argon

When prompting **Gemini Argon** on this repository (`C:\Users\gaura\.gemini\antigravity\scratch\auto-job-pilot`), use the structured workflow below to safely iterate on UI, AI question answering, and portal connectors without breaking invariants:

### Recommended Improvement Tasks for Gemini Argon
1. **LLM-Assisted Unfamiliar Question Answering (`browser_portal.py`)**:
   - When `infer_screening_text_answer()` returns `None` for a non-numeric free-text custom question inside `.jobs-easy-apply-modal` or an ATS `form`, optionally query local Ollama (`cfg.automation.use_ollama_scoring`) or configured Gemini API with strictly grounded facts from `ResumeProfile` + `CandidateSettings` (never fabricating credentials/degrees).
2. **Real-Time WebSocket / SSE Progress Stream (`main.py` + `index.html`)**:
   - Replace `3s`/`18s` HTTP polling with a `GET /api/events` Server-Sent Events (SSE) stream emitting per-job apply progress, live browser screenshots/step names, and instant `CycleSummary` updates into the **Search & Apply Engine** (`#engine`) and **Live Logs** (`#logs`) sections.
3. **Portal-Specific Connectors (`app/portals/registry.py`)**:
   - Add fine-tuned multi-step card & chatbot selectors for **Naukri Chatbot flows**, **Internshala assessment questions**, and common ATS hosts (`boards.greenhouse.io`, `jobs.lever.co`, `myworkdayjobs.com`, `jobs.ashbyhq.com`).
4. **Analytics & Conversion Funnel Charts (`#overview` & `#tracker`)**:
   - Add lightweight Canvas/SVG conversion charts inside `#overview` (Applied → Email Confirmed → Assessment → Interview → Offer rate by Portal & Resume Profile).
5. **Custom User Prompt Template for Gemini Argon**:
   ```text
   Context: Auto Job Pilot (FastAPI + APScheduler + Playwright + OpenPyXL + vanilla SPA in app/static/index.html).
   Read docs/README.md and docs/GEMINI_ARGON_WEBSITE_IMPROVEMENT_GUIDE.md first.
   Goal: <describe UI / ATS / analytics improvement here>.
   Constraints:
   - Never bypass CAPTCHAs, Cloudflare, or login walls (preserve ACTION_NEEDED_CAPTCHA).
   - Keep app/static/index.html dependency-free, semantic, XSS-safe (always use esc()), and modular per functional section.
   - Keep Windows pythonw.exe stdout/stderr safety and Excel PermissionError fallback intact.
   - Run .\.venv\Scripts\python.exe -m pytest -v after edits and verify live endpoints on http://127.0.0.1:8765.
   ```
