# Module: `app/portals/ats_connectors.py`

## Purpose
Dedicated ATS application connectors for major external hiring hosts so matched jobs and 1-hop portal redirects get host-tuned form mapping, resume upload, work-auth/sponsorship answers, submit confirmation, and Workday forced-signup categorization.

## Source Path
`app/portals/ats_connectors.py`

## Supported ATS Hosts (`ATS_CONNECTORS`)
- **Greenhouse** (`boards.greenhouse.io`, `boards.eu.greenhouse.io`, `job-boards.greenhouse.io`)
- **Lever** (`jobs.lever.co`, `jobs.eu.lever.co`)
- **Workday** (`*.myworkdayjobs.com`, `*.myworkdaysite.com`)
- **Ashby** (`jobs.ashbyhq.com`)

## Key Functions
- **`detect_ats_connector(url: str) -> Optional[ATSConnectorSpec]`**: Host-pattern lookup.
- **`detect_ats_account_wall(page, spec) -> Optional[str]`**: Detects Workday-style forced candidate account creation (`STOPPED_ATS_ACCOUNT` → `"ATS Account Required"`).
- **`detect_ats_success(page, spec) -> bool`**: Verifies post-submit confirmation banners/selectors.
- **`fill_ats_connector_fields(...)`** & **`apply_with_ats_page(...)`** & **`apply_on_ats_connector(...)`**: Maps standard candidate fields and resume file upload, delegates remaining screening/radio/select/checkbox controls to `browser_portal._fill_modal_step_fields(...)` (including optional grounded Ollama QA), respects `_detect_gate` (never bypassing CAPTCHAs), emits `progress_cb` step events, and verifies submission before returning `APPLIED`.
