"""Configuration management for Auto Job Pilot."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional
from pydantic import BaseModel, Field

from app.models import CustomPortalConfig, LoginMethod, PortalAccountConfig, ResumeSlot


BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = BASE_DIR / "data"


class CandidateSettings(BaseModel):
    full_name: str = ""
    email: str = ""
    phone: str = ""
    location: str = "Remote"
    linkedin_url: str = ""
    github_url: str = ""
    portfolio_url: str = ""
    extra_skills: List[str] = Field(default_factory=list)
    preferred_roles: List[str] = Field(default_factory=list)
    excluded_keywords: List[str] = Field(default_factory=lambda: ["senior staff", "director", "vp ", "clearance"])
    remote_only: bool = False
    notice_period_days: int = 0
    current_ctc_lpa: str = "0"
    expected_ctc_lpa: str = "5"
    willing_to_relocate: bool = True
    work_authorized: bool = True
    require_sponsorship: bool = False
    cover_note_template: str = (
        "Hello Hiring Team,\n\n"
        "I am writing to apply for the {job_title} position at {company}. "
        "My background matches key requirements for this role, including {matched_skills}.\n\n"
        "Please find my resume attached for your review. I would welcome the opportunity "
        "to discuss how I can contribute to your team.\n\n"
        "Best regards,\n{candidate_name}\n{candidate_email}\n{candidate_phone}"
    )


class EmailSettings(BaseModel):
    smtp_enabled: bool = False
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    imap_enabled: bool = False
    imap_host: str = "imap.gmail.com"
    imap_port: int = 993
    imap_user: str = ""
    imap_password: str = ""
    imap_lookback_days: int = 30


class AutomationSettings(BaseModel):
    enabled: bool = True
    auto_apply: bool = True
    dry_run: bool = False
    search_interval_minutes: int = 30
    status_check_interval_minutes: int = 15
    min_match_score: float = 40.0
    max_applies_per_cycle: int = 10
    max_applies_per_day: int = 30
    expected_result_days: int = 7
    apply_delay_seconds: float = 4.0
    action_delay_ms: int = 1200
    enable_sources: List[str] = Field(default_factory=lambda: ["remotive", "arbeitnow", "remoteok"])
    enable_browser_apply: bool = True
    browser_headless: bool = True
    browser_channel: str = "chromium"  # "chromium" | "msedge" | "chrome"
    cdp_url: str = ""  # Optional e.g. http://127.0.0.1:9222 to reuse an open Edge/Chrome window
    resume_folder_path: str = ""
    auto_sync_resume_folder: bool = True
    use_ollama_scoring: bool = False
    ollama_model: str = "llama3.2"
    ollama_url: str = "http://127.0.0.1:11434"


def default_portal_configs() -> Dict[str, PortalAccountConfig]:
    return {
        "remotive": PortalAccountConfig(enabled=True, login_via=LoginMethod.NONE.value),
        "arbeitnow": PortalAccountConfig(enabled=True, login_via=LoginMethod.NONE.value),
        "remoteok": PortalAccountConfig(enabled=True, login_via=LoginMethod.NONE.value),
        "himalayas": PortalAccountConfig(enabled=True, login_via=LoginMethod.NONE.value),
        "jobicy": PortalAccountConfig(enabled=True, login_via=LoginMethod.NONE.value),
        "linkedin": PortalAccountConfig(enabled=False, login_via=LoginMethod.BROWSER_SESSION.value),
        "naukri": PortalAccountConfig(enabled=False, login_via=LoginMethod.BROWSER_SESSION.value),
        "indeed": PortalAccountConfig(enabled=False, login_via=LoginMethod.BROWSER_SESSION.value),
        "internshala": PortalAccountConfig(enabled=False, login_via=LoginMethod.BROWSER_SESSION.value),
        "wellfound": PortalAccountConfig(enabled=False, login_via=LoginMethod.BROWSER_SESSION.value),
        "foundit": PortalAccountConfig(enabled=False, login_via=LoginMethod.BROWSER_SESSION.value),
        "glassdoor": PortalAccountConfig(enabled=False, login_via=LoginMethod.BROWSER_SESSION.value),
        "cutshort": PortalAccountConfig(enabled=False, login_via=LoginMethod.BROWSER_SESSION.value),
        "instahyre": PortalAccountConfig(enabled=False, login_via=LoginMethod.BROWSER_SESSION.value),
        "unstop": PortalAccountConfig(enabled=False, login_via=LoginMethod.BROWSER_SESSION.value),
    }


class AppConfig(BaseModel):
    candidate: CandidateSettings = Field(default_factory=CandidateSettings)
    email: EmailSettings = Field(default_factory=EmailSettings)
    automation: AutomationSettings = Field(default_factory=AutomationSettings)
    portals: Dict[str, PortalAccountConfig] = Field(default_factory=default_portal_configs)
    custom_portals: List[CustomPortalConfig] = Field(default_factory=list)
    profiles: List[ResumeSlot] = Field(default_factory=list)
    resume_path: Optional[str] = None
    excel_path: Optional[str] = None

    def masked_dict(self) -> dict:
        """Return config dictionary with secrets masked for UI display."""
        data = self.model_dump()
        if data["email"].get("smtp_password"):
            data["email"]["smtp_password"] = "********"
        if data["email"].get("imap_password"):
            data["email"]["imap_password"] = "********"
        for p_cfg in data.get("portals", {}).values():
            if p_cfg.get("password"):
                p_cfg["password"] = "********"
        for c_cfg in data.get("custom_portals", []):
            if c_cfg.get("password"):
                c_cfg["password"] = "********"
        return data


class ConfigStore:
    """Thread-safe JSON persistence for AppConfig."""

    def __init__(self, data_dir: Path = DEFAULT_DATA_DIR) -> None:
        self.data_dir = Path(data_dir)
        self.resume_dir = self.data_dir / "resume"
        self.tailored_dir = self.data_dir / "tailored_resumes"
        self.tracker_dir = self.data_dir / "tracker"
        self.logs_dir = self.data_dir / "logs"
        self.browser_profiles_dir = self.data_dir / "browser_profiles"
        self.config_file = self.data_dir / "config.json"
        self.profile_file = self.data_dir / "resume_profile.json"
        self.state_file = self.data_dir / "state.json"

        for d in (self.data_dir, self.resume_dir, self.tailored_dir, self.tracker_dir, self.logs_dir, self.browser_profiles_dir):
            d.mkdir(parents=True, exist_ok=True)

    def load(self) -> AppConfig:
        if not self.config_file.exists():
            cfg = AppConfig(excel_path=str(self.tracker_dir / "job_applications.xlsx"))
            self.save(cfg)
            return cfg
        raw = json.loads(self.config_file.read_text(encoding="utf-8"))
        cfg = AppConfig.model_validate(raw)
        # Ensure newly added built-in portals exist in older config files
        for pid, default_pcfg in default_portal_configs().items():
            if pid not in cfg.portals:
                cfg.portals[pid] = default_pcfg
        if not cfg.excel_path:
            cfg.excel_path = str(self.tracker_dir / "job_applications.xlsx")
        return cfg

    def save(self, cfg: AppConfig) -> AppConfig:
        if not cfg.excel_path:
            cfg.excel_path = str(self.tracker_dir / "job_applications.xlsx")
        self.config_file.write_text(cfg.model_dump_json(indent=2), encoding="utf-8")
        return cfg

    def update_from_payload(self, payload: dict) -> AppConfig:
        """Merge partial/full updates while preserving masked passwords."""
        current = self.load()
        cur_dict = current.model_dump()

        for section in ("candidate", "email", "automation"):
            if section in payload and isinstance(payload[section], dict):
                for key, val in payload[section].items():
                    if key in ("smtp_password", "imap_password") and val == "********":
                        continue
                    cur_dict[section][key] = val

        if "portals" in payload and isinstance(payload["portals"], dict):
            existing_portals = cur_dict.setdefault("portals", {})
            for pid, p_val in payload["portals"].items():
                if not isinstance(p_val, dict):
                    continue
                target = existing_portals.setdefault(pid, PortalAccountConfig().model_dump())
                for k, v in p_val.items():
                    if k == "password" and v == "********":
                        continue
                    target[k] = v

        if "custom_portals" in payload and isinstance(payload["custom_portals"], list):
            prev_passwords = {
                cp["portal_id"]: cp.get("password", "")
                for cp in cur_dict.get("custom_portals", [])
                if cp.get("portal_id")
            }
            new_customs = []
            for cp in payload["custom_portals"]:
                if isinstance(cp, dict):
                    if cp.get("password") == "********":
                        cp = {**cp, "password": prev_passwords.get(cp.get("portal_id", ""), "")}
                    new_customs.append(cp)
            cur_dict["custom_portals"] = new_customs

        for top_key in ("resume_path", "excel_path"):
            if top_key in payload:
                cur_dict[top_key] = payload[top_key]

        updated = AppConfig.model_validate(cur_dict)
        # Keep automation.enable_sources synced with enabled portals
        enabled_list = [pid for pid, pcfg in updated.portals.items() if pcfg.enabled]
        enabled_list.extend(cp.portal_id for cp in updated.custom_portals if cp.enabled)
        if "portals" in payload or "custom_portals" in payload or enabled_list:
            updated.automation.enable_sources = enabled_list
        return self.save(updated)
