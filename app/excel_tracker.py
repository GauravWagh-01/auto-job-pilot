"""Thread-safe Excel (.xlsx) tracker for job applications and statuses."""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.models import ApplicationRecord, ApplicationStatus, classify_stop_category


ACTIVE_RESULT_STATUSES = {
    ApplicationStatus.APPLIED.value,
    ApplicationStatus.EMAIL_CONFIRMED.value,
    ApplicationStatus.ASSESSMENT.value,
    ApplicationStatus.INTERVIEW.value,
    ApplicationStatus.OFFER.value,
    ApplicationStatus.FOLLOW_UP_DUE.value,
}

_ILLEGAL_XML_RE = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F]")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe_excel_text(value: object) -> str:
    """Strip illegal XML control chars and escape leading formula triggers for Excel."""
    text = _ILLEGAL_XML_RE.sub("", str(value or ""))
    if text and text[0] in _FORMULA_PREFIXES:
        return "'" + text
    return text


def _unescape_excel_text(value: object) -> str:
    text = str(value or "")
    if len(text) > 1 and text[0] == "'" and text[1] in _FORMULA_PREFIXES:
        return text[1:]
    return text


def _safe_float(value: object, default: float = 0.0) -> float:
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    cleaned = str(value).strip().rstrip("%").strip()
    if not cleaned:
        return default
    try:
        return float(cleaned)
    except ValueError:
        return default


HEADERS = [
    "Job ID",
    "Job Title",
    "Company",
    "Platform / Source",
    "Match Score (%)",
    "Matched Skills",
    "Applied Date & Time",
    "Apply Method",
    "Expected Result Date",
    "Current Status",
    "How Result Will Arrive",
    "Last Status Check",
    "Status Details / Notes",
    "Job URL",
    "Apply URL",
    "Profile Used",
    "Resume File",
    "Stop Category",
]

COLUMN_WIDTHS = [14, 30, 22, 16, 15, 28, 22, 24, 18, 24, 28, 22, 42, 36, 36, 20, 26, 28]

STATUS_FILLS = {
    "Offer Received": PatternFill("solid", fgColor="D1FAE5"),
    "Interview Scheduled": PatternFill("solid", fgColor="DCFCE7"),
    "Assessment / Test": PatternFill("solid", fgColor="E0F2FE"),
    "Email Confirmed": PatternFill("solid", fgColor="DBEAFE"),
    "Applied": PatternFill("solid", fgColor="EFF6FF"),
    "Follow-up Due": PatternFill("solid", fgColor="FEF3C7"),
    "Action Needed (CAPTCHA/Login)": PatternFill("solid", fgColor="FFEDD5"),
    "Action Needed (Form Review)": PatternFill("solid", fgColor="FFEDD5"),
    "Stopped (External Company Site)": PatternFill("solid", fgColor="FDE68A"),
    "Stopped (ATS Account Required)": PatternFill("solid", fgColor="FED7AA"),
    "Action Needed (Email/Browser Setup)": PatternFill("solid", fgColor="FEF9C3"),
    "Stopped (Job Closed / No Apply)": PatternFill("solid", fgColor="E5E7EB"),
    "Stopped (Browser / Network Error)": PatternFill("solid", fgColor="FECACA"),
    "Stopped (Portal Busy / Daily Limit)": PatternFill("solid", fgColor="F3E8FF"),
    "Matched (Ready to Apply)": PatternFill("solid", fgColor="EDE9FE"),
    "Rejected": PatternFill("solid", fgColor="FEE2E2"),
    "Simulated (Dry Run)": PatternFill("solid", fgColor="F3F4F6"),
}


