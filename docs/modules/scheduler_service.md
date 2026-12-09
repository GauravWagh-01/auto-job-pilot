# Module: `app/scheduler_service.py`

## Purpose
Central 24/7 orchestration service coordinating APScheduler intervals, Resume Folder auto-profiling, Multi-Profile job matching, JD-tailored LaTeX PDF compilation, auto-applying, email sync, and activity logging.

## Source Path
`app/scheduler_service.py`

## `JobPilotService(store: ConfigStore)`
Uses `threading.Lock()` (`_cycle_lock`) to prevent overlapping cycles and persists `CycleSummary` + last 150 logs to `data/state.json` and `data/logs/pilot.log`.

### Key Methods
- **`start_scheduler()` / `stop_scheduler()` / `reschedule(run_immediately=False)`**:
  - Schedules `run_search_and_apply_cycle` every `search_interval_minutes` (first run `+5s` on startup) and `run_status_sync_cycle` every `status_check_interval_minutes` (first run `+20s`).
- **`load_and_parse_resume(file_path: Path) -> ResumeProfile`**: Parses default resume, saves `resume_profile.json`, and backfills empty `CandidateSettings` fields.
- **`sync_resume_folder(folder_path: Path, save_path_in_config=True) -> dict`**:
  - Scans `.pdf`, `.docx`, `.txt`, `.md`, `.tex` files (ignoring `~$` lock files).
  - Creates `ResumeSlot` entries with `profile_id = f"folder_{slug}_{ext_slug}"` (preserving manual non-`folder_` slots).
- **`_resolve_active_slots(cfg: AppConfig)`**: Returns active `ResumeSlot`s (merging slot `target_roles` & `extra_skills` with `cfg.candidate`), falling back to the single default resume if `cfg.profiles` has no active slots.
- **`run_search_and_apply_cycle(force=False) -> CycleSummary`**:
  1. Auto-syncs `resume_folder_path` if `auto_sync_resume_folder=True`.
  2. Combines skills/roles across active slots and calls `search_all_sources(...)`.
  3. Filters out `known_job_ids()`, scores each fresh job against **every active slot**, and keeps the highest-scoring `(MatchResult, slot)` per job (`>= min_match_score`).
  4. Respects `max_applies_per_cycle` and `max_applies_per_day` (excluding `DRY_RUN` and `MATCHED_READY` from daily applied count).
  5. Compiles `tailor_and_compile_resume(...)` PDF when winning slot has `latex_code` + `tailor_latex_per_jd` and `auto_apply or dry_run`.
  6. Calls `apply_to_job(...)` and upserts to `ExcelTracker`.
- **`apply_existing_record(job_id: str) -> Optional[ApplicationRecord]`** & **`apply_pending_records(limit=10) -> dict`**: Re-evaluates and applies (`force_apply=True`) for `MATCHED_READY`, `ACTION_NEEDED_SETUP`, `ACTION_NEEDED_CAPTCHA`, and `ACTION_NEEDED_FORM` rows.
- **`run_status_sync_cycle() -> CycleSummary`**: Runs `sync_statuses_from_email(...)` and persists changes.
