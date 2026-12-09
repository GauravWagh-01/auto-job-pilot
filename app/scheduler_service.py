"""24/7 background scheduler and orchestration pipeline for Auto Job Pilot."""

from __future__ import annotations

import json
import logging
import queue
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from apscheduler.schedulers.background import BackgroundScheduler

from app.auto_applier import apply_to_job
from app.config import AppConfig, CandidateSettings, ConfigStore
from app.email_tracker import sync_statuses_from_email
from app.excel_tracker import ExcelTracker
from app.job_matcher import match_jobs
from app.job_searchers import search_all_sources
from app.latex_resume import tailor_and_compile_resume
from app.models import ApplicationRecord, ApplicationStatus, CycleSummary, JobListing, MatchResult, ResumeProfile, ResumeSlot
from app.portals.browser_portal import has_saved_session, is_cdp_reachable, resolve_profile_dir
from app.portals.registry import list_all_portal_specs
from app.resume_parser import parse_resume, parse_resume_text


logger = logging.getLogger("auto_job_pilot")


class JobPilotService:
    """Coordinates resume loading, job search, auto-apply, Excel logging, and IMAP sync."""

    def __init__(self, store: ConfigStore) -> None:
        self.store = store
        self._cycle_lock = threading.Lock()
        self._scheduler = BackgroundScheduler(timezone=timezone.utc)
        self._running = False
        self._logs: List[str] = []
        self._last_summary: Optional[CycleSummary] = None
        self._subscribers_lock = threading.Lock()
        self._subscribers: List[queue.Queue] = []
        self._load_state()

    def subscribe_events(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=250)
        with self._subscribers_lock:
            self._subscribers.append(q)
        return q

    def unsubscribe_events(self, q: queue.Queue) -> None:
        with self._subscribers_lock:
            self._subscribers = [sub for sub in self._subscribers if sub is not q]

    def emit_event(self, event_type: str, data: Optional[Dict[str, Any]] = None) -> None:
        payload = {
            "type": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **(data or {}),
        }
        with self._subscribers_lock:
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait(payload)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except Exception:
                    pass

    def _log(self, msg: str) -> None:
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{stamp}] {msg}"
        logger.info(msg)
        self._logs.append(line)
        self._logs = self._logs[-150:]
        try:
            log_file = self.store.logs_dir / "pilot.log"
            with log_file.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except Exception:
            pass
        self._save_state()
        self.emit_event("log", {"line": line, "message": msg})

    def _load_state(self) -> None:
        if self.store.state_file.exists():
            try:
                data = json.loads(self.store.state_file.read_text(encoding="utf-8"))
                self._logs = list(data.get("logs", []))[-150:]
                if data.get("last_summary"):
                    self._last_summary = CycleSummary.model_validate(data["last_summary"])
            except Exception:
                pass

    def _save_state(self) -> None:
        try:
            payload = {
                "logs": self._logs[-150:],
                "last_summary": self._last_summary.model_dump(mode="json") if self._last_summary else None,
            }
            self.store.state_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except Exception:
            pass

    def get_tracker(self, cfg: Optional[AppConfig] = None) -> ExcelTracker:
        c = cfg or self.store.load()
        return ExcelTracker(Path(c.excel_path or (self.store.tracker_dir / "job_applications.xlsx")))

    def get_profile(self) -> Optional[ResumeProfile]:
        if self.store.profile_file.exists():
            try:
                return ResumeProfile.model_validate_json(self.store.profile_file.read_text(encoding="utf-8"))
            except Exception:
                return None
        return None

    def save_profile(self, profile: ResumeProfile) -> ResumeProfile:
        self.store.profile_file.write_text(profile.model_dump_json(indent=2), encoding="utf-8")
        return profile

    def load_and_parse_resume(self, file_path: Path) -> ResumeProfile:
        profile = parse_resume(file_path)
        self.save_profile(profile)
        cfg = self.store.load()
        cfg.resume_path = str(file_path)
        if not cfg.candidate.full_name and profile.name:
            cfg.candidate.full_name = profile.name
        if not cfg.candidate.email and profile.email:
            cfg.candidate.email = profile.email
        if not cfg.candidate.phone and profile.phone:
            cfg.candidate.phone = profile.phone
        if not cfg.candidate.linkedin_url and profile.linkedin_url:
            cfg.candidate.linkedin_url = profile.linkedin_url
        if not cfg.candidate.github_url and profile.github_url:
            cfg.candidate.github_url = profile.github_url
        self.store.save(cfg)
        self._log(
            f"Resume parsed: {profile.filename} | Skills found: {len(profile.skills)} | Roles: {', '.join(profile.target_roles[:3])}"
        )
        return profile

    def start_scheduler(self) -> None:
        if not self._scheduler.running:
            self._scheduler.start()
        self.reschedule(run_immediately=True)

    def stop_scheduler(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)

    def reschedule(self, run_immediately: bool = False) -> None:
        cfg = self.store.load()
        for job_id in ("job_search_cycle", "status_sync_cycle"):
            if self._scheduler.get_job(job_id):
                self._scheduler.remove_job(job_id)

        if not cfg.automation.enabled:
            self._log("24/7 automation paused (automation.enabled = False).")
            return

        first_search = datetime.now(timezone.utc) + timedelta(seconds=5) if run_immediately else None
        first_sync = datetime.now(timezone.utc) + timedelta(seconds=20) if run_immediately else None

        self._scheduler.add_job(
            self.run_search_and_apply_cycle,
            "interval",
            minutes=max(5, cfg.automation.search_interval_minutes),
            id="job_search_cycle",
            next_run_time=first_search,
            replace_existing=True,
        )
        self._scheduler.add_job(
            self.run_status_sync_cycle,
            "interval",
            minutes=max(5, cfg.automation.status_check_interval_minutes),
            id="status_sync_cycle",
            next_run_time=first_sync,
            replace_existing=True,
        )
        self._log(
            f"24/7 Scheduler active: search every {cfg.automation.search_interval_minutes}m, "
            f"status check every {cfg.automation.status_check_interval_minutes}m."
        )

    def sync_resume_folder(self, folder_path: Path, save_path_in_config: bool = True) -> dict:
        """Scan a local folder of resumes and auto-create/update ResumeSlots for each file."""
        folder = Path(folder_path)
        if not folder.exists() or not folder.is_dir():
            raise FileNotFoundError(f"Resume folder not found: {folder}")

        supported_exts = {".pdf", ".docx", ".txt", ".md", ".tex"}
        files = [
            f
            for f in sorted(folder.iterdir())
            if f.is_file() and f.suffix.lower() in supported_exts and not f.name.startswith("~$")
        ]

        cfg = self.store.load()
        manual_slots = [p for p in cfg.profiles if not p.profile_id.startswith("folder_")]
        folder_slots: List[ResumeSlot] = []
        errors: List[str] = []

        for f in files:
            slug = re.sub(r"[^a-z0-9]+", "_", f.stem.lower()).strip("_") or "resume"
            ext_slug = f.suffix.lstrip(".").lower()
            pid = f"folder_{slug}_{ext_slug}"
            display_name = f"{f.stem.replace('_', ' ').replace('-', ' ').strip().title() or f.stem} ({ext_slug.upper()})"
            try:
                is_tex = f.suffix.lower() == ".tex"
                tex_code = f.read_text(encoding="utf-8", errors="ignore") if is_tex else ""
                parsed = parse_resume(f)
                folder_slots.append(
                    ResumeSlot(
                        profile_id=pid,
                        profile_name=display_name,
                        active=True,
                        target_roles=list(parsed.target_roles),
                        extra_skills=list(parsed.skills[:15]),
                        resume_path=str(f),
                        latex_code=tex_code,
                        tailor_latex_per_jd=is_tex,
                        parsed_profile=parsed,
                    )
                )
                if not cfg.candidate.full_name and parsed.name:
                    cfg.candidate.full_name = parsed.name
                if not cfg.candidate.email and parsed.email:
                    cfg.candidate.email = parsed.email
                if not cfg.candidate.phone and parsed.phone:
                    cfg.candidate.phone = parsed.phone
            except Exception as exc:
                errors.append(f"{f.name}: {exc}")

        cfg.profiles = [*manual_slots, *folder_slots]
        if save_path_in_config:
            cfg.automation.resume_folder_path = str(folder)
        if folder_slots and not cfg.resume_path:
            cfg.resume_path = folder_slots[0].resume_path
        self.store.save(cfg)
        self._log(f"Resume folder synced ({folder}): auto-profiled {len(folder_slots)} resume(s).")
        return {
            "folder": str(folder),
            "files_scanned": len(files),
            "profiles_created": len(folder_slots),
            "errors": errors,
            "profiles": [p.model_dump(mode="json") for p in cfg.profiles],
        }

    def apply_existing_record(self, job_id: str) -> Optional[ApplicationRecord]:
        """Manually trigger application for an already-tracked job using its best matching profile."""
        cfg = self.store.load()
        tracker = self.get_tracker(cfg)
        records = tracker.load_records()
        rec = next((r for r in records if r.job_id == job_id), None)
        if not rec:
            return None

        slots = self._resolve_active_slots(cfg)
        if not slots:
            return None

        job = JobListing(
            job_id=rec.job_id,
            title=rec.title,
            company=rec.company,
            source=rec.source,
            url=rec.job_url,
            apply_url=rec.apply_url or rec.job_url,
            location=cfg.candidate.location or "India",
            description=f"{rec.title} {' '.join(rec.matched_skills)} {rec.status_notes}",
            tags=list(rec.matched_skills),
        )

        best_entry = None
        for slot_name, prof, cand, rpath, slot_obj in slots:
            m = match_jobs([job], prof, cand, cfg.automation)[0]
            if best_entry is None or m.score > best_entry[0].score:
                best_entry = (m, slot_name, prof, rpath, slot_obj)

        m, slot_name, prof, rpath, slot_obj = best_entry
        chosen_resume = rpath
        if slot_obj and slot_obj.latex_code.strip() and slot_obj.tailor_latex_per_jd:
            out_pdf = self.store.tailored_dir / f"{m.job.job_id}_{slot_obj.profile_id}.pdf"
            try:
                pdf_path, _, _ = tailor_and_compile_resume(
                    latex_code=slot_obj.latex_code,
                    job=m.job,
                    matched_skills=m.matched_skills,
                    output_pdf_path=out_pdf,
                    profile=prof,
                    use_ollama=cfg.automation.use_ollama_scoring,
                    ollama_url=cfg.automation.ollama_url,
                    ollama_model=cfg.automation.ollama_model,
                )
                chosen_resume = pdf_path
            except Exception as exc:
                self._log(f"LaTeX PDF compile fallback for '{m.job.title}': {exc}")

        self.emit_event("job_step", {"job_id": rec.job_id, "title": rec.title, "company": rec.company, "step": "Starting single-job apply"})
        updated = apply_to_job(
            m,
            cfg,
            prof,
            browser_profiles_dir=self.store.browser_profiles_dir,
            resume_override=chosen_resume,
            profile_name=slot_name,
            force_apply=True,
            progress_cb=lambda step, detail="": self.emit_event(
                "job_step",
                {"job_id": rec.job_id, "title": rec.title, "company": rec.company, "step": step, "detail": detail},
            ),
        )
        warn = tracker.upsert_records([updated])
        if warn:
            self._log(f"Excel warning: {warn}")
        self._log(f"Single-job apply '{updated.title}': {updated.status}")
        self.emit_event(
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
        return updated

    def apply_pending_records(
        self,
        limit: int = 10,
        status_filter: Optional[str] = None,
        category_filter: Optional[str] = None,
    ) -> dict:
        """Retry/apply pending or stopped jobs in tracker, skipping unauthenticated portals unless targeted."""
        cfg = self.store.load()
        tracker = self.get_tracker(cfg)
        pending_statuses = {
            ApplicationStatus.MATCHED_READY.value,
            ApplicationStatus.ACTION_NEEDED_SETUP.value,
            ApplicationStatus.ACTION_NEEDED_CAPTCHA.value,
            ApplicationStatus.ACTION_NEEDED_FORM.value,
            ApplicationStatus.ACTION_NEEDED_EXTERNAL.value,
            ApplicationStatus.STOPPED_BROWSER_ERROR.value,
            ApplicationStatus.STOPPED_DAILY_LIMIT.value,
        }
        unauth_sources = set()
        cdp_live = is_cdp_reachable(cfg.automation.cdp_url)
        if not cdp_live:
            for spec in list_all_portal_specs(cfg.custom_portals):
                if spec.kind != "browser" or not spec.requires_login:
                    continue
                pcfg = cfg.portals.get(spec.portal_id)
                is_saved = bool(pcfg.session_saved) if pcfg else any(cp.portal_id == spec.portal_id and cp.session_saved for cp in cfg.custom_portals)
                pdir = resolve_profile_dir(self.store.browser_profiles_dir, spec.portal_id)
                has_cookies = has_saved_session(pdir, spec.login_url, spec.auth_cookie_names)
                if not is_saved or not has_cookies:
                    unauth_sources.add(spec.portal_id)
                    unauth_sources.add(spec.name.lower())

        def _is_blocked_portal(rec: ApplicationRecord) -> bool:
            src_low = rec.source.lower()
            if rec.status == ApplicationStatus.ACTION_NEEDED_CAPTCHA.value:
                return any(tok in src_low for tok in unauth_sources)
            return False

        def _matches_filters(rec: ApplicationRecord) -> bool:
            if status_filter and status_filter != "ALL":
                return rec.status == status_filter
            if category_filter and category_filter != "ALL":
                return (rec.stop_category or "") == category_filter
            return rec.status in pending_statuses and not _is_blocked_portal(rec)

        pending = [r for r in tracker.load_records() if _matches_filters(r)][:limit]
        applied_count = 0
        other_count = 0
        delay_s = max(0.0, float(getattr(cfg.automation, "apply_delay_seconds", 4.0) or 0.0))
        for idx, rec in enumerate(pending):
            if idx > 0 and delay_s > 0:
                time.sleep(min(delay_s, 30.0))
            res = self.apply_existing_record(rec.job_id)
            if res and res.status == ApplicationStatus.APPLIED.value:
                applied_count += 1
            else:
                other_count += 1
        return {"processed": len(pending), "applied": applied_count, "needs_review": other_count}

    def _resolve_active_slots(self, cfg: AppConfig) -> List[Tuple[str, ResumeProfile, CandidateSettings, Optional[Path], Optional[ResumeSlot]]]:
        """Return active profile slots (falls back to single default resume if none configured)."""
        resolved: List[Tuple[str, ResumeProfile, CandidateSettings, Optional[Path], Optional[ResumeSlot]]] = []
        dirty = False
        for slot in cfg.profiles:
            if not slot.active:
                continue
            prof = slot.parsed_profile
            if not prof:
                if slot.latex_code.strip():
                    prof = parse_resume_text(slot.latex_code, filename=f"{slot.profile_id}.tex", is_latex=True)
                    slot.parsed_profile = prof
                    dirty = True
                elif slot.resume_path and Path(slot.resume_path).exists():
                    prof = parse_resume(Path(slot.resume_path))
                    slot.parsed_profile = prof
                    dirty = True
            if not prof:
                continue
            cand = cfg.candidate.model_copy(deep=True)
            if slot.target_roles:
                cand.preferred_roles = list(dict.fromkeys([*slot.target_roles, *cand.preferred_roles]))
            if slot.extra_skills:
                cand.extra_skills = list(dict.fromkeys([*slot.extra_skills, *cand.extra_skills]))
            rpath = Path(slot.resume_path) if slot.resume_path else None
            resolved.append((slot.profile_name, prof, cand, rpath, slot))

        if dirty:
            self.store.save(cfg)

        if resolved:
            return resolved

        # Fallback: single default uploaded resume
        profile = self.get_profile()
        if not profile and cfg.resume_path and Path(cfg.resume_path).exists():
            profile = self.load_and_parse_resume(Path(cfg.resume_path))
        if profile:
            rpath = Path(cfg.resume_path) if cfg.resume_path else None
            resolved.append(("Default", profile, cfg.candidate, rpath, None))
        return resolved

    def run_search_and_apply_cycle(self, force: bool = False) -> CycleSummary:
        if not self._cycle_lock.acquire(blocking=False):
            return self._last_summary or CycleSummary(started_at=datetime.now(timezone.utc), errors=["Cycle already running"])

        summary = CycleSummary(started_at=datetime.now(timezone.utc))
        self._running = True
        self.emit_event("cycle_start", {"cycle_in_progress": True})
        try:
            cfg = self.store.load()
            if not cfg.automation.enabled and not force:
                summary.finished_at = datetime.now(timezone.utc)
                self.emit_event("cycle_finish", {"cycle_in_progress": False, "summary": summary.model_dump(mode="json")})
                return summary

            if cfg.automation.resume_folder_path and cfg.automation.auto_sync_resume_folder:
                try:
                    self.sync_resume_folder(Path(cfg.automation.resume_folder_path), save_path_in_config=False)
                    cfg = self.store.load()
                except Exception as exc:
                    self._log(f"Resume folder sync skipped: {exc}")

            slots = self._resolve_active_slots(cfg)
            if not slots:
                msg = "No resume uploaded yet. Upload a PDF/DOCX/TXT resume or add a LaTeX Profile in the dashboard."
                summary.errors.append(msg)
                self._log(msg)
                summary.finished_at = datetime.now(timezone.utc)
                self._last_summary = summary
                self._save_state()
                return summary

            # Combine target roles & skills from all active profiles for broader job search
            combined_profile = ResumeProfile(
                skills=list(dict.fromkeys(s for _, p, _, _, _ in slots for s in p.skills)),
                target_roles=list(dict.fromkeys(r for _, p, c, _, _ in slots for r in [*c.preferred_roles, *p.target_roles])),
            )

            tracker = self.get_tracker(cfg)
            existing_records = tracker.load_records()
            known_ids = {r.job_id for r in existing_records}

            today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            applied_today = sum(
                1
                for r in existing_records
                if r.applied_at.astimezone(timezone.utc).strftime("%Y-%m-%d") == today_str
                and r.status not in (ApplicationStatus.DRY_RUN.value, ApplicationStatus.MATCHED_READY.value)
            )
            daily_remaining = max(0, cfg.automation.max_applies_per_day - applied_today)

            self._log(f"Searching jobs on {', '.join(cfg.automation.enable_sources)} across {len(slots)} profile(s)...")
            self.emit_event("job_step", {"step": "Searching portals & feeds", "detail": ", ".join(cfg.automation.enable_sources)})
            jobs, fetch_errors = search_all_sources(
                cfg.automation.enable_sources,
                combined_profile,
                cfg=cfg,
                browser_profiles_dir=self.store.browser_profiles_dir,
            )
            summary.jobs_fetched = len(jobs)
            summary.errors.extend(fetch_errors)
            for ferr in fetch_errors:
                self._log(f"Source note: {ferr}")

            fresh_jobs = [j for j in jobs if j.job_id not in known_ids]

            # Score every fresh job against each active profile and pick its best matching slot
            best_per_job: dict[str, Tuple[MatchResult, str, ResumeProfile, Optional[Path], Optional[ResumeSlot]]] = {}
            for slot_name, prof, cand, rpath, slot_obj in slots:
                for m in match_jobs(fresh_jobs, prof, cand, cfg.automation):
                    prev = best_per_job.get(m.job.job_id)
                    if prev is None or m.score > prev[0].score:
                        best_per_job[m.job.job_id] = (m, slot_name, prof, rpath, slot_obj)

            qualified = sorted(
                (entry for entry in best_per_job.values() if entry[0].score >= cfg.automation.min_match_score),
                key=lambda e: e[0].score,
                reverse=True,
            )
            summary.jobs_matched = len(qualified)

            limit = min(cfg.automation.max_applies_per_cycle, daily_remaining) if not cfg.automation.dry_run else cfg.automation.max_applies_per_cycle
            batch = qualified[:limit]

            new_records: List[ApplicationRecord] = []
            delay_s = max(0.0, float(getattr(cfg.automation, "apply_delay_seconds", 4.0) or 0.0))
            for idx, (m, slot_name, prof, rpath, slot_obj) in enumerate(batch):
                if idx > 0 and delay_s > 0 and cfg.automation.auto_apply and not cfg.automation.dry_run:
                    time.sleep(min(delay_s, 30.0))
                chosen_resume = rpath
                if (cfg.automation.auto_apply or cfg.automation.dry_run) and slot_obj and slot_obj.latex_code.strip() and slot_obj.tailor_latex_per_jd:
                    safe_pid = slot_obj.profile_id
                    out_pdf = self.store.tailored_dir / f"{m.job.job_id}_{safe_pid}.pdf"
                    try:
                        pdf_path, _, engine = tailor_and_compile_resume(
                            latex_code=slot_obj.latex_code,
                            job=m.job,
                            matched_skills=m.matched_skills,
                            output_pdf_path=out_pdf,
                            profile=prof,
                            use_ollama=cfg.automation.use_ollama_scoring,
                            ollama_url=cfg.automation.ollama_url,
                            ollama_model=cfg.automation.ollama_model,
                        )
                        chosen_resume = pdf_path
                        self._log(f"Tailored LaTeX PDF ({engine}) for '{m.job.title}': {pdf_path.name}")
                    except Exception as exc:
                        self._log(f"LaTeX PDF compile fallback for '{m.job.title}': {exc}")

                rec = apply_to_job(
                    m,
                    cfg,
                    prof,
                    browser_profiles_dir=self.store.browser_profiles_dir,
                    resume_override=chosen_resume,
                    profile_name=slot_name,
                    progress_cb=lambda step, detail="", _j=m.job: self.emit_event(
                        "job_step",
                        {"job_id": _j.job_id, "title": _j.title, "company": _j.company, "step": step, "detail": detail},
                    ),
                )
                new_records.append(rec)
                self.emit_event(
                    "job_status",
                    {
                        "job_id": rec.job_id,
                        "title": rec.title,
                        "company": rec.company,
                        "source": rec.source,
                        "status": rec.status,
                        "stop_category": rec.stop_category,
                        "apply_method": rec.apply_method,
                    },
                )
                if rec.status in (ApplicationStatus.APPLIED.value, ApplicationStatus.DRY_RUN.value):
                    summary.jobs_applied += 1
                else:
                    summary.jobs_action_needed += 1

            warn = tracker.upsert_records(new_records)
            if warn:
                summary.errors.append(warn)
                self._log(f"Excel warning: {warn}")

            summary.finished_at = datetime.now(timezone.utc)
            self._last_summary = summary
            self._log(
                f"Cycle done: fetched={summary.jobs_fetched}, matched={summary.jobs_matched}, "
                f"applied={summary.jobs_applied}, action_needed={summary.jobs_action_needed}."
            )
            return summary
        except Exception as exc:
            summary.errors.append(str(exc))
            summary.finished_at = datetime.now(timezone.utc)
            self._last_summary = summary
            self._log(f"Cycle failed: {exc}")
            return summary
        finally:
            self._running = False
            self._save_state()
            self.emit_event(
                "cycle_finish",
                {
                    "cycle_in_progress": False,
                    "summary": (self._last_summary.model_dump(mode="json") if self._last_summary else summary.model_dump(mode="json")),
                },
            )
            self._cycle_lock.release()

    def run_status_sync_cycle(self) -> CycleSummary:
        if not self._cycle_lock.acquire(blocking=False):
            return self._last_summary or CycleSummary(started_at=datetime.now(timezone.utc))

        summary = CycleSummary(started_at=datetime.now(timezone.utc))
        try:
            cfg = self.store.load()
            tracker = self.get_tracker(cfg)
            records = tracker.load_records()
            updated, scanned, changed, err = sync_statuses_from_email(records, cfg.email)
            summary.emails_checked = scanned
            summary.statuses_updated = changed
            if err:
                summary.errors.append(err)
                self._log(err)
            if updated:
                warn = tracker.upsert_records(updated)
                if warn:
                    summary.errors.append(warn)
            summary.finished_at = datetime.now(timezone.utc)
            if changed > 0 or scanned > 0:
                self._log(f"Status sync: scanned {scanned} emails, updated {changed} applications.")
            return summary
        finally:
            self._save_state()
            self._cycle_lock.release()

    def get_status_snapshot(self) -> dict:
        cfg = self.store.load()
        tracker = self.get_tracker(cfg)
        records = tracker.load_records()
        return {
            "scheduler_running": self._scheduler.running,
            "cycle_in_progress": self._running,
            "automation_enabled": cfg.automation.enabled,
            "dry_run": cfg.automation.dry_run,
            "excel_path": str(tracker.excel_path),
            "total_tracked": len(records),
            "last_summary": self._last_summary.model_dump(mode="json") if self._last_summary else None,
            "logs": list(reversed(self._logs[-50:])),
        }
