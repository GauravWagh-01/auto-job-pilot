# Module: `app/main.py`

## Purpose
FastAPI application factory (`create_app`), REST API endpoints, static dashboard hosting, SEO routes, and lifecycle management for `JobPilotService`.

## Source Path
`app/main.py` (exports global `app = create_app()`)

## Factory Signature
`create_app(data_dir: Path = DEFAULT_DATA_DIR, start_scheduler: bool = True) -> FastAPI`
- Stores `store` on `app.state.store` and `service` on `app.state.service`.
- Mounts `/static` -> `app/static`.

## REST & Web Endpoints
| Method & Path | Purpose |
|---|---|
| `GET /` | Serves `app/static/index.html` |
| `GET /robots.txt`, `GET /sitemap.xml` | Local SEO discovery files |
| `GET /api/health` | Health check (`{"ok": true, "service": "Auto Job Pilot"}`) |
| `GET /api/status`, `GET /api/events` | Scheduler state snapshot and real-time Server-Sent Events (SSE) stream (`snapshot`, `cycle_start`, `job_step`, `job_status`, `cycle_finish`, `portal_status`, `log`) |
| `GET /api/analytics` | Cumulative conversion funnel plus per-portal and per-profile conversion metrics |
| `GET /api/config`, `PUT /api/config` | Masked config read and partial merge update (reschedules APScheduler) |
| `GET /api/resume`, `POST /api/resume` | Get or upload default `.pdf`/`.docx`/`.txt`/`.md` resume |
| `GET /api/jobs`, `PATCH /api/jobs/{job_id}`, `POST /api/jobs/{job_id}/dismiss` | List/filter tracked jobs (`status`, `category`, `source`, `categories`, and `tracker_sync` status), update status/notes/expected date (`StatusUpdatePayload`), or dismiss a job via `delete_records()` |
| `POST /api/jobs/{job_id}/apply`, `POST /api/jobs/apply-pending` | Trigger single-job apply or batch retry (supports `status` and `category` filters) |
| `POST /api/jobs/bulk-apply`, `POST /api/jobs/bulk-dismiss` | Bulk retry or dismiss a selected list of `job_ids` |
| `POST /api/run-now`, `POST /api/sync-email` | Immediate search/apply cycle or IMAP status sync |
| `GET /api/excel/download`, `POST /api/excel/sync`, `POST /api/excel/open` | Reconcile & download latest `.xlsx` (serving `_latest.xlsx` if locked), force workbook sync, or open locally via `os.startfile` |
| `GET /api/profiles`, `POST /api/profiles`, `POST /api/profiles/{id}/toggle`, `DELETE /api/profiles/{id}` | Manage `ResumeSlot` profiles, active/paused state, and LaTeX code |
| `POST /api/portals/{id}/verify`, `POST /api/portals/verify-all` | Live-verify a single portal or all enabled built-in + custom browser portals |
| `GET /api/system/capabilities` | Return runtime health for Playwright, LaTeX engine, CDP reachability, SMTP/IMAP, and Excel lock status |
| `POST /api/profiles/{id}/resume` | Upload file (`.pdf`/`.docx`/`.txt`/`.tex`) to a specific profile |
| `POST /api/profiles/sync-folder`, `POST /api/profiles/upload-folder` | Scan local folder or uploaded folder to auto-create profiles |
| `POST /api/profiles/{id}/preview-pdf` | Tailor & compile LaTeX to PDF for a sample JD |
| `GET /api/portals`, `PUT /api/portals/{id}` | List portals with `session_saved`, `connection_state`, `status_detail`, `cdp_configured`, and `cdp_reachable` |
| `POST /api/portals/{id}/login`, `POST /api/portals/{id}/logout` | Launch shared interactive login browser tab or clear session |
| `POST /api/portals/{id}/import-cookies` | Import JSON cookies array or raw LinkedIn `li_at` token |
| `POST /api/portals/custom`, `DELETE /api/portals/custom/{id}` | Add or remove custom job website plugins |
