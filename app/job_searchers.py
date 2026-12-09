"""Job search connectors for Remotive, Arbeitnow, and RemoteOK."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Dict, List, Optional, Tuple

import httpx
from bs4 import BeautifulSoup

from app.models import JobListing, ResumeProfile
from app.portals.browser_portal import has_saved_session, is_cdp_reachable, resolve_profile_dir, search_browser_portal
from app.portals.registry import get_portal_spec

if TYPE_CHECKING:
    from app.config import AppConfig


EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
IGNORED_EMAIL_PREFIXES = ("noreply@", "no-reply@", "donotreply@", "mailer-daemon@", "privacy@", "abuse@")
USER_AGENT = "AutoJobPilot/1.0 (+https://localhost)"


def _html_to_text_and_email(raw_html: str) -> Tuple[str, str]:
    """Strip HTML tags cleanly and extract an application email if present."""
    if not raw_html:
        return "", ""
    soup = BeautifulSoup(raw_html, "html.parser")
    apply_email = ""
    for link in soup.find_all("a", href=True):
        href = link["href"].strip()
        if href.lower().startswith("mailto:"):
            candidate = href.split(":", 1)[1].split("?", 1)[0].strip()
            if _is_valid_apply_email(candidate):
                apply_email = candidate
                break

    text = soup.get_text(separator=" ", strip=True)
    if not apply_email:
        for m in EMAIL_RE.finditer(text):
            if _is_valid_apply_email(m.group(0)):
                apply_email = m.group(0)
                break
    return text, apply_email


def _is_valid_apply_email(addr: str) -> bool:
    low = addr.lower().strip()
    if not low or any(low.startswith(p) for p in IGNORED_EMAIL_PREFIXES):
        return False
    if low.endswith((".png", ".jpg", ".jpeg", ".svg", "example.com")):
        return False
    return True


def _make_job_id(source: str, raw_id: str, url: str) -> str:
    seed = f"{source}:{raw_id}:{url}"
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12]


def _parse_dt(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return None


def fetch_remotive_jobs(query: str = "", limit: int = 40, client: Optional[httpx.Client] = None) -> List[JobListing]:
    params = {"limit": limit}
    if query:
        params["search"] = query
    own_client = client is None
    c = client or httpx.Client(timeout=20.0, headers={"User-Agent": USER_AGENT})
    try:
        resp = c.get("https://remotive.com/api/remote-jobs", params=params)
        resp.raise_for_status()
        jobs_data = resp.json().get("jobs", [])
    finally:
        if own_client:
            c.close()

    listings: List[JobListing] = []
    for item in jobs_data[:limit]:
        text, email = _html_to_text_and_email(item.get("description", ""))
        url = item.get("url", "")
        listings.append(
            JobListing(
                job_id=_make_job_id("remotive", str(item.get("id", "")), url),
                title=item.get("title", "Untitled Role"),
                company=item.get("company_name", "Unknown Company"),
                source="Remotive",
                url=url,
                apply_url=url,
                apply_email=email,
                location=item.get("candidate_required_location") or "Remote",
                remote=True,
                job_type=item.get("job_type", ""),
                salary=item.get("salary", "") or "",
                description=text,
                tags=list(item.get("tags") or []),
                published_at=_parse_dt(item.get("publication_date")),
            )
        )
    return listings


def fetch_arbeitnow_jobs(limit: int = 40, client: Optional[httpx.Client] = None) -> List[JobListing]:
    own_client = client is None
    c = client or httpx.Client(timeout=20.0, headers={"User-Agent": USER_AGENT})
    try:
        resp = c.get("https://www.arbeitnow.com/api/job-board-api")
        resp.raise_for_status()
        jobs_data = resp.json().get("data", [])
    finally:
        if own_client:
            c.close()

    listings: List[JobListing] = []
    for item in jobs_data[:limit]:
        text, email = _html_to_text_and_email(item.get("description", ""))
        url = item.get("url", "")
        created_ts = item.get("created_at")
        pub_dt = datetime.fromtimestamp(created_ts, tz=timezone.utc) if isinstance(created_ts, (int, float)) else None
        listings.append(
            JobListing(
                job_id=_make_job_id("arbeitnow", str(item.get("slug", "")), url),
                title=item.get("title", "Untitled Role"),
                company=item.get("company_name", "Unknown Company"),
                source="Arbeitnow",
                url=url,
                apply_url=url,
                apply_email=email,
                location=item.get("location") or ("Remote" if item.get("remote") else "Onsite"),
                remote=bool(item.get("remote", False)),
                job_type=", ".join(item.get("job_types") or []),
                description=text,
                tags=list(item.get("tags") or []),
                published_at=pub_dt,
            )
        )
    return listings


def fetch_remoteok_jobs(limit: int = 40, client: Optional[httpx.Client] = None) -> List[JobListing]:
    own_client = client is None
    c = client or httpx.Client(timeout=20.0, headers={"User-Agent": USER_AGENT})
    try:
        resp = c.get("https://remoteok.com/api")
        resp.raise_for_status()
        raw = resp.json()
    finally:
        if own_client:
            c.close()

    # First element on RemoteOK API is legal/metadata object
    jobs_data = [x for x in raw if isinstance(x, dict) and x.get("position")]
    listings: List[JobListing] = []
    for item in jobs_data[:limit]:
        text, email = _html_to_text_and_email(item.get("description", ""))
        url = item.get("url") or f"https://remoteok.com/remote-jobs/{item.get('id', '')}"
        apply_url = item.get("apply_url") or url
        listings.append(
            JobListing(
                job_id=_make_job_id("remoteok", str(item.get("id", "")), url),
                title=item.get("position", "Untitled Role"),
                company=item.get("company", "Unknown Company"),
                source="RemoteOK",
                url=url,
                apply_url=apply_url,
                apply_email=email,
                location=item.get("location") or "Remote",
                remote=True,
                description=text,
                tags=list(item.get("tags") or []),
                published_at=_parse_dt(item.get("date")),
            )
        )
    return listings


def fetch_himalayas_jobs(limit: int = 50, client: Optional[httpx.Client] = None) -> List[JobListing]:
    own_client = client is None
    c = client or httpx.Client(timeout=20.0, headers={"User-Agent": USER_AGENT})
    try:
        resp = c.get("https://himalayas.app/jobs/api", params={"limit": limit})
        resp.raise_for_status()
        jobs_data = resp.json().get("jobs", [])
    finally:
        if own_client:
            c.close()

    listings: List[JobListing] = []
    for item in jobs_data[:limit]:
        text, email = _html_to_text_and_email(item.get("description") or item.get("excerpt") or "")
        url = item.get("guid") or item.get("applicationLink") or ""
        apply_url = item.get("applicationLink") or url
        locs = item.get("locationRestrictions") or []
        loc_str = ", ".join(str(x) for x in locs) if locs else "Worldwide"
        pub_ts = item.get("pubDate")
        pub_dt = datetime.fromtimestamp(pub_ts, tz=timezone.utc) if isinstance(pub_ts, (int, float)) else None
        listings.append(
            JobListing(
                job_id=_make_job_id("himalayas", str(item.get("guid", "")), url),
                title=item.get("title", "Untitled Role"),
                company=item.get("companyName", "Unknown Company"),
                source="Himalayas",
                url=url,
                apply_url=apply_url,
                apply_email=email,
                location=loc_str,
                remote=True,
                job_type=item.get("employmentType", "") or "",
                description=text,
                tags=list(item.get("categories") or []),
                published_at=pub_dt,
            )
        )
    return listings


def fetch_jobicy_jobs(geo: str = "apac", limit: int = 50, client: Optional[httpx.Client] = None) -> List[JobListing]:
    own_client = client is None
    c = client or httpx.Client(timeout=20.0, headers={"User-Agent": USER_AGENT})
    try:
        resp = c.get("https://jobicy.com/api/v2/remote-jobs", params={"count": limit, "geo": geo})
        resp.raise_for_status()
        jobs_data = resp.json().get("jobs", [])
    finally:
        if own_client:
            c.close()

    listings: List[JobListing] = []
    for item in jobs_data[:limit]:
        text, email = _html_to_text_and_email(item.get("jobDescription") or item.get("jobExcerpt") or "")
        url = item.get("url", "")
        jtype = item.get("jobType")
        jtype_str = ", ".join(jtype) if isinstance(jtype, list) else str(jtype or "")
        tags = list(item.get("jobIndustry") or []) if isinstance(item.get("jobIndustry"), list) else []
        listings.append(
            JobListing(
                job_id=_make_job_id("jobicy", str(item.get("id", "")), url),
                title=item.get("jobTitle", "Untitled Role"),
                company=item.get("companyName", "Unknown Company"),
                source="Jobicy",
                url=url,
                apply_url=url,
                apply_email=email,
                location=item.get("jobGeo") or "APAC / India",
                remote=True,
                job_type=jtype_str,
                description=text,
                tags=tags,
                published_at=_parse_dt(item.get("pubDate")),
            )
        )
    return listings


def search_all_sources(
    sources: List[str],
    profile: ResumeProfile,
    limit_per_source: int = 35,
    cfg: Optional["AppConfig"] = None,
    browser_profiles_dir: Optional[Path] = None,
) -> Tuple[List[JobListing], List[str]]:
    """Query enabled job sources (APIs + portal plugins), deduplicate, and return errors non-fatally."""
    query_hint = ""
    if profile.target_roles:
        query_hint = profile.target_roles[0]
    elif profile.skills:
        query_hint = profile.skills[0]

    location_hint = cfg.candidate.location if cfg else "India"
    geo_hint = "apac" if "india" in location_hint.lower() else "anywhere"

    api_fetchers: Dict[str, Callable[[], List[JobListing]]] = {
        "remotive": lambda: fetch_remotive_jobs(query=query_hint, limit=limit_per_source),
        "arbeitnow": lambda: fetch_arbeitnow_jobs(limit=limit_per_source),
        "remoteok": lambda: fetch_remoteok_jobs(limit=limit_per_source),
        "himalayas": lambda: fetch_himalayas_jobs(limit=max(40, limit_per_source)),
        "jobicy": lambda: fetch_jobicy_jobs(geo=geo_hint, limit=max(40, limit_per_source)),
    }

    collected: List[JobListing] = []
    errors: List[str] = []
    custom_portals = cfg.custom_portals if cfg else []
    location_hint = cfg.candidate.location if cfg else "India"
    cdp_url = cfg.automation.cdp_url if cfg else ""
    cdp_live = is_cdp_reachable(cdp_url)
    effective_cdp = cdp_url if cdp_live else ""
    browser_channel = cfg.automation.browser_channel if cfg else "chromium"

    for src in sources:
        key = src.lower().strip()
        fn = api_fetchers.get(key)
        if fn:
            try:
                collected.extend(fn())
            except Exception as exc:
                errors.append(f"{src} fetch failed: {exc}")
            continue

        spec = get_portal_spec(key, custom_portals)
        if not spec:
            errors.append(f"Unknown job source: {src}")
            continue

        if browser_profiles_dir is None:
            errors.append(f"{spec.name}: browser profile directory unavailable.")
            continue

        profile_dir = resolve_profile_dir(browser_profiles_dir, spec.portal_id)
        has_domain_auth = has_saved_session(profile_dir, spec.login_url, spec.auth_cookie_names)
        if spec.requires_login and not spec.public_search and not effective_cdp and not has_domain_auth:
            errors.append(f"{spec.name}: login session missing — click 'Shared Tab' or import cookies in Job Portals.")
            continue

        found, err = search_browser_portal(
            spec,
            profile,
            profile_dir,
            location=location_hint,
            limit=min(15, limit_per_source),
            browser_channel=browser_channel,
            cdp_url=effective_cdp,
        )
        collected.extend(found)
        if err:
            errors.append(err)

    # Deduplicate by normalized (title, company)
    deduped: List[JobListing] = []
    seen = set()
    for job in collected:
        sig = (re.sub(r"\W+", "", job.title.lower()), re.sub(r"\W+", "", job.company.lower()))
        if sig in seen:
            continue
        seen.add(sig)
        deduped.append(job)

    return deduped, errors
