# Module: `tests/*`

## Purpose
Automated pytest suite verifying resume parsing, job matching, LaTeX tailoring, multi-profile selection, resume folder scanning, portal plugin config/cookies, Excel locking/persistence, email classification, and FastAPI route bindings.

## Test Files
| File | Coverage |
|---|---|
| `tests/test_resume_parser.py` | TXT & DOCX extraction, email/phone/skills/roles/experience parsing |
| `tests/test_job_matcher.py` | Skill/role scoring, excluded keywords, `remote_only`, India vs US-only location scoring |
| `tests/test_latex_and_multiprofile.py` | Placeholder & section-based LaTeX tailoring, `latex_to_html()`, multi-profile best-match selection + mocked PDF compilation |
| `tests/test_folder_and_autoapply.py` | `sync_resume_folder()` (`.txt` + `.tex`), `auto_apply=False` (`Matched (Ready to Apply)`), and `POST /api/jobs/{job_id}/apply` |
| `tests/test_portals.py` | `PORTAL_REGISTRY` URL building, password masking, custom portals, auth-gated portal skip without session, `resolve_profile_dir()`, cookie normalization & `li_at` import |
| `tests/test_excel_tracker.py` | Workbook creation, upsert, status update, `Applications` & `Summary` sheets |
| `tests/test_email_tracker.py` | Email outcome classification (`Interview`, `Rejected`, `Offer`), company matching, overdue `Follow-up Due` |
| `tests/test_pipeline.py` | End-to-end `JobPilotService` cycle with mocked `search_all_sources`, deduplication, secret preservation, and FastAPI route verification |

## Running Tests
```powershell
cd C:\Users\gaura\.gemini\antigravity\scratch\auto-job-pilot
.\.venv\Scripts\python.exe -m pytest -v
```

## Important Sandbox Note for Future AI Models
On Windows inside restricted sandboxes that block loopback TCP sockets, `fastapi.testclient.TestClient` hangs inside `anyio.from_thread.start_blocking_portal` (`socket._fallback_socketpair` / `_make_self_pipe`). Therefore, route tests in `test_pipeline.py`, `test_portals.py`, `test_latex_and_multiprofile.py`, and `test_folder_and_autoapply.py` instantiate `create_app(data_dir=tmp_path, start_scheduler=False)` and invoke route handlers directly via `app.routes`.
