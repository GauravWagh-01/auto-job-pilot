# Auto Job Pilot — AI Developer & Architecture Guide

> **Purpose:** Machine-friendly and human-friendly technical reference for extending **Auto Job Pilot 24/7**. Every module in `app/`, `scripts/`, and `tests/` has its own standalone specification in [`docs/modules/`](./modules/).

## 1. System Overview
Auto Job Pilot is a local Windows-first 24/7 career automation service (FastAPI + APScheduler + Playwright + OpenPyXL) that:
1. Parses resumes (`.pdf`, `.docx`, `.txt`, `.md`, `.tex`) or watches a local **Resume Folder** to auto-create multi-role profiles.
2. Tailors `.tex` (LaTeX) resumes per Job Description (JD) and compiles them to `.pdf` (native TeX if installed, otherwise Playwright Chromium PDF).
3. Searches jobs across public APIs (`Remotive`, `Arbeitnow`, `RemoteOK`, `Himalayas`, `Jobicy`) and authenticated browser portals (`Naukri`, `LinkedIn`, `Indeed`, `Internshala`, `Wellfound`, `Foundit`, `Glassdoor`, `Cutshort`, `Instahyre`, `Unstop`, plus custom portals).
4. Scores every job against all active profiles (choosing the best-fitting resume/profile per job with India/location awareness).
5. Auto-applies (via SMTP email attachment, portal-specific Easy/Quick Apply, or 1-hop ATS web form fill) — while **strictly refusing to bypass CAPTCHAs, Cloudflare, or login walls** (flagging them as `Action Needed (CAPTCHA/Login)`).
6. Persists all records in a lock-safe JSON cache (`data/tracker/job_applications.json`) mirrored to a formatted Excel workbook (`data/tracker/job_applications.xlsx`).
7. Scans an IMAP inbox for replies (`Email Confirmed`, `Assessment / Test`, `Interview Scheduled`, `Offer Received`, `Rejected`) and flags overdue follow-ups (`Follow-up Due`).

## 2. End-to-End Data Flow
```text
Resume Upload / Resume Folder / LaTeX Editor
        │
        ▼  (resume_parser.py)
ResumeProfile / ResumeSlot[]  ──►  ConfigStore (data/config.json)
        │
        ▼  (scheduler_service.py: APScheduler 30m / manual trigger)
search_all_sources() ──► match_jobs() per active ResumeSlot ──► Best (MatchResult, ResumeSlot)
        │
        ▼  (if LaTeX slot & auto_apply/dry_run)
tailor_and_compile_resume() ──► data/tailored_resumes/<job_id>_<profile_id>.pdf
        │
        ▼  (auto_applier.py)
   ┌────┴────────────────────────────────────────┐
   │ dry_run?  │  !auto_apply?  │  apply_email?  │  portal / web form?
   ▼           ▼                ▼                ▼
DRY_RUN   MATCHED_READY      SMTP Email     Playwright (browser_portal.py / _try_browser_apply)
   └────┬────────────────────────────────────────┘
        ▼
ExcelTracker.upsert_records() ──► job_applications.json + job_applications.xlsx
        │
        ▼  (every 15m via email_tracker.py)
IMAP Inbox Sync + Expected Result Date Check ──► ExcelTracker update
```

## 3. Runtime Directory Layout (`data/`)
| Path | Owner Module | Purpose |
|---|---|---|
| `data/config.json` | `app/config.py` | Persisted `AppConfig` (candidate, email, automation, portals, custom_portals, profiles) |
| `data/resume_profile.json` | `app/scheduler_service.py` | Default parsed `ResumeProfile` |
| `data/state.json` | `app/scheduler_service.py` | Last `CycleSummary` and recent 150 log lines |
| `data/resume/` | `app/main.py` | Uploaded resumes, `.tex` files, and `folder_imports/` |
| `data/tailored_resumes/` | `app/latex_resume.py` | Per-job JD-tailored `.tex` and compiled `.pdf` files |
| `data/tracker/job_applications.json` | `app/excel_tracker.py` | Lock-proof source-of-truth JSON cache |
| `data/tracker/job_applications.xlsx` | `app/excel_tracker.py` | Formatted Excel workbook (`Applications` + `Summary` sheets) |
| `data/browser_profiles/` | `app/portals/browser_portal.py` | Persistent Playwright profiles (`shared_session`, `linkedin`, `naukri`, etc.) |
| `data/logs/` | `app/daemon_entry.py`, `scheduler_service.py` | `pilot.log`, `service_out.log`, `service_err.log` |

