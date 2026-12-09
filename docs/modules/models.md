# Module: `app/models.py`

## Purpose
Defines all Pydantic v2 data contracts and enums shared across parsers, searchers, matchers, appliers, Excel/email trackers, scheduler, and FastAPI routes.

## Source Path
`app/models.py`

## Enums
### `ApplicationStatus(str, Enum)`
Canonical Excel and dashboard status strings:
- `APPLIED = "Applied"`
- `EMAIL_CONFIRMED = "Email Confirmed"`
- `INTERVIEW = "Interview Scheduled"`
- `ASSESSMENT = "Assessment / Test"`
- `OFFER = "Offer Received"`
- `REJECTED = "Rejected"`
- `FOLLOW_UP_DUE = "Follow-up Due"`
- `ACTION_NEEDED_CAPTCHA = "Action Needed (CAPTCHA/Login)"`
- `ACTION_NEEDED_FORM = "Action Needed (Form Review)"`
- `ACTION_NEEDED_EXTERNAL = "Stopped (External Company Site)"`
- `STOPPED_ATS_ACCOUNT = "Stopped (ATS Account Required)"`
- `ACTION_NEEDED_SETUP = "Action Needed (Email/Browser Setup)"`
- `STOPPED_CLOSED = "Stopped (Job Closed / No Apply)"`
- `STOPPED_BROWSER_ERROR = "Stopped (Browser / Network Error)"`
- `STOPPED_DAILY_LIMIT = "Stopped (Portal Busy / Daily Limit)"`
- `MATCHED_READY = "Matched (Ready to Apply)"`
- `DRY_RUN = "Simulated (Dry Run)"`

Also exports `classify_stop_category(status, notes="", method="") -> str` to group every stopped or paused job into an actionable category.

### `LoginMethod(str, Enum)`
Portal authentication modes:
- `BROWSER_SESSION = "browser_session"`
- `GOOGLE = "google"`
- `LINKEDIN = "linkedin"`
- `CREDENTIALS = "credentials"`
- `NONE = "none"`

## Models
| Model | Key Fields | Used By |
|---|---|---|
| `ResumeProfile` | `filename`, `raw_text`, `name`, `email`, `phone`, `location`, `linkedin_url`, `github_url`, `portfolio_url`, `skills`, `target_roles`, `experience_years`, `summary`, `parsed_at` | `resume_parser.py`, `job_matcher.py`, `scheduler_service.py` |
| `ResumeSlot` | `profile_id`, `profile_name`, `active`, `target_roles`, `extra_skills`, `resume_path`, `latex_code`, `tailor_latex_per_jd`, `parsed_profile` | `config.py`, `scheduler_service.py`, `main.py` |
| `PortalAccountConfig` | `enabled`, `login_via`, `username`, `password`, `session_saved`, `last_login_at` | `config.py`, `browser_portal.py`, `main.py` |
| `CustomPortalConfig` | `portal_id`, `name`, `login_url`, `search_url_template`, `enabled`, `login_via`, `username`, `password`, `session_saved`, `last_login_at` | `config.py`, `registry.py`, `main.py` |
| `JobListing` | `job_id`, `title`, `company`, `source`, `url`, `apply_url`, `apply_email`, `location`, `remote`, `job_type`, `salary`, `description`, `tags`, `published_at` | `job_searchers.py`, `job_matcher.py`, `auto_applier.py` |
| `MatchResult` | `job`, `score`, `matched_skills`, `reason` | `job_matcher.py`, `auto_applier.py`, `scheduler_service.py` |
| `ApplicationRecord` | `job_id`, `title`, `company`, `source`, `match_score`, `matched_skills`, `applied_at`, `apply_method`, `expected_result_date`, `status`, `status_channel`, `last_checked_at`, `status_notes`, `job_url`, `apply_url`, `profile_name`, `resume_used`, `stop_category` | `auto_applier.py`, `excel_tracker.py`, `email_tracker.py` |
| `CycleSummary` | `started_at`, `finished_at`, `jobs_fetched`, `jobs_matched`, `jobs_applied`, `jobs_action_needed`, `emails_checked`, `statuses_updated`, `errors` | `scheduler_service.py`, `main.py` |

## Extension Rules
- New `ApplicationStatus` values must also be registered in `STATUS_FILLS` in `app/excel_tracker.py` and `statusBadgeClass()` in `app/static/index.html`.
- New fields on `ApplicationRecord` must default cleanly so older `.xlsx` / `.json` files load without validation errors.
