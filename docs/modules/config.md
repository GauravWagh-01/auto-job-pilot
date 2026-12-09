# Module: `app/config.py`

## Purpose
Manages application settings schemas, secret masking, default built-in portal registrations, runtime directory creation, and JSON persistence in `data/config.json`.

## Source Path
`app/config.py`

## Constants
- `BASE_DIR`: Project root (`Path(__file__).resolve().parent.parent`).
- `DEFAULT_DATA_DIR`: `BASE_DIR / "data"`.

## Configuration Models
### `CandidateSettings`
- `full_name`, `email`, `phone`, `location` (default `"Remote"`), `linkedin_url`, `github_url`, `portfolio_url`
- `extra_skills: List[str]`, `preferred_roles: List[str]`
- `excluded_keywords: List[str]` (default `["senior staff", "director", "vp ", "clearance"]`)
- `remote_only: bool = False`
- Screening defaults: `notice_period_days: int = 0`, `current_ctc_lpa: str = "0"`, `expected_ctc_lpa: str = "5"`, `willing_to_relocate: bool = True`, `work_authorized: bool = True`, `require_sponsorship: bool = False`
- `cover_note_template: str` (supports `{job_title}`, `{company}`, `{matched_skills}`, `{candidate_name}`, `{candidate_email}`, `{candidate_phone}`)

### `EmailSettings`
- SMTP: `smtp_enabled`, `smtp_host="smtp.gmail.com"`, `smtp_port=587`, `smtp_user`, `smtp_password`
- IMAP: `imap_enabled`, `imap_host="imap.gmail.com"`, `imap_port=993`, `imap_user`, `imap_password`, `imap_lookback_days=30`

### `AutomationSettings`
- Core flags: `enabled=True`, `auto_apply=True`, `dry_run=False`
- Intervals & caps: `search_interval_minutes=30`, `status_check_interval_minutes=15`, `min_match_score=40.0`, `max_applies_per_cycle=10`, `max_applies_per_day=30`, `expected_result_days=7`
- Pacing: `apply_delay_seconds=4.0` (pause between jobs), `action_delay_ms=1200` (human-paced modal interaction delay)
- Sources & browser: `enable_sources`, `enable_browser_apply=True`, `browser_headless=True`, `browser_channel="chromium"` (`"chromium" | "msedge" | "chrome"`), `cdp_url=""`
- Resume folder: `resume_folder_path=""`, `auto_sync_resume_folder=True`
- Optional local LLM: `use_ollama_scoring=False`, `ollama_model="llama3.2"`, `ollama_url="http://127.0.0.1:11434"`

### `AppConfig`
Aggregates `candidate`, `email`, `automation`, `portals: Dict[str, PortalAccountConfig]`, `custom_portals: List[CustomPortalConfig]`, `profiles: List[ResumeSlot]`, `resume_path`, `excel_path`.
- **`masked_dict() -> dict`**: Replaces non-empty `smtp_password`, `imap_password`, `portals[*].password`, and `custom_portals[*].password` with `"********"`.

## `ConfigStore(data_dir=DEFAULT_DATA_DIR)`
Creates subdirectories on init:
- `resume_dir` (`data/resume`)
- `tailored_dir` (`data/tailored_resumes`)
- `tracker_dir` (`data/tracker`)
- `logs_dir` (`data/logs`)
- `browser_profiles_dir` (`data/browser_profiles`)

Key methods:
- **`load() -> AppConfig`**: Loads `config.json` (creating defaults if missing) and backfills any newly added built-in portals from `default_portal_configs()`.
- **`save(cfg: AppConfig) -> AppConfig`**: Ensures `excel_path` default and writes formatted JSON.
- **`update_from_payload(payload: dict) -> AppConfig`**: Deep-merges partial updates into `candidate`, `email`, `automation`, `portals`, and `custom_portals`, skipping `"********"` placeholders so real passwords are never overwritten. Automatically syncs `automation.enable_sources` with all enabled `portals` and `custom_portals`.

## Extension Rules
- When adding a new built-in portal to `PORTAL_REGISTRY`, also add its default entry to `default_portal_configs()` so existing `config.json` files pick it up automatically.
