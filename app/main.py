"""FastAPI application and REST API for Auto Job Pilot."""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import ConfigStore, DEFAULT_DATA_DIR
from app.excel_tracker import compute_application_analytics
from app.latex_resume import DEFAULT_SAMPLE_LATEX, find_native_latex_compiler, tailor_and_compile_resume
from app.models import ApplicationStatus, CustomPortalConfig, JobListing, PortalAccountConfig, ResumeSlot
from app.portals.browser_portal import (
    _has_cookie_db,
    clear_portal_cookies_in_profile,
    has_saved_session,
    import_cookies_to_profile,
    is_cdp_reachable,
    open_interactive_login,
    resolve_profile_dir,
    verify_portal_session,
)
from app.portals.registry import get_portal_spec, list_all_portal_specs
from app.resume_parser import parse_resume, parse_resume_text
from app.scheduler_service import JobPilotService


STATIC_DIR = Path(__file__).resolve().parent / "static"


class StatusUpdatePayload(BaseModel):
    status: str
    notes: Optional[str] = None
    expected_result_date: Optional[str] = None


class CustomPortalPayload(BaseModel):
    name: str
    login_url: str
    search_url_template: str
    login_via: str = "browser_session"


class ProfileSlotPayload(BaseModel):
    profile_id: Optional[str] = None
    profile_name: str
    active: bool = True
    target_roles: List[str] = Field(default_factory=list)
    extra_skills: List[str] = Field(default_factory=list)
    latex_code: str = ""
    tailor_latex_per_jd: bool = True


class PreviewPdfPayload(BaseModel):
    job_title: str = "Java Backend Developer"
    company: str = "Acme Technologies"
    job_description: str = "Looking for Java, Spring Boot, PostgreSQL, Docker, REST API, CI/CD engineer."
    latex_code: Optional[str] = None


class ImportCookiesPayload(BaseModel):
    cookies_json: str


class FolderSyncPayload(BaseModel):
    folder_path: str
    auto_sync: bool = True


class BulkJobsPayload(BaseModel):
    job_ids: List[str] = Field(default_factory=list)