def _fmt_dt(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _parse_dt(val: object) -> datetime:
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    if isinstance(val, str) and val.strip():
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(val.strip(), fmt)
                return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
            except ValueError:
                continue
    return datetime.now(timezone.utc)


class ExcelTracker:
    """Reads, updates, and formats the job applications Excel workbook."""

    def __init__(self, excel_path: Path) -> None:
        self.excel_path = Path(excel_path)
        self.cache_path = self.excel_path.with_suffix(".json")
        self.backup_path = self.excel_path.with_name(f"{self.excel_path.stem}_latest.xlsx")
        self.excel_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.last_warning: Optional[str] = None
        if not self.excel_path.exists():
            self._write_workbook([])

    def _load_from_xlsx(self, path: Path) -> List[ApplicationRecord]:
        if not path.exists():
            return []
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            if "Applications" not in wb.sheetnames:
                return []
            ws = wb["Applications"]
            rows = list(ws.iter_rows(min_row=2, values_only=True))
            records: List[ApplicationRecord] = []
            for row in rows:
                if not row or not row[0]:
                    continue
                skills = [s.strip() for s in _unescape_excel_text(row[5] if len(row) > 5 else "").split(",") if s.strip()]
                status_val = _unescape_excel_text(row[9] if len(row) > 9 else "") or "Applied"
                notes_val = _unescape_excel_text(row[12] if len(row) > 12 else "")
                method_val = _unescape_excel_text(row[7] if len(row) > 7 else "")
                records.append(
                    ApplicationRecord(
                        job_id=_unescape_excel_text(row[0]),
                        title=_unescape_excel_text(row[1] if len(row) > 1 else ""),
                        company=_unescape_excel_text(row[2] if len(row) > 2 else ""),
                        source=_unescape_excel_text(row[3] if len(row) > 3 else ""),
                        match_score=_safe_float(row[4] if len(row) > 4 else 0.0),
                        matched_skills=skills,
                        applied_at=_parse_dt(row[6] if len(row) > 6 else None),
                        apply_method=method_val,
                        expected_result_date=_unescape_excel_text(row[8] if len(row) > 8 else ""),
                        status=status_val,
                        status_channel=_unescape_excel_text(row[10] if len(row) > 10 else ""),
                        last_checked_at=_parse_dt(row[11] if len(row) > 11 else None),
                        status_notes=notes_val,
                        job_url=str(row[13] or "") if len(row) > 13 else "",
                        apply_url=str((row[14] if len(row) > 14 else "") or (row[13] if len(row) > 13 else "") or ""),
                        profile_name=_unescape_excel_text(row[15]) if len(row) > 15 and row[15] is not None else "",
                        resume_used=_unescape_excel_text(row[16]) if len(row) > 16 and row[16] is not None else "",
                        stop_category=(
                            _unescape_excel_text(row[17])
                            if len(row) > 17 and row[17]
                            else classify_stop_category(status_val, notes_val, method_val)
                        ),
                    )
                )
            return records
        finally:
            wb.close()

    def load_records(self) -> List[ApplicationRecord]:
        with self._lock:
            if self.cache_path.exists():
                try:
                    raw = json.loads(self.cache_path.read_text(encoding="utf-8"))
                    records = [ApplicationRecord.model_validate(item) for item in raw]
                    for r in records:
                        if not r.stop_category:
                            r.stop_category = classify_stop_category(r.status, r.status_notes, r.apply_method)
                    return records
                except Exception:
                    pass
            records = self._load_from_xlsx(self.excel_path)
            if not records and self.backup_path.exists():
                records = self._load_from_xlsx(self.backup_path)
            if records:
                self._save_cache(records)
            return records

    def _save_cache(self, records: List[ApplicationRecord]) -> None:
        payload = [r.model_dump(mode="json") for r in records]
        tmp_json = self.cache_path.with_suffix(".tmp.json")
        tmp_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp_json, self.cache_path)

    def known_job_ids(self) -> set[str]:
        return {r.job_id for r in self.load_records()}

    def upsert_records(self, new_records: List[ApplicationRecord]) -> Optional[str]:
        """Insert or update records in Excel. Returns warning string if file is locked."""
        if not new_records:
            return None
        with self._lock:
            existing: Dict[str, ApplicationRecord] = {r.job_id: r for r in self.load_records()}
            for rec in new_records:
                if not rec.stop_category:
                    rec.stop_category = classify_stop_category(rec.status, rec.status_notes, rec.apply_method)
                existing[rec.job_id] = rec
            ordered = sorted(existing.values(), key=lambda r: r.applied_at, reverse=True)
            return self._write_workbook(ordered)

    def delete_records(self, job_ids: Iterable[str]) -> Tuple[int, int, Optional[str]]:
        """Thread-safe removal of tracked records by job_id. Returns (removed_count, remaining_count, warn)."""
        id_set = {jid for jid in job_ids if jid}
        if not id_set:
            with self._lock:
                total = len(self.load_records())
            return 0, total, None
        with self._lock:
            records = self.load_records()
            remaining = [r for r in records if r.job_id not in id_set]
            removed = len(records) - len(remaining)
            warn = self._write_workbook(remaining) if removed else None
            return removed, len(remaining), warn

    def update_status(
        self,
        job_id: str,
        status: str,
        notes: Optional[str] = None,
        expected_result_date: Optional[str] = None,
        expected_result_days: int = 7,
    ) -> Optional[ApplicationRecord]:
        with self._lock:
            records = self.load_records()
            target: Optional[ApplicationRecord] = None
            now = datetime.now(timezone.utc)
            for rec in records:
                if rec.job_id == job_id:
                    rec.status = status
                    rec.last_checked_at = now
                    if notes is not None:
                        rec.status_notes = notes
                    if expected_result_date is not None:
                        rec.expected_result_date = expected_result_date
                    elif status in ACTIVE_RESULT_STATUSES and not rec.expected_result_date:
                        rec.expected_result_date = (now + timedelta(days=max(1, expected_result_days))).strftime("%Y-%m-%d")
                    if "imap" not in (rec.status_channel or "").lower():
                        rec.status_channel = "Manual Tracker Update"
                    rec.stop_category = classify_stop_category(rec.status, rec.status_notes, rec.apply_method)
                    target = rec
                    break
            if target is not None:
                self._write_workbook(records)
            return target

    def sync_workbook(self) -> Optional[str]:
        """Re-write the main .xlsx workbook from current tracked records."""
        with self._lock:
            records = sorted(self.load_records(), key=lambda r: r.applied_at, reverse=True)
            return self._write_workbook(records)

    def get_download_path(self) -> Tuple[Path, bool, Optional[str]]:
        """Sync workbook and return (path_to_serve, used_backup, warning)."""
        with self._lock:
            warn = self.sync_workbook()
            if warn and self.backup_path.exists():
                return self.backup_path, True, warn
            if self.backup_path.exists() and self.excel_path.exists():
                try:
                    if self.backup_path.stat().st_mtime > self.excel_path.stat().st_mtime + 0.5:
                        return self.backup_path, True, warn
                except OSError:
                    pass
            return self.excel_path, False, warn

    def get_sync_status(self) -> dict:
        with self._lock:
            records = self.load_records()
            main_exists = self.excel_path.exists()
            backup_exists = self.backup_path.exists()
            main_mtime = self.excel_path.stat().st_mtime if main_exists else 0.0
            backup_newer = False
            cache_newer = False
            if backup_exists:
                try:
                    backup_newer = self.backup_path.stat().st_mtime > main_mtime + 0.5
                except OSError:
                    backup_newer = False
            if self.cache_path.exists():
                try:
                    cache_newer = self.cache_path.stat().st_mtime > main_mtime + 1.5
                except OSError:
                    cache_newer = False
            synced_ts = (
                datetime.fromtimestamp(main_mtime, tz=timezone.utc).isoformat()
                if main_mtime
                else ""
            )
            return {
                "excel_path": str(self.excel_path),
                "backup_path": str(self.backup_path),
                "backup_exists": backup_exists,
                "backup_newer": backup_newer,
                "cache_newer": cache_newer,
                "in_sync": main_exists and not backup_exists and not cache_newer and self.last_warning is None,
                "total_records": len(records),
                "last_warning": self.last_warning,
                "last_synced_at": synced_ts,
            }

    def _write_workbook(self, records: List[ApplicationRecord]) -> Optional[str]:
        self._save_cache(records)
        wb = Workbook()
        ws = wb.active
        ws.title = "Applications"

        header_fill = PatternFill("solid", fgColor="1E293B")
        header_font = Font(bold=True, color="FFFFFF", size=11)
        link_font = Font(color="2563EB", underline="single")
        stop_fill = PatternFill("solid", fgColor="FEF3C7")

        ws.append(HEADERS)
        for idx in range(1, len(HEADERS) + 1):
            cell = ws.cell(row=1, column=idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

        for row_idx, rec in enumerate(records, start=2):
            stop_cat = rec.stop_category or classify_stop_category(rec.status, rec.status_notes, rec.apply_method)
            job_url_clean = _ILLEGAL_XML_RE.sub("", (rec.job_url or "").strip())
            apply_url_clean = _ILLEGAL_XML_RE.sub("", (rec.apply_url or rec.job_url or "").strip())
            ws.append(
                [
                    _safe_excel_text(rec.job_id),
                    _safe_excel_text(rec.title),
                    _safe_excel_text(rec.company),
                    _safe_excel_text(rec.source),
                    round(float(rec.match_score or 0.0), 1),
                    _safe_excel_text(", ".join(rec.matched_skills)),
                    _fmt_dt(rec.applied_at),
                    _safe_excel_text(rec.apply_method),
                    _safe_excel_text(rec.expected_result_date),
                    _safe_excel_text(rec.status),
                    _safe_excel_text(rec.status_channel),
                    _fmt_dt(rec.last_checked_at),
                    _safe_excel_text(rec.status_notes),
                    job_url_clean if job_url_clean.startswith(("http://", "https://")) else _safe_excel_text(job_url_clean),
                    apply_url_clean if apply_url_clean.startswith(("http://", "https://")) else _safe_excel_text(apply_url_clean),
                    _safe_excel_text(rec.profile_name),
                    _safe_excel_text(rec.resume_used),
                    _safe_excel_text(stop_cat),
                ]
            )
            ws.cell(row=row_idx, column=5).number_format = "0.0"
            status_cell = ws.cell(row=row_idx, column=10)
            if rec.status in STATUS_FILLS:
                status_cell.fill = STATUS_FILLS[rec.status]
            status_cell.font = Font(bold=True)
            if stop_cat:
                ws.cell(row=row_idx, column=18).fill = stop_fill
            for col_idx, raw_url in ((14, job_url_clean), (15, apply_url_clean)):
                if raw_url.startswith(("http://", "https://")):
                    url_cell = ws.cell(row=row_idx, column=col_idx)
                    url_cell.hyperlink = raw_url
                    url_cell.font = link_font
            for col_idx in range(1, len(HEADERS) + 1):
                ws.cell(row=row_idx, column=col_idx).alignment = Alignment(vertical="top", wrap_text=True)

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(HEADERS))}{max(1, len(records) + 1)}"
        for i, width in enumerate(COLUMN_WIDTHS, start=1):
            ws.column_dimensions[get_column_letter(i)].width = width

        # Summary Sheet
        summary_ws = wb.create_sheet("Summary")
        summary_ws.append(["Auto Job Pilot - Summary", ""])
        summary_ws["A1"].font = Font(bold=True, size=14)
        summary_ws.append(["Last Updated", _fmt_dt(datetime.now(timezone.utc))])
        summary_ws.append(["Total Tracked Jobs", len(records)])
        summary_ws.append(["", ""])
        summary_ws.append(["Status", "Count"])
        summary_ws["A5"].font = Font(bold=True)
        summary_ws["B5"].font = Font(bold=True)

        counts = Counter(r.status for r in records)
        for status, cnt in sorted(counts.items()):
            summary_ws.append([_safe_excel_text(status), cnt])

        # Stop Category Breakdown
        stop_counts = Counter(
            (r.stop_category or classify_stop_category(r.status, r.status_notes, r.apply_method))
            for r in records
        )
        stop_counts.pop("", None)
        summary_ws.append(["", ""])
        row_hdr = summary_ws.max_row + 1
        summary_ws.append(["Stop Category", "Count"])
        summary_ws.cell(row=row_hdr, column=1).font = Font(bold=True)
        summary_ws.cell(row=row_hdr, column=2).font = Font(bold=True)
        for cat, cnt in sorted(stop_counts.items(), key=lambda x: (-x[1], x[0])):
            summary_ws.append([_safe_excel_text(cat), cnt])

        # Source Breakdown
        summary_ws.append(["", ""])
        row_src = summary_ws.max_row + 1
        summary_ws.append(["Platform / Source", "Total", "Applied+", "Stopped"])
        for col_i in range(1, 5):
            summary_ws.cell(row=row_src, column=col_i).font = Font(bold=True)
        src_buckets: Dict[str, List[int]] = {}
        for r in records:
            b = src_buckets.setdefault(r.source or "Unknown", [0, 0, 0])
            b[0] += 1
            if r.status in ACTIVE_RESULT_STATUSES:
                b[1] += 1
            if r.stop_category and r.stop_category != "Employer Rejected":
                b[2] += 1
        for src, b in sorted(src_buckets.items(), key=lambda x: (-x[1][0], x[0])):
            summary_ws.append([_safe_excel_text(src), b[0], b[1], b[2]])

        # Profile Breakdown
        summary_ws.append(["", ""])
        row_prof = summary_ws.max_row + 1
        summary_ws.append(["Resume Profile", "Total", "Applied+"])
        for col_i in range(1, 4):
            summary_ws.cell(row=row_prof, column=col_i).font = Font(bold=True)
        prof_buckets: Dict[str, List[int]] = {}
        for r in records:
            b = prof_buckets.setdefault(r.profile_name or "Default", [0, 0])
            b[0] += 1
            if r.status in ACTIVE_RESULT_STATUSES:
                b[1] += 1
        for prof, b in sorted(prof_buckets.items(), key=lambda x: (-x[1][0], x[0])):
            summary_ws.append([_safe_excel_text(prof), b[0], b[1]])

        summary_ws.column_dimensions["A"].width = 36
        summary_ws.column_dimensions["B"].width = 16
        summary_ws.column_dimensions["C"].width = 14
        summary_ws.column_dimensions["D"].width = 14

        tmp_path = self.excel_path.with_suffix(".tmp.xlsx")
        wb.save(tmp_path)
        wb.close()

        try:
            os.replace(tmp_path, self.excel_path)
            self.last_warning = None
            if self.backup_path.exists():
                try:
                    self.backup_path.unlink(missing_ok=True)
                except OSError:
                    pass
            return None
        except PermissionError:
            shutil.copy2(tmp_path, self.backup_path)
            tmp_path.unlink(missing_ok=True)
            warn = (
                f"Main Excel file is open/locked; saved latest copy to {self.backup_path.name}. "
                "Close Excel so updates sync to the main file."
            )
            self.last_warning = warn
            return warn


