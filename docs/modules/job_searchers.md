# Module: `app/job_searchers.py`

## Purpose
Aggregates job listings from free public JSON APIs and Playwright browser-based portal plugins, strips HTML descriptions, extracts `mailto:` HR emails, and deduplicates across sources.

## Source Path
`app/job_searchers.py`

## Public API Fetchers
| Function | Endpoint | Notes |
|---|---|---|
| `fetch_remotive_jobs(query="", limit=40, client=None)` | `https://remotive.com/api/remote-jobs` | Uses `query` hint from top role/skill |
| `fetch_arbeitnow_jobs(limit=40, client=None)` | `https://www.arbeitnow.com/api/job-board-api` | Global & European tech jobs |
| `fetch_remoteok_jobs(limit=40, client=None)` | `https://remoteok.com/api` | Skips index 0 legal metadata dict |
| `fetch_himalayas_jobs(limit=50, client=None)` | `https://himalayas.app/jobs/api` | Extracts `locationRestrictions` & `applicationLink` |
| `fetch_jobicy_jobs(geo="apac", limit=50, client=None)` | `https://jobicy.com/api/v2/remote-jobs` | Defaults `geo="apac"` when candidate location includes `"india"` |

## Unified Dispatcher
- **`search_all_sources(sources, profile, limit_per_source=35, cfg=None, browser_profiles_dir=None) -> Tuple[List[JobListing], List[str]]`**:
  - Runs matching API fetchers for `remotive`, `arbeitnow`, `remoteok`, `himalayas`, `jobicy`.
  - For browser portals (`get_portal_spec`), resolves `profile_dir = resolve_profile_dir(...)`.
  - If `spec.requires_login and not spec.public_search and not effective_cdp and not has_saved_session(profile_dir, spec.login_url, spec.auth_cookie_names)`, appends a non-fatal instruction note to `errors` and skips (`effective_cdp` is only truthy when `is_cdp_reachable(cdp_url)` succeeds).
  - Otherwise calls `search_browser_portal(...)` (capped at `min(15, limit_per_source)`).
  - Deduplicates all results by `(alphanumeric_lower(title), alphanumeric_lower(company))`.

## Helper Logic
- `_html_to_text_and_email(raw_html)`: Parses with `BeautifulSoup`, ignores `noreply@`, `no-reply@`, `donotreply@`, `mailer-daemon@`, `privacy@`, `abuse@`, and image/example suffixes.
- `_make_job_id(source, raw_id, url)`: Deterministic 12-char SHA-1 prefix used as `ApplicationRecord.job_id`.