def create_app(data_dir: Path = DEFAULT_DATA_DIR, start_scheduler: bool = True) -> FastAPI:
    """Create configured FastAPI app instance."""
    store = ConfigStore(data_dir=data_dir)
    service = JobPilotService(store=store)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if start_scheduler:
            service.start_scheduler()
        try:
            yield
        finally:
            if start_scheduler:
                service.stop_scheduler()

    app = FastAPI(title="Auto Job Pilot 24/7", version="1.0.0", lifespan=lifespan)
    app.state.store = store
    app.state.service = service

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    def index():
        html_file = STATIC_DIR / "index.html"
        if not html_file.exists():
            return HTMLResponse("<h1>Auto Job Pilot Running</h1>")
        return HTMLResponse(html_file.read_text(encoding="utf-8"))

    @app.get("/robots.txt", response_class=PlainTextResponse)
    def robots_txt():
        return "User-agent: *\nAllow: /\nSitemap: /sitemap.xml\n"

    @app.get("/sitemap.xml")
    def sitemap_xml():
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            '  <url><loc>http://127.0.0.1:8765/</loc><changefreq>daily</changefreq><priority>1.0</priority></url>\n'
            "</urlset>\n"
        )
        return Response(content=xml, media_type="application/xml")

    @app.get("/api/health")
    def health():
        return {"ok": True, "service": "Auto Job Pilot"}

    @app.get("/api/status")
    def get_status():
        return service.get_status_snapshot()

    @app.get("/api/events")
    def stream_events(request: Request, once: bool = False):
        """Stream real-time Server-Sent Events (SSE) for cycles, per-job apply steps, statuses, and logs."""
        def _format_sse(event_name: str, data: dict) -> str:
            return f"event: {event_name}\ndata: {json.dumps(data)}\n\n"

        def _event_generator():
            q = service.subscribe_events()
            try:
                snap = service.get_status_snapshot()
                yield _format_sse(
                    "snapshot",
                    {
                        "type": "snapshot",
                        "cycle_in_progress": snap["cycle_in_progress"],
                        "automation_enabled": snap["automation_enabled"],
                        "dry_run": snap["dry_run"],
                        "total_tracked": snap["total_tracked"],
                        "last_summary": snap["last_summary"],
                        "logs": snap["logs"][:20],
                    },
                )
                if once:
                    return
                while True:
                    try:
                        ev = q.get(timeout=15.0)
                        ev_type = str(ev.get("type") or "message")
                        yield _format_sse(ev_type, ev)
                    except queue.Empty:
                        yield ": keepalive\n\n"
            finally:
                service.unsubscribe_events(q)

        return StreamingResponse(
            _event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/config")
    def get_config():
        return store.load().masked_dict()

    @app.put("/api/config")
    def update_config(payload: dict):
        updated = store.update_from_payload(payload)
        if start_scheduler:
            service.reschedule(run_immediately=False)
        return updated.masked_dict()

    @app.get("/api/resume")
    def get_resume():
        profile = service.get_profile()
        if not profile:
            return {"uploaded": False, "profile": None}
        return {"uploaded": True, "profile": profile.model_dump(mode="json")}

    @app.post("/api/resume")
    async def upload_resume(file: UploadFile = File(...)):
        if not file.filename:
            raise HTTPException(status_code=400, detail="No file selected")
        suffix = Path(file.filename).suffix.lower()
        if suffix not in (".pdf", ".docx", ".txt", ".md"):
            raise HTTPException(status_code=400, detail="Unsupported format. Please upload PDF, DOCX, or TXT.")

        safe_name = Path(file.filename).name
        dest = store.resume_dir / safe_name
        content = await file.read()
        dest.write_bytes(content)

        try:
            profile = service.load_and_parse_resume(dest)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Failed to parse resume: {exc}") from exc

        return {"uploaded": True, "profile": profile.model_dump(mode="json")}

    @app.get("/api/jobs")
    def list_jobs(
        status: Optional[str] = None,
        category: Optional[str] = None,
        source: Optional[str] = None,
    ):
        tracker = service.get_tracker()
        all_records = tracker.load_records()
        categories: dict[str, int] = {}
        for r in all_records:
            if r.stop_category:
                categories[r.stop_category] = categories.get(r.stop_category, 0) + 1

        records = all_records
        if status and status != "ALL":
            records = [r for r in records if r.status == status]
        if category and category != "ALL":
            records = [r for r in records if (r.stop_category or "") == category]
        if source and source != "ALL":
            records = [r for r in records if r.source == source]
        return {
            "count": len(records),
            "total_count": len(all_records),
            "statuses": [s.value for s in ApplicationStatus],
            "categories": categories,
            "tracker_sync": tracker.get_sync_status(),
            "items": [r.model_dump(mode="json") for r in records],
        }

    @app.patch("/api/jobs/{job_id}")
    def patch_job_status(job_id: str, payload: StatusUpdatePayload):
        cfg = store.load()
        tracker = service.get_tracker(cfg)
        updated = tracker.update_status(
            job_id,
            payload.status,
            notes=payload.notes,
            expected_result_date=payload.expected_result_date,
            expected_result_days=cfg.automation.expected_result_days,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Job not found in tracker")
        service.emit_event(
            "job_status",
            {
                "job_id": updated.job_id,
                "title": updated.title,
                "company": updated.company,
                "source": updated.source,
                "status": updated.status,
                "stop_category": updated.stop_category,
                "apply_method": updated.apply_method,
            },
        )
        data = updated.model_dump(mode="json")
        data["excel_warning"] = tracker.last_warning
        return data

    @app.post("/api/jobs/{job_id}/dismiss")
    def dismiss_job(job_id: str):
        tracker = service.get_tracker()
        removed, remaining_count, warn = tracker.delete_records([job_id])
        if removed == 0:
            raise HTTPException(status_code=404, detail="Job not found")
        service.emit_event("job_status", {"job_id": job_id, "status": "Dismissed"})
        return {"ok": True, "count": remaining_count, "excel_warning": warn}

    @app.post("/api/jobs/bulk-dismiss")
    def bulk_dismiss_jobs(payload: BulkJobsPayload):
        tracker = service.get_tracker()
        removed, remaining_count, warn = tracker.delete_records(payload.job_ids)
        if removed:
            service.emit_event("job_status", {"job_id": "", "status": "Bulk Dismissed"})
        return {"ok": True, "removed": removed, "count": remaining_count, "excel_warning": warn}

    @app.post("/api/jobs/bulk-apply")
    def bulk_apply_jobs(payload: BulkJobsPayload):
        import time

        cfg = store.load()
        delay_s = max(0.0, float(getattr(cfg.automation, "apply_delay_seconds", 4.0) or 0.0))
        applied_cnt = 0
        other_cnt = 0
        processed = 0
        for idx, jid in enumerate([j for j in payload.job_ids if j]):
            if idx > 0 and delay_s > 0:
                time.sleep(min(delay_s, 15.0))
            res = service.apply_existing_record(jid)
            if not res:
                continue
            processed += 1
            if res.status == ApplicationStatus.APPLIED.value:
                applied_cnt += 1
            else:
                other_cnt += 1
        return {"processed": processed, "applied": applied_cnt, "needs_review": other_cnt}

    @app.post("/api/jobs/apply-pending")
    def apply_pending_jobs(
        limit: int = 10,
        status: Optional[str] = None,
        category: Optional[str] = None,
    ):
        return service.apply_pending_records(
            limit=limit,
            status_filter=status,
            category_filter=category,
        )

    @app.get("/api/analytics")
    def get_analytics():
        tracker = service.get_tracker()
        return compute_application_analytics(tracker.load_records())

    @app.post("/api/jobs/{job_id}/apply")
    def apply_single_job(job_id: str):
        updated = service.apply_existing_record(job_id)
        if not updated:
            raise HTTPException(status_code=404, detail="Job or active resume profile not found")
        return updated.model_dump(mode="json")

    @app.post("/api/run-now")
    def run_now():
        summary = service.run_search_and_apply_cycle(force=True)
        return summary.model_dump(mode="json")

    @app.post("/api/sync-email")
    def sync_email():
        summary = service.run_status_sync_cycle()
        return summary.model_dump(mode="json")

    @app.get("/api/excel/download")
    def download_excel():
        tracker = service.get_tracker()
        if not tracker.excel_path.exists() and not tracker.backup_path.exists():
            tracker._write_workbook([])
        dl_path, _used_backup, _warn = tracker.get_download_path()
        return FileResponse(
            path=str(dl_path),
            filename=tracker.excel_path.name,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

    @app.post("/api/excel/sync")
    def sync_excel():
        tracker = service.get_tracker()
        warn = tracker.sync_workbook()
        sync_info = tracker.get_sync_status()
        if warn:
            service._log(f"Excel sync warning: {warn}")
        return {
            "ok": warn is None,
            "warning": warn,
            "message": warn or f"Synced {sync_info['total_records']} records into {tracker.excel_path.name}.",
            "tracker_sync": sync_info,
        }

    @app.post("/api/excel/open")
    def open_excel_locally():
        tracker = service.get_tracker()
        if not tracker.excel_path.exists() and not tracker.backup_path.exists():
            tracker._write_workbook([])
        warn = tracker.sync_workbook()
        target = tracker.backup_path if (warn and tracker.backup_path.exists()) else tracker.excel_path
        if hasattr(os, "startfile"):
            os.startfile(str(target))
            return {
                "ok": True,
                "path": str(target),
                "warning": warn,
                "message": warn or f"Opening {target.name} in Excel!",
            }
        return {"ok": False, "path": str(target), "warning": warn, "message": "Download Excel using the Download button."}

    def _serialize_portals() -> list[dict]:
        cfg = store.load()
        masked = cfg.masked_dict()
        custom_map = {cp.portal_id: cp for cp in cfg.custom_portals}
        cdp_url = (cfg.automation.cdp_url or "").strip()
        cdp_live = is_cdp_reachable(cdp_url) if cdp_url else False
        items = []
        for spec in list_all_portal_specs(cfg.custom_portals):
            if spec.portal_id in masked.get("portals", {}):
                pcfg = masked["portals"][spec.portal_id]
                is_custom = False
            else:
                cp_obj = custom_map.get(spec.portal_id)
                pcfg = cp_obj.model_dump() if cp_obj else PortalAccountConfig().model_dump()
                if pcfg.get("password"):
                    pcfg["password"] = "********"
                is_custom = True

            profile_dir = resolve_profile_dir(store.browser_profiles_dir, spec.portal_id)
            if spec.kind != "browser":
                saved = True
                connection_state = "api_ready"
                status_detail = "Automatic public feed — works without login."
            else:
                raw_saved = bool(pcfg.get("session_saved", False))
                domain_cookies_ok = has_saved_session(profile_dir, spec.login_url, spec.auth_cookie_names)
                cookie_db_exists = _has_cookie_db(profile_dir)
                if raw_saved and (domain_cookies_ok or cdp_live or (not cdp_url and not cookie_db_exists)):
                    saved = True
                    connection_state = "cdp_live" if cdp_live else "connected"
                    status_detail = "Active in live CDP browser." if cdp_live else "Verified browser session cookies ready."
                elif domain_cookies_ok and not raw_saved:
                    saved = False
                    connection_state = "unverified"
                    status_detail = "Domain cookies detected; click '✓ Verify' to confirm active sign-in."
                elif cdp_url and not cdp_live:
                    saved = False
                    connection_state = "cdp_offline"
                    status_detail = f"CDP offline ({cdp_url}); launch CDP browser or use Shared Tab."
                else:
                    saved = False
                    connection_state = "needs_login"
                    status_detail = "Not signed in yet — click Shared Tab or import Cookies."

            items.append(
                {
                    "portal_id": spec.portal_id,
                    "name": spec.name,
                    "kind": spec.kind,
                    "requires_login": spec.requires_login,
                    "login_url": spec.login_url,
                    "description": spec.description,
                    "supported_login_methods": list(spec.supported_login_methods),
                    "is_custom": is_custom,
                    "enabled": bool(pcfg.get("enabled", False)),
                    "login_via": pcfg.get("login_via", "browser_session"),
                    "username": pcfg.get("username", ""),
                    "password": pcfg.get("password", ""),
                    "session_saved": saved,
                    "connection_state": connection_state,
                    "status_detail": status_detail,
                    "cdp_configured": bool(cdp_url),
                    "cdp_reachable": cdp_live,
                    "last_login_at": pcfg.get("last_login_at"),
                }
            )
        return items

    @app.get("/api/portals")
    def list_portals():
        return {"items": _serialize_portals()}

    @app.put("/api/portals/{portal_id}")
    def update_portal(portal_id: str, payload: dict):
        cfg = store.load()
        spec = get_portal_spec(portal_id, cfg.custom_portals)
        if not spec:
            raise HTTPException(status_code=404, detail=f"Unknown portal: {portal_id}")

        if portal_id in cfg.portals:
            store.update_from_payload({"portals": {portal_id: payload}})
        else:
            updated_customs = []
            for cp in cfg.custom_portals:
                d = cp.model_dump()
                if cp.portal_id == portal_id:
                    for k, v in payload.items():
                        if k == "password" and v == "********":
                            continue
                        if k in d:
                            d[k] = v
                updated_customs.append(d)
            store.update_from_payload({"custom_portals": updated_customs})
        return {"items": _serialize_portals()}

    @app.post("/api/portals/{portal_id}/login")
    def login_portal(portal_id: str, payload: Optional[dict] = None):
        if payload:
            update_portal(portal_id, payload)
        cfg = store.load()
        spec = get_portal_spec(portal_id, cfg.custom_portals)
        if not spec:
            raise HTTPException(status_code=404, detail=f"Unknown portal: {portal_id}")
        if spec.kind != "browser":
            return {"started": False, "message": f"{spec.name} uses a free public API and needs no login."}

        if portal_id in cfg.portals:
            pcfg = cfg.portals[portal_id]
        else:
            cp = next((c for c in cfg.custom_portals if c.portal_id == portal_id), None)
            pcfg = PortalAccountConfig(
                enabled=cp.enabled if cp else True,
                login_via=cp.login_via if cp else "browser_session",
                username=cp.username if cp else "",
                password=cp.password if cp else "",
            )

        profile_dir = resolve_profile_dir(store.browser_profiles_dir, spec.portal_id)
        browser_channel = cfg.automation.browser_channel
        cdp_url = cfg.automation.cdp_url

        def _on_login_done(ok: bool, msg: str) -> None:
            service._log(msg)
            if ok:
                now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                update_portal(
                    portal_id,
                    {"enabled": True, "session_saved": True, "last_login_at": now_iso},
                )
            else:
                update_portal(portal_id, {"session_saved": False})
            service.emit_event("portal_status", {"portal_id": portal_id, "ok": ok, "message": msg})

        def _bg_login():
            service._log(f"Opening {spec.name} login tab (Login via: {pcfg.login_via})...")
            open_interactive_login(
                spec,
                pcfg,
                profile_dir,
                browser_channel=browser_channel,
                cdp_url=cdp_url,
                on_complete=_on_login_done,
            )

        threading.Thread(target=_bg_login, daemon=True).start()
        return {
            "started": True,
            "message": f"Opening {spec.name} in the shared browser tab. Sign in and close the browser when finished.",
        }

    @app.post("/api/portals/{portal_id}/import-cookies")
    def import_portal_cookies(portal_id: str, payload: ImportCookiesPayload):
        cfg = store.load()
        spec = get_portal_spec(portal_id, cfg.custom_portals)
        if not spec:
            raise HTTPException(status_code=404, detail=f"Unknown portal: {portal_id}")
        try:
            raw_txt = payload.cookies_json.strip()
            if raw_txt.startswith("[") or raw_txt.startswith("{"):
                parsed = json.loads(raw_txt)
                if isinstance(parsed, dict) and "cookies" in parsed:
                    parsed = parsed["cookies"]
                if not isinstance(parsed, list):
                    raise ValueError("Expected a JSON array of cookie objects")
            elif portal_id == "linkedin":
                token = raw_txt.removeprefix("li_at=").strip().strip('"').strip("'")
                if len(token) > 20 and " " not in token:
                    parsed = [
                        {
                            "name": "li_at",
                            "value": token,
                            "domain": ".linkedin.com",
                            "path": "/",
                            "secure": True,
                            "httpOnly": True,
                        }
                    ]
                else:
                    raise ValueError("Paste a JSON cookie array (or your LinkedIn li_at cookie value).")
            else:
                raise ValueError("Paste a JSON cookie array.")
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid cookies input: {exc}") from exc

        profile_dir = resolve_profile_dir(store.browser_profiles_dir, spec.portal_id)
        count = import_cookies_to_profile(
            profile_dir,
            parsed,
            browser_channel=cfg.automation.browser_channel,
            domain_url=spec.login_url,
        )
        if count == 0:
            raise HTTPException(status_code=400, detail="No valid cookies found in JSON.")

        verified, vmsg = verify_portal_session(
            spec,
            profile_dir,
            browser_channel=cfg.automation.browser_channel,
            cdp_url=cfg.automation.cdp_url,
        )
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        if verified:
            update_portal(portal_id, {"enabled": True, "session_saved": True, "last_login_at": now_iso})
            service._log(f"Imported {count} cookies and verified {spec.name} session.")
            return {"ok": True, "verified": True, "imported": count, "message": vmsg, "items": _serialize_portals()}

        update_portal(portal_id, {"session_saved": False, "last_login_at": None})
        service._log(f"Imported {count} cookies for {spec.name}, but session check failed: {vmsg}")
        return {"ok": False, "verified": False, "imported": count, "message": vmsg, "items": _serialize_portals()}

    @app.post("/api/portals/{portal_id}/logout")
    def logout_portal(portal_id: str):
        cfg = store.load()
        spec = get_portal_spec(portal_id, cfg.custom_portals)
        legacy_dir = store.browser_profiles_dir / portal_id
        shared_dir = store.browser_profiles_dir / "shared_session"
        shutil.rmtree(legacy_dir, ignore_errors=True)
        if spec and shared_dir.exists():
            clear_portal_cookies_in_profile(
                shared_dir,
                spec.login_url,
                browser_channel=cfg.automation.browser_channel,
            )
        update_portal(portal_id, {"session_saved": False, "last_login_at": None})
        return {"ok": True, "items": _serialize_portals()}

    @app.post("/api/portals/custom")
    def add_custom_portal(payload: CustomPortalPayload):
        slug = re.sub(r"[^a-z0-9]+", "_", payload.name.lower()).strip("_") or "custom"
        portal_id = f"custom_{slug}"
        cfg = store.load()
        if get_portal_spec(portal_id, cfg.custom_portals):
            portal_id = f"{portal_id}_{len(cfg.custom_portals) + 1}"

        new_cp = CustomPortalConfig(
            portal_id=portal_id,
            name=payload.name.strip(),
            login_url=payload.login_url.strip(),
            search_url_template=payload.search_url_template.strip(),
            enabled=True,
            login_via=payload.login_via,
        )
        custom_list = [c.model_dump() for c in cfg.custom_portals]
        custom_list.append(new_cp.model_dump())
        store.update_from_payload({"custom_portals": custom_list})
        return {"ok": True, "portal_id": portal_id, "items": _serialize_portals()}

    @app.delete("/api/portals/custom/{portal_id}")
    def delete_custom_portal(portal_id: str):
        cfg = store.load()
        remaining = [c.model_dump() for c in cfg.custom_portals if c.portal_id != portal_id]
        store.update_from_payload({"custom_portals": remaining})
        shutil.rmtree(store.browser_profiles_dir / portal_id, ignore_errors=True)
        return {"ok": True, "items": _serialize_portals()}

    @app.get("/api/profiles")
    def list_profiles():
        cfg = store.load()
        compiler = find_native_latex_compiler()
        return {
            "compiler": compiler[0] if compiler else "chromium-latex-pdf",
            "sample_latex": DEFAULT_SAMPLE_LATEX,
            "resume_folder_path": cfg.automation.resume_folder_path,
            "auto_sync_resume_folder": cfg.automation.auto_sync_resume_folder,
            "items": [p.model_dump(mode="json") for p in cfg.profiles],
        }

    @app.post("/api/profiles/sync-folder")
    def sync_profiles_from_folder(payload: FolderSyncPayload):
        folder = Path(payload.folder_path.strip())
        try:
            res = service.sync_resume_folder(folder, save_path_in_config=True)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        cfg = store.load()
        cfg.automation.auto_sync_resume_folder = payload.auto_sync
        store.save(cfg)
        return res

    @app.post("/api/profiles/upload-folder")
    async def upload_resume_folder(files: List[UploadFile] = File(...)):
        import_dir = store.resume_dir / "folder_imports"
        import_dir.mkdir(parents=True, exist_ok=True)
        saved_count = 0
        for f in files:
            if not f.filename:
                continue
            name = Path(f.filename).name
            suffix = Path(name).suffix.lower()
            if suffix not in (".pdf", ".docx", ".txt", ".md", ".tex") or name.startswith("~$"):
                continue
            (import_dir / name).write_bytes(await f.read())
            saved_count += 1
        if saved_count == 0:
            raise HTTPException(status_code=400, detail="No supported resumes (.pdf, .docx, .txt, .tex) found in folder.")
        return service.sync_resume_folder(import_dir, save_path_in_config=True)

    @app.post("/api/profiles")
    def save_profile_slot(payload: ProfileSlotPayload):
        cfg = store.load()
        pid = payload.profile_id or (
            re.sub(r"[^a-z0-9]+", "_", payload.profile_name.lower()).strip("_") or f"profile_{len(cfg.profiles) + 1}"
        )
        existing = next((p for p in cfg.profiles if p.profile_id == pid), None)

        parsed = existing.parsed_profile if existing else None
        if payload.latex_code.strip():
            parsed = parse_resume_text(payload.latex_code, filename=f"{pid}.tex", is_latex=True)
            tex_file = store.resume_dir / f"{pid}.tex"
            tex_file.write_text(payload.latex_code, encoding="utf-8")

        slot = ResumeSlot(
            profile_id=pid,
            profile_name=payload.profile_name.strip(),
            active=payload.active,
            target_roles=payload.target_roles,
            extra_skills=payload.extra_skills,
            resume_path=existing.resume_path if existing else None,
            latex_code=payload.latex_code,
            tailor_latex_per_jd=payload.tailor_latex_per_jd,
            parsed_profile=parsed,
        )
        new_profiles = [p for p in cfg.profiles if p.profile_id != pid]
        new_profiles.append(slot)
        cfg.profiles = new_profiles
        store.save(cfg)
        return {"ok": True, "profile": slot.model_dump(mode="json"), "items": [p.model_dump(mode="json") for p in cfg.profiles]}

    @app.post("/api/profiles/{profile_id}/resume")
    async def upload_profile_resume(profile_id: str, file: UploadFile = File(...)):
        if not file.filename:
            raise HTTPException(status_code=400, detail="No file selected")
        suffix = Path(file.filename).suffix.lower()
        if suffix not in (".pdf", ".docx", ".txt", ".md", ".tex"):
            raise HTTPException(status_code=400, detail="Upload PDF, DOCX, TXT, or TEX.")

        cfg = store.load()
        slot = next((p for p in cfg.profiles if p.profile_id == profile_id), None)
        if not slot:
            raise HTTPException(status_code=404, detail="Profile slot not found")

        dest = store.resume_dir / f"{profile_id}_{Path(file.filename).name}"
        content = await file.read()
        dest.write_bytes(content)

        slot.resume_path = str(dest)
        if suffix == ".tex":
            tex_text = content.decode("utf-8", errors="ignore")
            slot.latex_code = tex_text
            slot.parsed_profile = parse_resume_text(tex_text, filename=dest.name, is_latex=True)
        else:
            slot.parsed_profile = parse_resume(dest)

        store.save(cfg)
        return {"ok": True, "profile": slot.model_dump(mode="json")}

    @app.post("/api/profiles/{profile_id}/toggle")
    def toggle_profile_slot(profile_id: str):
        cfg = store.load()
        slot = next((p for p in cfg.profiles if p.profile_id == profile_id), None)
        if not slot:
            raise HTTPException(status_code=404, detail="Profile slot not found")
        slot.active = not slot.active
        store.save(cfg)
        return {"ok": True, "profile": slot.model_dump(mode="json"), "items": [p.model_dump(mode="json") for p in cfg.profiles]}

    @app.delete("/api/profiles/{profile_id}")
    def delete_profile_slot(profile_id: str):
        cfg = store.load()
        cfg.profiles = [p for p in cfg.profiles if p.profile_id != profile_id]
        store.save(cfg)
        return {"ok": True, "items": [p.model_dump(mode="json") for p in cfg.profiles]}

    @app.post("/api/profiles/{profile_id}/preview-pdf")
    def preview_profile_pdf(profile_id: str, payload: PreviewPdfPayload):
        cfg = store.load()
        slot = next((p for p in cfg.profiles if p.profile_id == profile_id), None)
        tex_code = (payload.latex_code or (slot.latex_code if slot else "") or "").strip()
        if not tex_code:
            raise HTTPException(status_code=400, detail="No LaTeX code provided for this profile.")

        sample_job = JobListing(
            job_id="preview",
            title=payload.job_title,
            company=payload.company,
            source="Preview",
            url="https://localhost",
            description=payload.job_description,
        )
        matched = slot.parsed_profile.skills[:8] if slot and slot.parsed_profile else []
        out_pdf = store.tailored_dir / f"preview_{profile_id}.pdf"
        pdf_path, _, engine = tailor_and_compile_resume(
            latex_code=tex_code,
            job=sample_job,
            matched_skills=matched,
            output_pdf_path=out_pdf,
            profile=slot.parsed_profile if slot else None,
        )
        return FileResponse(
            path=str(pdf_path),
            filename=f"{profile_id}_tailored.pdf",
            media_type="application/pdf",
            headers={"X-Latex-Engine": engine},
        )

    @app.get("/api/system/capabilities")
    def system_capabilities():
        cfg = store.load()
        compiler = find_native_latex_compiler()
        playwright_ok = False
        try:
            import playwright.sync_api  # noqa: F401
            playwright_ok = True
        except Exception:
            playwright_ok = False

        cdp_reachable = False
        if cfg.automation.cdp_url:
            try:
                import httpx
                r = httpx.get(f"{cfg.automation.cdp_url.rstrip('/')}/json/version", timeout=1.5)
                cdp_reachable = r.status_code == 200
            except Exception:
                cdp_reachable = False

        tracker = service.get_tracker(cfg)
        latest_backup = tracker.excel_path.with_name(f"{tracker.excel_path.stem}_latest.xlsx")
        portals = _serialize_portals()
        return {
            "playwright_ready": playwright_ok,
            "latex_engine": compiler[0] if compiler else "chromium-latex-pdf",
            "cdp_configured": bool(cfg.automation.cdp_url),
            "cdp_url": cfg.automation.cdp_url,
            "cdp_reachable": cdp_reachable,
            "smtp_ready": bool(cfg.email.smtp_enabled and cfg.email.smtp_user and cfg.email.smtp_password),
            "imap_ready": bool(cfg.email.imap_enabled and cfg.email.imap_user and cfg.email.imap_password),
            "ollama_enabled": cfg.automation.use_ollama_scoring,
            "ollama_model": cfg.automation.ollama_model,
            "active_profiles": sum(1 for p in cfg.profiles if p.active) or (1 if service.get_profile() else 0),
            "enabled_portals": sum(1 for p in portals if p["enabled"]),
            "connected_portals": sum(1 for p in portals if p["enabled"] and p["session_saved"]),
            "excel_path": str(tracker.excel_path),
            "excel_backup_exists": latest_backup.exists(),
        }

    @app.post("/api/portals/{portal_id}/verify")
    def verify_single_portal(portal_id: str):
        cfg = store.load()
        spec = get_portal_spec(portal_id, cfg.custom_portals)
        if not spec:
            raise HTTPException(status_code=404, detail=f"Unknown portal: {portal_id}")
        if spec.kind != "browser":
            return {"ok": True, "message": f"{spec.name} is a free public API (no login needed).", "items": _serialize_portals()}
        pdir = resolve_profile_dir(store.browser_profiles_dir, spec.portal_id)
        ok, msg = verify_portal_session(
            spec,
            pdir,
            browser_channel=cfg.automation.browser_channel,
            cdp_url=cfg.automation.cdp_url,
        )
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        update_portal(portal_id, {"session_saved": ok, "last_login_at": now_iso if ok else None})
        service._log(f"Verify {spec.name}: {'OK' if ok else 'Failed'} — {msg}")
        service.emit_event("portal_status", {"portal_id": portal_id, "ok": ok, "message": msg})
        return {"ok": ok, "message": msg, "items": _serialize_portals()}

    @app.post("/api/portals/verify-all")
    def verify_all_portals():
        cfg = store.load()
        custom_map = {cp.portal_id: cp for cp in cfg.custom_portals}
        checked = []
        for spec in list_all_portal_specs(cfg.custom_portals):
            if spec.kind != "browser":
                continue
            pcfg = cfg.portals.get(spec.portal_id) or custom_map.get(spec.portal_id)
            if not pcfg or not pcfg.enabled:
                continue
            pdir = resolve_profile_dir(store.browser_profiles_dir, spec.portal_id)
            ok, msg = verify_portal_session(
                spec,
                pdir,
                browser_channel=cfg.automation.browser_channel,
                cdp_url=cfg.automation.cdp_url,
            )
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            update_portal(spec.portal_id, {"session_saved": ok, "last_login_at": now_iso if ok else None})
            service.emit_event("portal_status", {"portal_id": spec.portal_id, "ok": ok, "message": msg})
            checked.append({"portal_id": spec.portal_id, "name": spec.name, "ok": ok, "message": msg})
        return {"checked": checked, "items": _serialize_portals()}

    return app


app = create_app()