def compute_application_analytics(records: List[ApplicationRecord]) -> dict:
    """Compute cumulative conversion funnel and per-portal/per-profile conversion metrics."""
    applied_statuses = {
        ApplicationStatus.APPLIED.value,
        ApplicationStatus.EMAIL_CONFIRMED.value,
        ApplicationStatus.ASSESSMENT.value,
        ApplicationStatus.INTERVIEW.value,
        ApplicationStatus.OFFER.value,
        ApplicationStatus.FOLLOW_UP_DUE.value,
    }
    email_statuses = {
        ApplicationStatus.EMAIL_CONFIRMED.value,
        ApplicationStatus.ASSESSMENT.value,
        ApplicationStatus.INTERVIEW.value,
        ApplicationStatus.OFFER.value,
    }
    assessment_statuses = {
        ApplicationStatus.ASSESSMENT.value,
        ApplicationStatus.INTERVIEW.value,
        ApplicationStatus.OFFER.value,
    }
    interview_statuses = {
        ApplicationStatus.INTERVIEW.value,
        ApplicationStatus.OFFER.value,
    }
    offer_statuses = {ApplicationStatus.OFFER.value}

    applied_cnt = sum(1 for r in records if r.status in applied_statuses)
    email_cnt = sum(1 for r in records if r.status in email_statuses)
    assess_cnt = sum(1 for r in records if r.status in assessment_statuses)
    interview_cnt = sum(1 for r in records if r.status in interview_statuses)
    offer_cnt = sum(1 for r in records if r.status in offer_statuses)

    base = max(1, applied_cnt)
    funnel = [
        {"stage": "Applied", "count": applied_cnt, "rate_pct": 100.0 if applied_cnt else 0.0},
        {"stage": "Email Confirmed", "count": email_cnt, "rate_pct": round(email_cnt / base * 100.0, 1)},
        {"stage": "Assessment", "count": assess_cnt, "rate_pct": round(assess_cnt / base * 100.0, 1)},
        {"stage": "Interview", "count": interview_cnt, "rate_pct": round(interview_cnt / base * 100.0, 1)},
        {"stage": "Offer", "count": offer_cnt, "rate_pct": round(offer_cnt / base * 100.0, 1)},
    ]

    def _aggregate_by(key_fn):
        buckets: Dict[str, dict] = {}
        for r in records:
            k = key_fn(r)
            b = buckets.setdefault(
                k,
                {"name": k, "total": 0, "applied": 0, "email_confirmed": 0, "interviews": 0, "offers": 0, "stopped": 0},
            )
            b["total"] += 1
            if r.status in applied_statuses:
                b["applied"] += 1
            if r.status in email_statuses:
                b["email_confirmed"] += 1
            if r.status in interview_statuses:
                b["interviews"] += 1
            if r.status in offer_statuses:
                b["offers"] += 1
            if r.stop_category and r.stop_category != "Employer Rejected":
                b["stopped"] += 1

        out = []
        for b in buckets.values():
            denom = max(1, b["applied"])
            b["apply_rate_pct"] = round(b["applied"] / max(1, b["total"]) * 100.0, 1)
            b["response_rate_pct"] = round(b["email_confirmed"] / denom * 100.0, 1) if b["applied"] else 0.0
            b["interview_rate_pct"] = round(b["interviews"] / denom * 100.0, 1) if b["applied"] else 0.0
            out.append(b)
        return sorted(out, key=lambda x: (x["applied"], x["total"]), reverse=True)

    by_portal = [
        {"portal": row.pop("name"), **row}
        for row in _aggregate_by(lambda r: r.source or "Unknown")
    ]
    by_profile = [
        {"profile": row.pop("name"), **row}
        for row in _aggregate_by(lambda r: r.profile_name or "Default")
    ]

    return {
        "total_tracked": len(records),
        "funnel": funnel,
        "by_portal": by_portal,
        "by_profile": by_profile,
    }
