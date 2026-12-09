# Module: `app/excel_tracker.py`

## Purpose
Thread-safe, Windows-lock-resilient persistence and Excel (`.xlsx`) formatting for all tracked job applications and summary metrics.

## Source Path
`app/excel_tracker.py`

## Workbook Schema (`Applications` Sheet — 18 Columns)
1. `Job ID` | 2. `Job Title` | 3. `Company` | 4. `Platform / Source` | 5. `Match Score (%)` | 6. `Matched Skills` | 7. `Applied Date & Time` (UTC) | 8. `Apply Method` | 9. `Expected Result Date` (`YYYY-MM-DD`) | 10. `Current Status` (color-coded via `STATUS_FILLS`) | 11. `How Result Will Arrive` | 12. `Last Status Check` | 13. `Status Details / Notes` | 14. `Job URL` | 15. `Apply URL` | 16. `Profile Used` | 17. `Resume File` | 18. `Stop Category` (populated automatically via `classify_stop_category`)

Plus a **`Summary`** sheet with `Last Updated`, `Total Tracked Jobs`, **Status** counts, **Stop Category** counts, **Platform / Source** (`Total`, `Applied+`, `Stopped`), and **Resume Profile** (`Total`, `Applied+`) breakdowns.

## `ExcelTracker(excel_path: Path)`
- Uses `threading.RLock()` and maintains an atomically written JSON mirror (`self.cache_path = excel_path.with_suffix(".json")` via `.tmp.json` + `os.replace`).
- **`load_records() -> List[ApplicationRecord]`**: Reads from `cache_path` first when present; otherwise migrates rows from `.xlsx` or `<stem>_latest.xlsx` (resiliently parsing `%` scores and older columns cleanly).
- **`known_job_ids() -> set[str]`**: Used by `scheduler_service.py` to skip already-tracked jobs.
- **`upsert_records(new_records) -> Optional[str]`**: Merges by `job_id`, sorts descending by `applied_at`, saves JSON cache + `.xlsx`.
- **`delete_records(job_ids) -> Tuple[int, int, Optional[str]]`**: Thread-safe record deletion under `self._lock`.
- **`update_status(job_id, status, notes=None, expected_result_date=None, expected_result_days=7) -> Optional[ApplicationRecord]`**: Updates status, preserves existing `status_notes` when `notes=None`, auto-populates `expected_result_date` when transitioning to an active/applied status if blank, and sets `status_channel="Manual Tracker Update"` for non-IMAP changes.
- **`sync_workbook() -> Optional[str]`**, **`get_download_path()`**, & **`get_sync_status() -> dict`**: Reconciles JSON cache to `.xlsx`, detects stale backups or locks, and serves `_latest.xlsx` on download when the main file is locked.
- **`_write_workbook(records) -> Optional[str]`**:
  - Sanitizes leading formula triggers (`=`, `+`, `-`, `@`) and illegal XML control chars, formats numeric Match Score (`0.0`), and turns `http(s)://` `Job URL` and `Apply URL` cells into clickable Excel hyperlinks.
  - Writes `.tmp.xlsx`, atomically replaces `self.excel_path` via `os.replace`, and deletes stale `<stem>_latest.xlsx` once the main write succeeds.
  - If Windows Microsoft Excel holds a file lock (`PermissionError`), saves to `<stem>_latest.xlsx` and returns a non-fatal warning string stored in `self.last_warning`.

## Critical Invariant
- `_fmt_dt` always writes UTC (`dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")`) so `.xlsx` round-trips never drift by local timezone offset.

## Analytics Aggregation
- **`compute_application_analytics(records) -> dict`**: Computes the cumulative conversion funnel (`Applied` → `Email Confirmed` → `Assessment` → `Interview` → `Offer`) plus per-portal and per-profile conversion rates (`apply_rate_pct`, `response_rate_pct`, `interview_rate_pct`).
