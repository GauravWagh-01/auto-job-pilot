# Module: `app/daemon_entry.py` & `scripts/*`

## Purpose
Provides silent 24/7 background execution on Windows, Startup registration, foreground manual launch, and optional same-browser Edge CDP launching.

## Files
| File | Role |
|---|---|
| `app/daemon_entry.py` | Python entrypoint used by `pythonw.exe` on Windows |
| `scripts/start_daemon.vbs` | WScript silent launcher (`shell.Run cmd, 0, False`) invoking `.venv\Scripts\pythonw.exe -m app.daemon_entry` |
| `scripts/start_app.bat` | Foreground launcher opening `http://127.0.0.1:8765` and running `uvicorn app.main:app` |
| `scripts/install_autostart.ps1` | Creates `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\AutoJobPilot24x7.lnk` (plus Task Scheduler attempt) and starts daemon |
| `scripts/uninstall_autostart.ps1` | Removes Startup shortcut, Scheduled Task, and stops `pythonw` |
| `scripts/launch_same_browser_cdp.bat` | Launches Microsoft Edge with `--remote-debugging-port=9222` and dedicated `data\edge_shared_profile` |

## Critical Windows Details
1. **`pythonw.exe` `None` Streams:** Under `pythonw.exe`, `sys.stdout` and `sys.stderr` are `None`, which raises `AttributeError: 'NoneType' object has no attribute 'isatty'` inside `uvicorn`'s default log formatter. `app/daemon_entry.py` redirects `None` streams to `data/logs/service_out.log` and `service_err.log` before calling `uvicorn.run("app.main:app", host="127.0.0.1", port=8765)`.
2. **Application Control Policy Note:** On locked-down Windows hosts where `.venv\Scripts\playwright.exe` may be blocked, invoke Playwright via `.venv\Scripts\python.exe -m playwright ...` instead.