## 4. Module Index (`docs/modules/`)
| Module | Doc File | Summary |
|---|---|---|
| `app/models.py` | [models.md](./modules/models.md) | Pydantic schemas & `ApplicationStatus` / `LoginMethod` enums |
| `app/config.py` | [config.md](./modules/config.md) | Settings models, secret masking, and JSON `ConfigStore` |
| `app/resume_parser.py` | [resume_parser.md](./modules/resume_parser.md) | PDF/DOCX/TXT/TEX text extraction and skill/role parsing |
| `app/latex_resume.py` | [latex_resume.md](./modules/latex_resume.md) | JD-aware LaTeX modification & native/Chromium PDF compiler |
| `app/job_searchers.py` | [job_searchers.md](./modules/job_searchers.md) | Public API feeds + browser portal search dispatcher |
| `app/job_matcher.py` | [job_matcher.md](./modules/job_matcher.md) | Deterministic skill/role/India-location scorer + optional Ollama |
| `app/portals/registry.py` | [portals_registry.md](./modules/portals_registry.md) | Declarative `PortalSpec` definitions for 15 portals + custom sites |
| `app/portals/ats_connectors.py` | [portals_ats_connectors.md](./modules/portals_ats_connectors.md) | Dedicated ATS handlers (Greenhouse, Lever, Workday, Ashby) & signup wall detection |
| `app/portals/browser_portal.py` | [portals_browser_portal.md](./modules/portals_browser_portal.md) | Shared Playwright session, login tab queue, Easy Apply & grounded Ollama fallback |
| `app/auto_applier.py` | [auto_applier.md](./modules/auto_applier.md) | Multi-path application dispatcher (Email, Portal, 1-hop ATS form) |
| `app/excel_tracker.py` | [excel_tracker.md](./modules/excel_tracker.md) | Thread-safe & lock-resilient Excel + JSON application tracker |
| `app/email_tracker.py` | [email_tracker.md](./modules/email_tracker.md) | IMAP inbox classifier & overdue follow-up detector |
| `app/scheduler_service.py` | [scheduler_service.md](./modules/scheduler_service.md) | 24/7 APScheduler coordinator, folder sync, multi-profile matching |
| `app/main.py` | [main_api.md](./modules/main_api.md) | FastAPI app factory, REST endpoints, SEO routes |
| `app/daemon_entry.py` + `scripts/*` | [daemon_and_scripts.md](./modules/daemon_and_scripts.md) | Silent Windows startup (`pythonw.exe`), VBS/PS1 installers, CDP launcher |
| `app/static/index.html` + `logo.svg` | [frontend_ui.md](./modules/frontend_ui.md) | 9-section modular SPA, grouped sidebar, dynamic top navbar, stop-category UI |
| **Gemini Argon Guide** | [GEMINI_ARGON_WEBSITE_IMPROVEMENT_GUIDE.md](./GEMINI_ARGON_WEBSITE_IMPROVEMENT_GUIDE.md) | Latest website updates, stop categories & Gemini Argon improvement playbook |
| `tests/*` | [tests.md](./modules/tests.md) | Pytest suite conventions, mocks, and Windows sandbox notes |

## 5. Critical Engineering Invariants for AI Agents
1. **No CAPTCHA/Auth Bypass:** Never add code to solve, click through, or evade CAPTCHAs, Cloudflare challenges, or auth walls. Always pause and return `ApplicationStatus.ACTION_NEEDED_CAPTCHA`.
2. **Preserve Secret Masking:** Passwords (`smtp_password`, `imap_password`, `portals[*].password`, `custom_portals[*].password`) are returned as `"********"` by `AppConfig.masked_dict()`. `ConfigStore.update_from_payload()` must skip `"********"` so saving UI settings never overwrites real secrets.
3. **Windows `pythonw.exe` Streams:** Under `pythonw.exe`, `sys.stdout` and `sys.stderr` are `None`, which crashes `uvicorn` logging unless redirected in `app/daemon_entry.py`.
4. **Windows Excel File Locks:** Users frequently keep `job_applications.xlsx` open. Never treat `.xlsx` as the sole read source; `ExcelTracker` reads `job_applications.json` first and falls back to `job_applications_latest.xlsx` when `os.replace` raises `PermissionError`.
5. **Windows Sandbox Testing:** Inside restricted sandboxes where loopback TCP sockets are blocked, `fastapi.testclient.TestClient` hangs in `anyio` `_make_self_pipe`. Unit tests invoke `create_app(..., start_scheduler=False)` and call route endpoints directly via `app.routes`.
