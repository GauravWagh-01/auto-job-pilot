"""Thread-safe Excel (.xlsx) tracker for job applications and statuses."""

from __future__ import annotations

import json
import os
import shutil
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.models import ApplicationRecord, ApplicationStatus, classify_stop_category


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
        self.excel_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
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
                skills = [s.strip() for s in str(row[5] or "").split(",") if s.strip()]
                records.append(
                    ApplicationRecord(
                        job_id=str(row[0]),
                        title=str(row[1] or ""),
                        company=str(row[2] or ""),
                        source=str(row[3] or ""),
                        match_score=float(row[4] or 0.0),
                        matched_skills=skills,
                        applied_at=_parse_dt(row[6]),
                        apply_method=str(row[7] or ""),
                        expected_result_date=str(row[8] or ""),
                        status=str(row[9] or "Applied"),
                        status_channel=str(row[10] or ""),
                        last_checked_at=_parse_dt(row[11]),
                        status_notes=str(row[12] or ""),
                        job_url=str(row[13] or ""),
                        apply_url=str(row[14] or row[13] or ""),
                        profile_name=str(row[15] or "") if len(row) > 15 else "",
                        resume_used=str(row[16] or "") if len(row) > 16 else "",
                        stop_category=(
                            str(row[17] or "")
                            if len(row) > 17 and row[17]
                            else classify_stop_category(str(row[9] or ""), str(row[12] or ""), str(row[7] or ""))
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
            if records:
                self._save_cache(records)
            return records

    def _save_cache(self, records: List[ApplicationRecord]) -> None:
        payload = [r.model_dump(mode="json") for r in records]
        self.cache_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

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

    def update_status(self, job_id: str, status: str, notes: str = "") -> Optional[ApplicationRecord]:
        with self._lock:
            records = self.load_records()
            target: Optional[ApplicationRecord] = None
            for rec in records:
                if rec.job_id == job_id:
                    rec.status = status
                    rec.last_checked_at = datetime.now(timezone.utc)
                    if notes:
                        rec.status_notes = notes
                    rec.stop_category = classify_stop_category(rec.status, rec.status_notes, rec.apply_method)
                    target = rec
                    break
            if target is not None:
                self._write_workbook(records)
            return target

    def _write_workbook(self, records: List[ApplicationRecord]) -> Optional[str]:
        self._save_cache(records)
        wb = Workbook()
        ws = wb.active
        ws.title = "Applications"

        header_fill = PatternFill("solid", fgColor="1E293B")
        header_font = Font(bold=True, color="FFFFFF", size=11)

        ws.append(HEADERS)
        for idx in range(1, len(HEADERS) + 1):
            cell = ws.cell(row=1, column=idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

        for row_idx, rec in enumerate(records, start=2):
            ws.append(
                [
                    rec.job_id,
                    rec.title,
                    rec.company,
                    rec.source,
                    rec.match_score,
                    ", ".join(rec.matched_skills),
                    _fmt_dt(rec.applied_at),
                    rec.apply_method,
                    rec.expected_result_date,
                    rec.status,
                    rec.status_channel,
                    _fmt_dt(rec.last_checked_at),
                    rec.status_notes,
                    rec.job_url,
                    rec.apply_url or rec.job_url,
                    rec.profile_name,
                    rec.resume_used,
                    rec.stop_category or classify_stop_category(rec.status, rec.status_notes, rec.apply_method),
                ]
            )
            status_cell = ws.cell(row=row_idx, column=10)
            if rec.status in STATUS_FILLS:
                status_cell.fill = STATUS_FILLS[rec.status]
            status_cell.font = Font(bold=True)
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
            summary_ws.append([status, cnt])
        summary_ws.column_dimensions["A"].width = 36
        summary_ws.column_dimensions["B"].width = 16

        tmp_path = self.excel_path.with_suffix(".tmp.xlsx")
        wb.save(tmp_path)
        wb.close()

        try:
            os.replace(tmp_path, self.excel_path)
            return None
        except PermissionError:
            backup = self.excel_path.with_name(f"{self.excel_path.stem}_latest.xlsx")
            shutil.copy2(tmp_path, backup)
            tmp_path.unlink(missing_ok=True)
            return (
                f"Main Excel file is open/locked; saved latest copy to {backup.name}. "
                "Close Excel so updates sync to the main file."
            )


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
