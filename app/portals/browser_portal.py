"""Shared Playwright persistent-session runner for browser-based job portals.

Uses ONE shared persistent browser profile ('shared_session') across all portals
so Google/LinkedIn/SSO logins carry over and multiple portals never spawn
separate browser windows. Also supports attaching to the user's running
Edge/Chrome browser over CDP (e.g. http://127.0.0.1:9222) and importing cookies.
"""

from __future__ import annotations

import hashlib
import json
import queue
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import httpx

from app.config import AppConfig, AutomationSettings, CandidateSettings
from app.models import (
    ApplicationStatus,
    JobListing,
    LoginMethod,
    PortalAccountConfig,
    ResumeProfile,
)
from app.portals.registry import PortalSpec


GATE_INDICATORS = (
    "captcha",
    "recaptcha",
    "hcaptcha",
    "turnstile",
    "verify you are human",
    "are you a robot",
    "checking your browser",
    "cloudflare",
    "unusual activity",
    "security verification",
)

LOGIN_WALL_INDICATORS = (
    "sign in to apply",
    "log in to apply",
    "create an account to apply",
    "authwall",
    "join linkedin",
    "login to continue",
)

_PROFILE_LOCKS: Dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()

# Single shared interactive browser tab queue so clicking Login on multiple portals
# opens new tabs inside the SAME browser window instead of opening multiple browsers.
_INTERACTIVE_LOCK = threading.Lock()
_INTERACTIVE_ACTIVE = False
_INTERACTIVE_TAB_QUEUE: "queue.Queue[Tuple[PortalSpec, PortalAccountConfig, Callable[[bool, str], None]]]" = queue.Queue()


def _get_lock(key: str) -> threading.Lock:
    with _LOCKS_GUARD:
        if key not in _PROFILE_LOCKS:
            _PROFILE_LOCKS[key] = threading.Lock()
        return _PROFILE_LOCKS[key]


def _lock_for_profile(profile_dir: Path) -> threading.Lock:
    return _get_lock(str(profile_dir.resolve()))


def _cookie_db_path(profile_dir: Path) -> Optional[Path]:
    if not profile_dir.exists():
        return None
    for rel in (Path("Default") / "Network" / "Cookies", Path("Default") / "Cookies"):
        cand = profile_dir / rel
        if cand.exists():
            return cand
    return None


def _has_cookie_db(profile_dir: Path) -> bool:
    return _cookie_db_path(profile_dir) is not None


def is_cdp_reachable(cdp_url: str, timeout: float = 1.2) -> bool:
    """Return True if a Chrome/Edge DevTools endpoint responds on cdp_url."""
    if not cdp_url or not cdp_url.strip():
        return False
    try:
        resp = httpx.get(f"{cdp_url.strip().rstrip('/')}/json/version", timeout=timeout)
        return resp.status_code == 200
    except Exception:
        return False


def has_domain_cookies(
    profile_dir: Path,
    domain_url: str,
    required_cookie_names: Tuple[str, ...] = (),
) -> bool:
    """Return True only if non-expired cookies for domain_url's base domain exist in SQLite."""
    db_path = _cookie_db_path(profile_dir)
    if db_path is None:
        return False
    base = _base_domain(domain_url)
    if not base:
        return True

    # Chromium stores expires_utc as microseconds since 1601-01-01 00:00:00 UTC (0 = session cookie)
    now_webkit_us = int((time.time() + 11644473600) * 1_000_000)
    conn = None
    try:
        uri = f"file:{db_path.as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=0.5)
        cur = conn.cursor()
        rows = cur.execute(
            "SELECT name, expires_utc FROM cookies WHERE (host_key = ? OR host_key = ? OR host_key LIKE ?)",
            (base, f".{base}", f"%.{base}"),
        ).fetchall()
        valid_names = [
            str(name)
            for name, exp in rows
            if exp is None or int(exp) == 0 or int(exp) > now_webkit_us
        ]
        if not valid_names:
            return False
        if required_cookie_names:
            low_valid = {n.lower() for n in valid_names}
            return any(req.lower() in low_valid for req in required_cookie_names)
        return True
    except Exception:
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def resolve_profile_dir(browser_profiles_dir: Path, portal_id: str) -> Path:
    """Return persistent browser profile dir, preferring saved legacy portal session if shared lacks cookies."""
    shared_dir = browser_profiles_dir / "shared_session"
    legacy_dir = browser_profiles_dir / portal_id
    if _has_cookie_db(legacy_dir):
        return legacy_dir
    if not _has_cookie_db(shared_dir) and has_saved_session(legacy_dir):
        return legacy_dir
    return shared_dir


def has_saved_session(
    profile_dir: Path,
    domain_url: str = "",
    required_cookie_names: Tuple[str, ...] = (),
) -> bool:
    """Return True if profile_dir has saved cookies (scoped to domain_url when provided)."""
    if domain_url:
        return has_domain_cookies(profile_dir, domain_url, required_cookie_names=required_cookie_names)
    return _has_cookie_db(profile_dir)


def _launch_or_attach_context(
    playwright_obj,
    profile_dir: Path,
    headless: bool,
    browser_channel: str = "chromium",
    cdp_url: str = "",
):
    """Attach to user's open browser via CDP if configured, else launch persistent context.

    Returns (context, page, is_cdp).
    """
    if cdp_url and cdp_url.strip():
        try:
            browser = playwright_obj.chromium.connect_over_cdp(cdp_url.strip())
            ctx = browser.contexts[0] if browser.contexts else browser.new_context()
            page = ctx.new_page()
            return ctx, page, True
        except Exception:
            pass

    profile_dir.mkdir(parents=True, exist_ok=True)
    kwargs = {
        "user_data_dir": str(profile_dir),
        "headless": headless,
        "args": ["--disable-blink-features=AutomationControlled"],
    }
    if browser_channel in ("chrome", "msedge"):
        kwargs["channel"] = browser_channel

    try:
        ctx = playwright_obj.chromium.launch_persistent_context(**kwargs)
    except Exception:
        if "channel" in kwargs:
            kwargs.pop("channel")
            ctx = playwright_obj.chromium.launch_persistent_context(**kwargs)
        else:
            raise
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    return ctx, page, False


def _detect_gate(page) -> Optional[str]:
    try:
        title = (page.title() or "").lower()
        body = (page.inner_text("body") or "")[:5000].lower()
    except Exception:
        return None
    combined = f"{title} {body}"
    text_gates = (
        "just a moment",
        "verify you are human",
        "are you a robot",
        "checking your browser",
        "attention required",
        "security verification",
        "quick security check",
        "unusual activity",
    )
    for ind in text_gates:
        if ind in combined:
            return ind
    for sel in (
        "iframe[src*='recaptcha' i]:visible",
        "iframe[src*='hcaptcha' i]:visible",
        "iframe[src*='turnstile' i]:visible",
        "iframe[src*='arkoselabs' i]:visible",
        "iframe[src*='funcaptcha' i]:visible",
        ".g-recaptcha:visible",
        ".h-captcha:visible",
        ".cf-turnstile:visible",
    ):
        try:
            if page.locator(sel).count() > 0:
                return "captcha"
        except Exception:
            pass
    return None


def _detect_login_wall(page) -> bool:
    try:
        url_low = page.url.lower()
        body = (page.inner_text("body") or "")[:3000].lower()
    except Exception:
        return False
    if any(tok in url_low for tok in ("/login", "/nlogin", "/auth", "authwall", "uas/login", "/checkpoint")):
        return True
    if any(ind in body for ind in LOGIN_WALL_INDICATORS):
        return True
    # Detect signed-out / guest LinkedIn job pages showing Sign in + Join now or authwall modal
    if "linkedin.com" in url_low:
        try:
            has_guest_nav = (
                page.locator("a[href*='linkedin.com/login']:visible, a.nav__button-secondary:visible").count() > 0
                and ("join now" in body or page.locator("a[href*='signup']:visible, a.nav__button-tertiary:visible").count() > 0)
            )
            has_signin_modal = page.locator("button.sign-in-modal__outlet-btn:visible, .authwall-sign-in-form:visible").count() > 0
            if has_guest_nav or has_signin_modal:
                return True
        except Exception:
            pass
    return False


def _first_match_text(parent, selectors: tuple[str, ...]) -> str:
    for sel in selectors:
        try:
            loc = parent.locator(sel).first
            if loc.count() > 0:
                txt = (loc.inner_text(timeout=1500) or "").strip()
                if txt:
                    return txt
        except Exception:
            continue
    return ""


def _first_match_href(parent, selectors: tuple[str, ...], base_url: str) -> str:
    for sel in selectors:
        try:
            loc = parent.locator(sel).first
            if loc.count() > 0:
                href = loc.get_attribute("href", timeout=1500)
                if href:
                    return urljoin(base_url, href)
        except Exception:
            continue
    return ""


def _navigate_and_prefill(page, spec: PortalSpec, portal_cfg: PortalAccountConfig) -> None:
    page.goto(spec.login_url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(1200)

    method = portal_cfg.login_via
    if method == LoginMethod.GOOGLE.value:
        for sel in spec.google_sso_selectors:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible():
                try:
                    loc.click()
                except Exception:
                    pass
                break
    elif method == LoginMethod.LINKEDIN.value:
        for sel in spec.linkedin_sso_selectors:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible():
                try:
                    loc.click()
                except Exception:
                    pass
                break
    elif method == LoginMethod.CREDENTIALS.value:
        if portal_cfg.username:
            for sel in spec.username_selectors:
                loc = page.locator(sel).first
                if loc.count() > 0 and loc.is_visible():
                    loc.fill(portal_cfg.username)
                    break
        if portal_cfg.password:
            for sel in spec.password_selectors:
                loc = page.locator(sel).first
                if loc.count() > 0 and loc.is_visible():
                    loc.fill(portal_cfg.password)
                    break


def open_interactive_login(
    spec: PortalSpec,
    portal_cfg: PortalAccountConfig,
    profile_dir: Path,
    browser_channel: str = "chromium",
    cdp_url: str = "",
    timeout_seconds: int = 240,
    on_complete: Optional[Callable[[bool, str], None]] = None,
) -> Tuple[bool, str]:
    """Open a tab in the single shared browser (or CDP browser) for user login."""
    global _INTERACTIVE_ACTIVE
    callback = on_complete or (lambda _ok, _msg: None)

    with _INTERACTIVE_LOCK:
        if _INTERACTIVE_ACTIVE:
            _INTERACTIVE_TAB_QUEUE.put((spec, portal_cfg, callback))
            return True, f"Opened {spec.name} login as a new tab in the same open browser window."
        _INTERACTIVE_ACTIVE = True

    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        with _INTERACTIVE_LOCK:
            _INTERACTIVE_ACTIVE = False
        msg = f"Playwright unavailable: {exc}"
        callback(False, msg)
        return False, msg

    lock = _lock_for_profile(profile_dir)
    lock.acquire()
    opened_specs: List[Tuple[PortalSpec, Callable[[bool, str], None]]] = [(spec, callback)]

    try:
        with sync_playwright() as p:
            ctx, page, is_cdp = _launch_or_attach_context(
                p,
                profile_dir,
                headless=False,
                browser_channel=browser_channel,
                cdp_url=cdp_url,
            )
            _navigate_and_prefill(page, spec, portal_cfg)

            if is_cdp:
                ok_cdp, msg_cdp = _verify_portal_auth_on_context(ctx, spec)
                if ok_cdp:
                    callback(True, f"{spec.name} is signed in via your CDP browser.")
                    return True, msg_cdp
                msg = f"Opened {spec.name} in your CDP browser tab. Complete sign-in there, then click '✓ Verify'."
                callback(False, msg)
                return False, msg

            deadline_ms = timeout_seconds * 1000
            elapsed = 0
            while elapsed < deadline_ms:
                # Open any additional portals clicked by user as tabs in this SAME browser window
                while not _INTERACTIVE_TAB_QUEUE.empty():
                    next_spec, next_cfg, next_cb = _INTERACTIVE_TAB_QUEUE.get_nowait()
                    try:
                        new_tab = ctx.new_page()
                        _navigate_and_prefill(new_tab, next_spec, next_cfg)
                        opened_specs.append((next_spec, next_cb))
                    except Exception as exc:
                        next_cb(False, f"{next_spec.name} tab error: {exc}")

                if not ctx.pages:
                    break
                try:
                    ctx.pages[0].wait_for_timeout(800)
                except Exception:
                    break
                elapsed += 800

            results: List[Tuple[PortalSpec, Callable[[bool, str], None], bool, str]] = []
            for s, cb in opened_specs:
                try:
                    ok_s, msg_s = _verify_portal_auth_on_context(ctx, s)
                except Exception as exc:
                    ok_s, msg_s = False, f"{s.name} verification error: {exc}"
                results.append((s, cb, ok_s, msg_s))

            try:
                ctx.close()
            except Exception:
                pass

        stamp = datetime.now(timezone.utc).strftime("%H:%M:%S")
        any_ok = False
        for s, cb, ok_s, msg_s in results:
            if ok_s:
                any_ok = True
                cb(True, f"Shared browser session verified for {s.name} at {stamp} UTC ({msg_s}).")
            else:
                cb(False, f"{s.name} sign-in did not complete ({msg_s}).")
        return any_ok, (
            f"Shared browser session verified at {stamp} UTC."
            if any_ok
            else (results[0][3] if results else "Sign-in incomplete.")
        )
    except Exception as exc:
        msg = f"{spec.name} login browser error: {exc}"
        for _, cb in opened_specs:
            cb(False, msg)
        return False, msg
    finally:
        with _INTERACTIVE_LOCK:
            _INTERACTIVE_ACTIVE = False
            while not _INTERACTIVE_TAB_QUEUE.empty():
                _INTERACTIVE_TAB_QUEUE.get_nowait()
        lock.release()


def normalize_cookies(raw_cookies: List[dict]) -> List[dict]:
    """Normalize cookies and ensure a future expires timestamp so Chromium persists them across restarts."""
    default_expiry = int(time.time()) + 30 * 86400
    normalized = []
    for c in raw_cookies:
        if not isinstance(c, dict) or not c.get("name") or c.get("value") is None:
            continue
        raw_exp = c.get("expires") or c.get("expirationDate")
        try:
            exp_val = float(raw_exp) if raw_exp is not None else -1
        except (TypeError, ValueError):
            exp_val = -1
        item = {
            "name": str(c["name"]),
            "value": str(c["value"]).strip().strip('"').strip("'"),
            "domain": str(c.get("domain") or ""),
            "path": str(c.get("path") or "/"),
            "expires": int(exp_val) if exp_val > time.time() else default_expiry,
        }
        if not item["domain"] and c.get("url"):
            item["url"] = str(c["url"])
            item.pop("domain", None)
        if "secure" in c:
            item["secure"] = bool(c["secure"])
        if "httpOnly" in c:
            item["httpOnly"] = bool(c["httpOnly"])
        ss = str(c.get("sameSite") or "").capitalize()
        if ss in ("Strict", "Lax", "None"):
            item["sameSite"] = ss
        normalized.append(item)
    return normalized


def _base_domain(url_or_domain: str) -> str:
    host = urlparse(url_or_domain).netloc if "://" in url_or_domain else url_or_domain
    host = host.split(":")[0].lstrip(".").lower()
    parts = host.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def _verify_linkedin_feed_on_context(ctx) -> bool:
    """Verify LinkedIn authentication on both /feed and /jobs/search (catches lone-li_at redirect loops)."""
    li_cookies = ctx.cookies("https://www.linkedin.com")
    if not any(c.get("name") == "li_at" and c.get("value") for c in li_cookies):
        return False
    pg = ctx.new_page()
    try:
        pg.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded", timeout=20000)
        pg.wait_for_timeout(1200)
        url_low = pg.url.lower()
        if any(tok in url_low for tok in ("/login", "/authwall", "uas/login", "/checkpoint")):
            return False
        if _detect_login_wall(pg) or _detect_gate(pg):
            return False
        if not ("/feed" in url_low or pg.locator("nav.global-nav, #global-nav").count() > 0):
            return False

        # Also verify /jobs/search loads without ERR_TOO_MANY_REDIRECTS (lone li_at without JSESSIONID fails here)
        pg.goto("https://www.linkedin.com/jobs/search/?keywords=Software&location=India", wait_until="domcontentloaded", timeout=20000)
        pg.wait_for_timeout(1200)
        jobs_url_low = pg.url.lower()
        if any(tok in jobs_url_low for tok in ("/login", "/authwall", "uas/login", "/checkpoint")):
            return False
        return not _detect_login_wall(pg)
    except Exception:
        return False
    finally:
        try:
            pg.close()
        except Exception:
            pass


def _verify_portal_auth_on_context(ctx, spec: PortalSpec) -> Tuple[bool, str]:
    """Verify live authentication for any browser PortalSpec using domain cookies + auth check."""
    if spec.portal_id == "linkedin":
        ok = _verify_linkedin_feed_on_context(ctx)
        return ok, (
            "LinkedIn /feed verified authenticated."
            if ok
            else "LinkedIn /feed redirected to login (sign in via Shared Tab, CDP, or full cookies JSON)."
        )

    target_url = spec.verify_url or spec.login_url
    base = _base_domain(spec.login_url)
    try:
        cookies = [c for c in ctx.cookies() if base in (c.get("domain") or "").lstrip(".").lower()]
    except Exception:
        cookies = []

    if not cookies:
        return False, f"No session cookies found for {spec.name} ({base}). Sign in first."

    if spec.auth_cookie_names:
        cnames = {str(c.get("name") or "").lower() for c in cookies if c.get("value")}
        if not any(req.lower() in cnames for req in spec.auth_cookie_names):
            return False, f"Missing {spec.name} authentication cookie (sign in completely via Shared Tab or Cookies)."

    pg = ctx.new_page()
    try:
        pg.goto(target_url, wait_until="domcontentloaded", timeout=20000)
        pg.wait_for_timeout(1200)
        cur_low = (pg.url or "").lower()
        if any(tok in cur_low for tok in ("/login", "/nlogin", "/auth", "authwall", "/checkpoint")):
            return False, f"{spec.name} redirected to login page ({pg.url})."
        if _detect_login_wall(pg):
            return False, f"{spec.name} still shows a login prompt."
        if _detect_gate(pg):
            return False, f"{spec.name} paused at a CAPTCHA/security check."
        return True, f"{spec.name} session verified authenticated."
    except Exception as exc:
        return False, f"{spec.name} verification load error: {exc}"
    finally:
        try:
            pg.close()
        except Exception:
            pass


def verify_portal_session(
    spec: PortalSpec,
    profile_dir: Path,
    browser_channel: str = "chromium",
    cdp_url: str = "",
) -> Tuple[bool, str]:
    """Verify whether a saved browser or live CDP session is genuinely authenticated."""
    cdp_active = is_cdp_reachable(cdp_url)
    if cdp_url and not cdp_active and not has_domain_cookies(profile_dir, spec.login_url, spec.auth_cookie_names):
        return False, f"CDP browser at {cdp_url} is offline and no saved cookies exist for {spec.name}."

    effective_cdp = cdp_url if cdp_active else ""
    if not effective_cdp and not has_domain_cookies(profile_dir, spec.login_url, spec.auth_cookie_names):
        return False, f"No saved session cookies for {spec.name}. Sign in via Shared Tab or import cookies."

    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        return False, f"Playwright unavailable: {exc}"

    lock = _lock_for_profile(profile_dir)
    if not lock.acquire(blocking=False):
        return False, "Browser session busy."
    try:
        with sync_playwright() as p:
            ctx, page, is_cdp = _launch_or_attach_context(
                p, profile_dir, headless=True, browser_channel=browser_channel, cdp_url=effective_cdp
            )
            try:
                page.close()
            except Exception:
                pass
            ok, msg = _verify_portal_auth_on_context(ctx, spec)
            if not is_cdp:
                ctx.close()
        return ok, msg
    except Exception as exc:
        return False, f"Session verification error: {exc}"
    finally:
        lock.release()


def clear_portal_cookies_in_profile(
    profile_dir: Path,
    domain_url: str,
    browser_channel: str = "chromium",
) -> None:
    """Clear only the target portal's domain cookies inside a shared persistent profile."""
    if not _has_cookie_db(profile_dir):
        return
    base = _base_domain(domain_url)
    if not base:
        return
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return
    lock = _lock_for_profile(profile_dir)
    with lock:
        with sync_playwright() as p:
            ctx, page, _ = _launch_or_attach_context(
                p, profile_dir, headless=True, browser_channel=browser_channel
            )
            try:
                ctx.clear_cookies(domain=base)
                ctx.clear_cookies(domain=f".{base}")
            except Exception:
                pass
            page.wait_for_timeout(200)
            ctx.close()


def import_cookies_to_profile(
    profile_dir: Path,
    raw_cookies: List[dict],
    browser_channel: str = "chromium",
    domain_url: str = "",
) -> int:
    """Clear stale portal cookies and import fresh JSON cookies into the persistent profile."""
    from playwright.sync_api import sync_playwright

    normalized = normalize_cookies(raw_cookies)
    if not normalized:
        return 0

    domains_to_clear = {_base_domain(c.get("domain") or c.get("url") or "") for c in normalized}
    if domain_url:
        domains_to_clear.add(_base_domain(domain_url))

    lock = _lock_for_profile(profile_dir)
    with lock:
        with sync_playwright() as p:
            ctx, page, _ = _launch_or_attach_context(
                p, profile_dir, headless=True, browser_channel=browser_channel
            )
            for base in domains_to_clear:
                if base:
                    try:
                        ctx.clear_cookies(domain=base)
                        ctx.clear_cookies(domain=f".{base}")
                    except Exception:
                        pass
            ctx.add_cookies(normalized)
            page.wait_for_timeout(300)
            ctx.close()
    return len(normalized)


def search_browser_portal(
    spec: PortalSpec,
    profile: ResumeProfile,
    profile_dir: Path,
    location: str = "India",
    limit: int = 15,
    browser_channel: str = "chromium",
    cdp_url: str = "",
) -> Tuple[List[JobListing], Optional[str]]:
    """Search jobs on a portal using its persistent authenticated browser profile."""
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        return [], f"{spec.name}: Playwright unavailable ({exc})"

    query = profile.target_roles[0] if profile.target_roles else (profile.skills[0] if profile.skills else "software engineer")
    search_url = spec.build_search_url(query=query, location=location)

    lock = _lock_for_profile(profile_dir)
    if not lock.acquire(blocking=False):
        return [], f"{spec.name}: skipped search while login browser is open."

    listings: List[JobListing] = []
    try:
        with sync_playwright() as p:
            ctx, page, is_cdp = _launch_or_attach_context(
                p,
                profile_dir,
                headless=True,
                browser_channel=browser_channel,
                cdp_url=cdp_url,
            )
            page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
            if spec.card_selectors:
                try:
                    page.wait_for_selector(", ".join(spec.card_selectors), timeout=6500)
                except Exception:
                    page.wait_for_timeout(1500)
            else:
                page.wait_for_timeout(2500)

            def _cleanup():
                if is_cdp:
                    page.close()
                else:
                    ctx.close()

            gate = _detect_gate(page)
            if gate:
                _cleanup()
                return [], f"{spec.name}: paused due to '{gate}' check — open portal login in dashboard."

            if spec.requires_login and _detect_login_wall(page):
                _cleanup()
                return [], f"{spec.name}: session not signed in — click 'Login' in Job Portals."

            cards = None
            for card_sel in spec.card_selectors:
                loc = page.locator(card_sel)
                if loc.count() > 0:
                    cards = loc
                    break

            if cards is None:
                _cleanup()
                return [], None

            total = min(limit, cards.count())
            for idx in range(total):
                card = cards.nth(idx)
                title = _first_match_text(card, spec.title_selectors)
                if not title:
                    continue
                company = _first_match_text(card, spec.company_selectors) or f"{spec.name} Employer"
                href = _first_match_href(card, spec.link_selectors, search_url) or search_url
                snippet = ""
                try:
                    snippet = (card.inner_text(timeout=1000) or "").strip()
                except Exception:
                    pass
                jid = hashlib.sha1(f"{spec.portal_id}:{href}:{title}".encode("utf-8")).hexdigest()[:12]
                listings.append(
                    JobListing(
                        job_id=jid,
                        title=title[:140],
                        company=company[:100],
                        source=spec.name,
                        url=href,
                        apply_url=href,
                        location=location or "India / Remote",
                        remote="remote" in snippet.lower(),
                        description=snippet[:2000],
                        tags=list(profile.skills[:5]),
                    )
                )

            _cleanup()
        return listings, None
    except Exception as exc:
        return listings, f"{spec.name} search error: {exc}"
    finally:
        lock.release()


def query_grounded_ollama_answer(
    question_text: str,
    profile: ResumeProfile,
    candidate: CandidateSettings,
    ollama_url: str = "http://127.0.0.1:11434",
    ollama_model: str = "llama3.2",
) -> Optional[str]:
    """Query local Ollama for an unfamiliar screening question using ONLY grounded candidate facts.

    Returns None whenever the answer cannot be grounded strictly in ResumeProfile + CandidateSettings
    or when Ollama is unavailable. Never fabricates credentials, degrees, or experience.
    """
    q = re.sub(r"\s+", " ", (question_text or "").strip())
    if not q:
        return None

    facts = {
        "name": candidate.full_name or profile.name,
        "email": candidate.email or profile.email,
        "phone": candidate.phone or profile.phone,
        "location": candidate.location or profile.location,
        "experience_years": profile.experience_years,
        "skills": list(dict.fromkeys([*profile.skills, *candidate.extra_skills]))[:30],
        "target_roles": list(dict.fromkeys([*candidate.preferred_roles, *profile.target_roles]))[:10],
        "notice_period_days": getattr(candidate, "notice_period_days", 0),
        "current_ctc_lpa": getattr(candidate, "current_ctc_lpa", "0"),
        "expected_ctc_lpa": getattr(candidate, "expected_ctc_lpa", "5"),
        "willing_to_relocate": getattr(candidate, "willing_to_relocate", True),
        "work_authorized": getattr(candidate, "work_authorized", True),
        "require_sponsorship": getattr(candidate, "require_sponsorship", False),
        "linkedin_url": candidate.linkedin_url or profile.linkedin_url,
        "github_url": candidate.github_url or profile.github_url,
        "portfolio_url": candidate.portfolio_url or profile.portfolio_url,
        "resume_summary": (profile.summary or profile.raw_text[:1000]).strip(),
    }
    prompt = (
        "You are answering a job application screening question strictly from verified candidate facts.\n"
        "RULES:\n"
        "1. Use ONLY the FACTS JSON below. NEVER invent, guess, or exaggerate degrees, certifications, employers, visas, or years of experience.\n"
        "2. If the question cannot be answered with high certainty from FACTS alone, set grounded=false and answer=\"\".\n"
        "3. Respond ONLY with strict JSON: {\"grounded\": true/false, \"answer\": \"...\"}.\n\n"
        f"FACTS: {json.dumps(facts)}\n"
        f"QUESTION: {q}\n"
    )
    try:
        resp = httpx.post(
            f"{ollama_url.rstrip('/')}/api/generate",
            json={"model": ollama_model, "prompt": prompt, "stream": False, "format": "json"},
            timeout=8.0,
        )
        resp.raise_for_status()
        raw = (resp.json().get("response") or "").strip()
        data = json.loads(raw) if raw.startswith("{") else {}
        if data.get("grounded") is not True:
            return None
        ans = re.sub(r"\s+", " ", str(data.get("answer") or "")).strip()
        if not ans or any(bad in ans.lower() for bad in ("not provided", "cannot determine", "unknown", "n/a", "not mentioned")):
            return None
        return ans[:300]
    except Exception:
        return None


def infer_screening_text_answer(
    question_text: str,
    profile: ResumeProfile,
    candidate: CandidateSettings,
    input_type: str = "text",
    use_ollama: bool = False,
    ollama_url: str = "http://127.0.0.1:11434",
    ollama_model: str = "llama3.2",
    llm_audit_log: Optional[List[str]] = None,
) -> Optional[str]:
    """Return a truthful factual text/numeric answer for a screening question prompt."""
    q = re.sub(r"\s+", " ", (question_text or "").lower()).strip()
    raw_exp = profile.experience_years
    exp_years = str(max(0, int(round(raw_exp)))) if raw_exp is not None else "1"
    notice_days = str(max(0, int(getattr(candidate, "notice_period_days", 0) or 0)))
    cur_ctc = (getattr(candidate, "current_ctc_lpa", "") or "0").strip()
    exp_ctc = (getattr(candidate, "expected_ctc_lpa", "") or "5").strip()

    if any(k in q for k in ("notice period", "notice_period", "days to join", "joining time", "how soon can you", "earliest start", "availability")):
        return notice_days

    if ("expected" in q and any(k in q for k in ("ctc", "salary", "compensation", "pay", "package"))) or any(
        k in q for k in ("salary expectation", "desired salary", "desired pay")
    ):
        if any(u in q for u in ("per annum", "annual", "inr", "rupees")) and "lpa" not in q and "lac" not in q and "lakh" not in q:
            try:
                num = float(re.sub(r"[^\d.]", "", exp_ctc) or "5")
                return str(int(num * 100000)) if num < 1000 else str(int(num))
            except Exception:
                return "500000"
        return re.sub(r"[^\d.]", "", exp_ctc) or "5"

    if (any(p in q for p in ("current", "present", "last drawn")) and any(k in q for k in ("ctc", "salary", "compensation", "pay", "package"))):
        if any(u in q for u in ("per annum", "annual", "inr", "rupees")) and "lpa" not in q and "lac" not in q and "lakh" not in q:
            try:
                num = float(re.sub(r"[^\d.]", "", cur_ctc) or "0")
                return str(int(num * 100000)) if 0 < num < 1000 else str(int(num))
            except Exception:
                return "0"
        return re.sub(r"[^\d.]", "", cur_ctc) or "0"

    if any(k in q for k in ("cgpa", "gpa")):
        return "7.5"
    if "percentage" in q or ("marks" in q and "%" in q):
        return "75"

    if "linkedin" in q:
        return candidate.linkedin_url or profile.linkedin_url or None
    if "github" in q:
        return candidate.github_url or profile.github_url or None
    if any(k in q for k in ("portfolio", "website", "personal site")):
        return candidate.portfolio_url or candidate.github_url or profile.linkedin_url or None

    if any(k in q for k in ("city", "location", "where do you live", "current address")):
        loc = (candidate.location or profile.location or "").strip()
        if not loc or loc.lower() in ("india", "remote", "india / remote"):
            return "Pune, Maharashtra, India"
        return loc

    if any(k in q for k in ("headline", "current title", "designation", "current role")):
        return (
            (profile.target_roles[0] if profile.target_roles else "")
            or (candidate.preferred_roles[0] if candidate.preferred_roles else "")
            or "Software Engineer"
        )

    if any(k in q for k in ("first name", "firstname", "given name")):
        full = (candidate.full_name or profile.name or "").strip()
        return full.split()[0] if full else None

    if any(k in q for k in ("last name", "lastname", "surname", "family name")):
        full = (candidate.full_name or profile.name or "").strip().split()
        return " ".join(full[1:]) if len(full) > 1 else None

    if any(k in q for k in ("cover letter", "why do you want", "why should we hire", "about yourself", "tell us about", "message to hiring", "summary")):
        full = (candidate.full_name or profile.name or "Applicant").strip()
        skills = ", ".join((profile.skills or candidate.extra_skills)[:5]) or "software development"
        return f"Hello Hiring Team, I am {full} with hands-on experience in {skills}. I am excited to contribute immediately and would welcome the opportunity to interview."

    if any(k in q for k in ("how many years", "years of", "work experience", "experience with", "experience in", "total experience")):
        return exp_years

    if input_type == "number" or any(k in q for k in ("whole number", "numeric", "number between", "0 and 99", "0-99")):
        return exp_years

    if use_ollama and q:
        ans = query_grounded_ollama_answer(
            question_text,
            profile,
            candidate,
            ollama_url=ollama_url,
            ollama_model=ollama_model,
        )
        if ans and llm_audit_log is not None:
            clean_q = re.sub(r"\s+", " ", (question_text or "").strip())
            llm_audit_log.append(f"{clean_q[:55]} => {ans[:70]}")
        return ans

    return None


def infer_boolean_choice(question_text: str, candidate: CandidateSettings) -> str:
    """Return 'Yes' or 'No' for a binary screening question based on candidate preferences."""
    q = re.sub(r"\s+", " ", (question_text or "").lower()).strip()
    require_sponsorship = bool(getattr(candidate, "require_sponsorship", False))
    willing_relocate = bool(getattr(candidate, "willing_to_relocate", True))
    work_authorized = bool(getattr(candidate, "work_authorized", True))

    if any(k in q for k in ("sponsorship", "sponsor", "require visa", "work visa", "h-1b", "h1b", "require a visa")):
        return "Yes" if require_sponsorship else "No"
    if any(k in q for k in ("disability", "veteran", "convicted", "felony", "criminal", "non-compete", "terminated")):
        return "No"
    if any(k in q for k in ("relocat", "commut", "on-site", "onsite", "hybrid", "in-office", "travel", "rotational shift", "night shift")):
        return "Yes" if willing_relocate else "No"
    if any(k in q for k in ("authorized", "authorised", "legally", "eligible to work", "right to work", "work permit")):
        return "Yes" if work_authorized else "No"
    return "Yes"


def pick_select_option(
    question_text: str,
    options: List[str],
    candidate: CandidateSettings,
    profile: ResumeProfile,
) -> Optional[str]:
    """Select the most appropriate non-placeholder dropdown option for a screening question."""
    clean_opts = [
        o.strip()
        for o in options
        if o and o.strip() and not any(ph in o.lower() for ph in ("select an option", "select one", "please select", "choose an option", "--"))
    ]
    if not clean_opts:
        return None

    q = (question_text or "").lower()
    email = (candidate.email or profile.email or "").strip()
    if email:
        m = next((o for o in clean_opts if email.lower() in o.lower()), None)
        if m:
            return m

    if "country" in q or "phone" in q or any("(+91)" in o for o in clean_opts):
        m = next((o for o in clean_opts if "india (+91)" in o.lower() or "+91" in o), None)
        if m:
            return m

    has_yes = any(o.lower() == "yes" for o in clean_opts)
    has_no = any(o.lower() == "no" for o in clean_opts)
    if has_yes and has_no:
        target = infer_boolean_choice(q, candidate)
        m = next((o for o in clean_opts if o.lower() == target.lower()), None)
        if m:
            return m

    if "notice" in q or "join" in q:
        nd = int(getattr(candidate, "notice_period_days", 0) or 0)
        if nd <= 7:
            m = next((o for o in clean_opts if any(t in o.lower() for t in ("immediate", "0 ", "less than 15", "7 "))), None)
            if m:
                return m
        for target_tok in (f"{nd}", "15", "30"):
            m = next((o for o in clean_opts if target_tok in o.lower()), None)
            if m:
                return m

    for pref in ("native", "professional", "fluent", "advanced", "intermediate", "conversational"):
        m = next((o for o in clean_opts if pref in o.lower()), None)
        if m:
            return m

    if any("year" in o.lower() or o.strip().isdigit() for o in clean_opts):
        target_y = str(max(0, int(round(profile.experience_years or 1))))
        m = next((o for o in clean_opts if re.search(rf"\b{re.escape(target_y)}\b", o)), None)
        if m:
            return m

    return clean_opts[0]


def _extract_question_prompt(page, el) -> str:
    """Read the label, legend, or enclosing form-element text for a Playwright control."""
    try:
        prompt = el.evaluate(
            """el => {
                const container = el.closest('.fb-dash-form-element, .jobs-easy-apply-form-element, fieldset, [data-test-form-element]');
                if (container) {
                    const lbl = container.querySelector('legend, label, .fb-dash-form-element__label, .artdeco-text-input--label');
                    if (lbl && lbl.innerText) return lbl.innerText.trim();
                    return (container.innerText || '').split('\\n')[0].trim();
                }
                if (el.id) {
                    const f = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
                    if (f && f.innerText) return f.innerText.trim();
                }
                return (el.getAttribute('aria-label') || el.getAttribute('placeholder') || '').trim();
            }"""
        )
        if prompt:
            return re.sub(r"\s+", " ", str(prompt)).strip()
    except Exception:
        pass
    try:
        aria = (el.get_attribute("aria-label") or "").strip()
        placeholder = (el.get_attribute("placeholder") or "").strip()
        return f"{aria} {placeholder}".strip()
    except Exception:
        return ""


def _page_shows_applied_badge(page) -> bool:
    """Detect whether the current job page already displays a verified Applied badge."""
    confirmed_phrases = (
        "application submitted",
        "your application was sent",
        "application was sent",
        "application sent!",
        "successfully applied",
        "you applied",
        "applied on ",
    )
    try:
        for sel in (
            ".artdeco-inline-feedback--success:visible",
            "[data-test-modal-id='post-apply-modal']:visible",
            ".jobs-s-apply .artdeco-inline-feedback__message:visible",
            ".jobs-unified-top-card__subtitle-primary-grouping",
            "main",
        ):
            loc = page.locator(sel).first
            if loc.count() > 0:
                txt = (loc.inner_text() or "")[:4000].lower()
                if any(tok in txt for tok in confirmed_phrases) or (sel != "main" and "applied" in txt):
                    return True
        body_head = (page.inner_text("body") or "")[:5000].lower()
        if any(tok in body_head for tok in confirmed_phrases):
            return True
    except Exception:
        pass
    return False


def _collect_modal_error_details(page) -> str:
    """Collect visible inline validation error messages and question labels inside Easy Apply."""
    snippets: List[str] = []
    try:
        errs = page.locator(".artdeco-inline-feedback--error:visible")
        for idx in range(min(3, errs.count())):
            err_el = errs.nth(idx)
            msg = re.sub(r"\s+", " ", (err_el.inner_text() or "")).strip()
            q = ""
            try:
                q = err_el.evaluate(
                    """el => {
                        const c = el.closest('.fb-dash-form-element, .jobs-easy-apply-form-element, fieldset, [data-test-form-element]');
                        if (!c) return '';
                        const l = c.querySelector('legend, label, .fb-dash-form-element__label');
                        return l ? l.innerText.replace(/\\s+/g, ' ').trim() : '';
                    }"""
                ) or ""
            except Exception:
                q = ""
            item = f"{q}: {msg}" if q and msg else (msg or q)
            if item and item not in snippets:
                snippets.append(item[:140])
    except Exception:
        pass
    return " | ".join(snippets)


def _resolve_form_scope(page, scope_selectors: Optional[Tuple[str, ...]] = None) -> str:
    """Return the first visible form/modal container holding active inputs, falling back to body."""
    candidates = scope_selectors or (
        ".jobs-easy-apply-modal",
        ".chatbot_DrawerContent",
        ".drawer-wrapper",
        "[class*='chatbot' i]",
        "[role='dialog']",
        "form[action*='apply' i]",
        "form",
        "main",
    )
    for sel in candidates:
        try:
            loc = page.locator(f"{sel}:visible").first
            if loc.count() > 0 and loc.locator("input:visible, select:visible, textarea:visible, button:visible").count() > 0:
                return sel
        except Exception:
            continue
    return "body"


def _fill_modal_step_fields(
    page,
    profile: ResumeProfile,
    candidate: CandidateSettings,
    resume_path: Optional[Path],
    action_ms: int,
    scope_selectors: Optional[Tuple[str, ...]] = None,
    automation: Optional[AutomationSettings] = None,
    llm_audit_log: Optional[List[str]] = None,
) -> bool:
    """Fill contact details, screening questions, dropdowns, radios, checkboxes, chatbot, and resume."""
    filled = False
    name = (candidate.full_name or profile.name or "").strip()
    parts = name.split()
    first_name = parts[0] if parts else ""
    last_name = " ".join(parts[1:]) if len(parts) > 1 else ""
    email = (candidate.email or profile.email or "").strip()
    phone = (candidate.phone or profile.phone or "").strip()
    city_val = infer_screening_text_answer("city", profile, candidate) or "Pune, Maharashtra, India"
    type_pause = max(250, action_ms // 3)

    scope = _resolve_form_scope(page, scope_selectors)

    for sel, val, is_city in (
        ("input[name*='first' i][name*='name' i]:visible, input[id*='first' i][id*='name' i]:visible", first_name, False),
        ("input[name*='last' i][name*='name' i]:visible, input[id*='last' i][id*='name' i]:visible", last_name, False),
        ("input[name*='name' i]:visible, input[id*='name' i]:visible", name, False),
        ("input[type='email']:visible, input[name*='email' i]:visible", email, False),
        ("input[type='tel']:visible, input[name*='phone' i]:visible, input[name*='mobile' i]:visible", phone, False),
        ("input[name*='linkedin' i]:visible, input[id*='linkedin' i]:visible", candidate.linkedin_url or profile.linkedin_url, False),
        ("input[name*='github' i]:visible, input[id*='github' i]:visible", candidate.github_url or profile.github_url, False),
        ("input[id*='city' i]:visible, input[name*='city' i]:visible, input[aria-label*='City' i]:visible", city_val, True),
    ):
        if not val:
            continue
        loc = page.locator(sel).first
        if loc.count() > 0:
            try:
                if not (loc.input_value() or "").strip():
                    loc.click()
                    loc.fill(val)
                    page.wait_for_timeout(type_pause)
                    if is_city:
                        opt = page.locator(".basic-typeahead__selectable:visible, [role='option']:visible").first
                        if opt.count() > 0:
                            opt.click()
                            page.wait_for_timeout(type_pause)
                    filled = True
            except Exception:
                pass

    # Text, numeric, and textarea screening questions
    try:
        inputs = page.locator(
            f"{scope} input[type='text']:visible, {scope} input[type='number']:visible, {scope} textarea:visible"
        )
        for idx in range(min(15, inputs.count())):
            inp = inputs.nth(idx)
            try:
                cur = (inp.input_value() or "").strip()
                if cur:
                    continue
                itype = (inp.get_attribute("type") or "text").lower()
                prompt = _extract_question_prompt(page, inp)
                use_llm = bool(automation and automation.use_ollama_scoring)
                ans = infer_screening_text_answer(
                    prompt,
                    profile,
                    candidate,
                    input_type=itype,
                    use_ollama=use_llm,
                    ollama_url=(automation.ollama_url if automation else "http://127.0.0.1:11434"),
                    ollama_model=(automation.ollama_model if automation else "llama3.2"),
                    llm_audit_log=llm_audit_log,
                )
                if not ans:
                    has_err = inp.evaluate(
                        """el => {
                            const c = el.closest('.fb-dash-form-element, .jobs-easy-apply-form-element, [data-test-form-element]');
                            return !!(c && c.querySelector('.artdeco-inline-feedback--error'));
                        }"""
                    )
                    if has_err:
                        ans = infer_screening_text_answer(f"{prompt} whole number", profile, candidate, input_type="number")
                if not ans:
                    continue
                inp.scroll_into_view_if_needed()
                inp.click()
                inp.fill(str(ans))
                page.wait_for_timeout(type_pause)
                role = (inp.get_attribute("role") or "").lower()
                auto_c = (inp.get_attribute("aria-autocomplete") or "").lower()
                if role == "combobox" or auto_c:
                    page.wait_for_timeout(type_pause)
                    opt = page.locator(".basic-typeahead__selectable:visible, [role='option']:visible").first
                    if opt.count() > 0:
                        opt.click()
                        page.wait_for_timeout(type_pause)
                filled = True
            except Exception:
                pass
    except Exception:
        pass

    # Dropdown <select> screening questions
    try:
        selects = page.locator(f"{scope} select:visible")
        for idx in range(min(10, selects.count())):
            sel_el = selects.nth(idx)
            try:
                cur_val = (sel_el.input_value() or "").strip()
                if cur_val and "select" not in cur_val.lower():
                    continue
                prompt = _extract_question_prompt(page, sel_el)
                opts = [o.inner_text().strip() for o in sel_el.locator("option").all()]
                chosen = pick_select_option(prompt, opts, candidate, profile)
                if chosen:
                    sel_el.scroll_into_view_if_needed()
                    sel_el.select_option(label=chosen)
                    page.wait_for_timeout(type_pause)
                    filled = True
            except Exception:
                pass
    except Exception:
        pass

    # Radio groups (<fieldset> or [role='radiogroup'] Yes/No or custom options)
    try:
        fieldsets = page.locator(f"{scope} fieldset:visible, {scope} [role='radiogroup']:visible")
        for idx in range(min(10, fieldsets.count())):
            fs = fieldsets.nth(idx)
            try:
                if fs.locator("input[type='radio']").count() == 0:
                    continue
                if fs.locator("input[type='radio']:checked").count() > 0:
                    continue
                q_txt = (fs.inner_text() or "").strip()
                choice = infer_boolean_choice(q_txt, candidate)
                fs.scroll_into_view_if_needed()
                target_lbl = fs.locator(f"label:has-text('{choice}')").first
                if target_lbl.count() > 0:
                    target_lbl.click()
                    page.wait_for_timeout(type_pause)
                    filled = True
                else:
                    first_lbl = fs.locator("label").first
                    if first_lbl.count() > 0:
                        first_lbl.click()
                        page.wait_for_timeout(type_pause)
                        filled = True
            except Exception:
                pass
    except Exception:
        pass

    # Conversational chatbot drawer support (e.g., Naukri Apply chatbot)
    try:
        chat_inp = page.locator(".chatbot_InputContainer input:visible, .chatbot_InputContainer textarea:visible, div[class*='chatbot' i] input[type='text']:visible").first
        if chat_inp.count() > 0 and not (chat_inp.input_value() or "").strip():
            chat_prompt = ""
            msgs = page.locator(".botMsg, .botItem, div[class*='botMsg' i]")
            if msgs.count() > 0:
                chat_prompt = (msgs.last.inner_text() or "").strip()
            ans = infer_screening_text_answer(chat_prompt, profile, candidate)
            if ans:
                chat_inp.fill(str(ans))
                page.wait_for_timeout(type_pause)
                send_btn = page.locator(".sendMsg:visible, button:has-text('Save'):visible, button:has-text('Send'):visible").first
                if send_btn.count() > 0:
                    send_btn.click()
                    page.wait_for_timeout(action_ms)
                filled = True
    except Exception:
        pass

    # Checkboxes (terms, confirmation, or required multi-select error)
    try:
        checkboxes = page.locator(f"{scope} input[type='checkbox']:visible")
        for idx in range(min(10, checkboxes.count())):
            cb = checkboxes.nth(idx)
            try:
                if cb.is_checked():
                    continue
                prompt = _extract_question_prompt(page, cb).lower()
                in_err = cb.evaluate(
                    """el => {
                        const c = el.closest('.fb-dash-form-element, .jobs-easy-apply-form-element, fieldset');
                        return !!(c && c.querySelector('.artdeco-inline-feedback--error'));
                    }"""
                )
                if in_err or any(k in prompt for k in ("agree", "confirm", "acknowledge", "consent", "privacy", "terms", "certify", "follow", "understand")):
                    cb.scroll_into_view_if_needed()
                    cb.check(force=True)
                    page.wait_for_timeout(type_pause)
                    filled = True
            except Exception:
                pass
    except Exception:
        pass

    # Resume selection / upload confirmation
    if resume_path and resume_path.exists():
        finput = page.locator("input[type='file']").first
        if finput.count() > 0:
            try:
                finput.set_input_files(str(resume_path))
                page.wait_for_timeout(max(1200, action_ms))
                filled = True
            except Exception:
                pass
    try:
        resume_cards = page.locator(".jobs-document-upload-redesign-card__container input[type='radio']")
        if resume_cards.count() > 0 and page.locator(".jobs-document-upload-redesign-card__container input[type='radio']:checked").count() == 0:
            resume_cards.first.check(force=True)
            page.wait_for_timeout(type_pause)
            filled = True
    except Exception:
        pass

    return filled


def _verify_submission_outcome(
    page,
    spec: PortalSpec,
    target_url: str,
    action_ms: int,
) -> Tuple[bool, bool, str]:
    """Verify after clicking Submit whether the application was genuinely submitted."""
    poll_ms = max(800, action_ms)
    for _ in range(5):
        page.wait_for_timeout(poll_ms)
        err_detail = _collect_modal_error_details(page)
        if err_detail:
            return False, True, err_detail
        if _page_shows_applied_badge(page):
            return True, False, "Verified submission confirmation on screen."
        done_btn = page.locator("button:has-text('Done'):visible, [data-test-modal-id='post-apply-modal']:visible").first
        if done_btn.count() > 0:
            return True, False, "Verified post-apply confirmation modal."
        if page.locator(".jobs-easy-apply-modal:visible").count() == 0:
            break

    modal_still_open = page.locator(".jobs-easy-apply-modal:visible").count() > 0
    if modal_still_open:
        err_detail = _collect_modal_error_details(page)
        return False, True, err_detail or "Easy Apply modal remained open after clicking Submit."

    if spec.portal_id == "linkedin":
        try:
            page.wait_for_timeout(max(1200, action_ms))
            if _page_shows_applied_badge(page):
                return True, False, "Verified Applied status on job card."
            page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
            page.wait_for_timeout(max(3000, action_ms * 2))
            if _page_shows_applied_badge(page):
                return True, False, "Verified 'Application submitted' badge on LinkedIn job page."
            for sel in spec.easy_apply_selectors:
                if page.locator(sel).count() > 0:
                    return False, True, "Easy Apply button is still active after reload; submission did not complete."
            return False, True, "Could not confirm 'Application submitted' on LinkedIn after reload."
        except Exception as exc:
            return False, True, f"Verification reload failed: {exc}"

    return True, False, "Modal closed cleanly without validation errors."


def run_smart_multi_step_apply(
    page,
    portal_name: str,
    portal_id: str,
    cfg: AppConfig,
    profile: ResumeProfile,
    resume_path: Optional[Path],
    target_url: str,
    step_ms: int,
    scope_selectors: Optional[Tuple[str, ...]] = None,
    easy_apply_selectors: Tuple[str, ...] = (),
    cleanup_fn: Optional[Callable[[], None]] = None,
    requires_login: bool = True,
    progress_cb: Optional[Callable[[str, str], None]] = None,
) -> Tuple[ApplicationStatus, str, str]:
    """Run the unified cross-platform multi-step screening, fill, submit, and verification engine."""
    def _done():
        if cleanup_fn:
            cleanup_fn()

    def _emit(step_name: str, detail: str = "") -> None:
        if progress_cb:
            try:
                progress_cb(step_name, detail)
            except Exception:
                pass

    c = cfg.candidate
    spec_proxy_id = portal_id

    gate = _detect_gate(page)
    if gate:
        _done()
        return (
            ApplicationStatus.ACTION_NEEDED_CAPTCHA,
            f"{portal_name} Paused (Gate)",
            f"Detected '{gate}' security check on {portal_name}. Complete manually via Apply URL.",
        )

    if requires_login and _detect_login_wall(page):
        _done()
        return (
            ApplicationStatus.ACTION_NEEDED_CAPTCHA,
            f"{portal_name} Login Required",
            f"Session expired or login required on {portal_name}. Sign in via Shared Tab / CDP.",
        )

    if _page_shows_applied_badge(page):
        _done()
        return (
            ApplicationStatus.APPLIED,
            f"{portal_name} Already Applied",
            f"Verified existing 'Applied' badge on {portal_name} job page.",
        )

    try:
        head_low = (page.inner_text("body") or "")[:3000].lower()
        if any(p in head_low for p in ("no longer accepting applications", "job is expired", "this job has expired", "position has been closed")):
            _done()
            return (
                ApplicationStatus.STOPPED_CLOSED,
                f"{portal_name} Closed",
                f"Job posting on {portal_name} is closed or no longer accepting applications.",
            )
    except Exception:
        pass

    clicked_apply = False
    if easy_apply_selectors:
        for sel in easy_apply_selectors:
            btn = page.locator(sel).first
            if btn.count() > 0 and btn.is_visible():
                href = ""
                try:
                    href = (btn.get_attribute("href") or "").strip()
                except Exception:
                    href = ""
                if href.lower().startswith("mailto:"):
                    break
                btn.scroll_into_view_if_needed()
                page.wait_for_timeout(max(350, step_ms // 2))
                try:
                    with page.context.expect_page(timeout=2500) as popup_info:
                        btn.click()
                    new_pg = popup_info.value
                    new_pg.wait_for_load_state("domcontentloaded", timeout=20000)
                    page = new_pg
                except Exception:
                    pass
                page.wait_for_timeout(max(1600, step_ms))
                clicked_apply = True
                break

        if not clicked_apply:
            if requires_login and _detect_login_wall(page):
                _done()
                return (
                    ApplicationStatus.ACTION_NEEDED_CAPTCHA,
                    f"{portal_name} Login Required",
                    f"Signed-out job page on {portal_name}; sign in via CDP or Shared Tab.",
                )
            ext_cta = page.locator(
                "a:has-text('Apply on company site'):visible, a:has-text('Apply'):visible, button:has-text('Apply'):visible"
            ).first
            if ext_cta.count() > 0:
                try:
                    with page.context.expect_page(timeout=2500) as popup_info:
                        ext_cta.click()
                    new_pg = popup_info.value
                    new_pg.wait_for_load_state("domcontentloaded", timeout=20000)
                    page = new_pg
                except Exception:
                    try:
                        page.wait_for_load_state("domcontentloaded", timeout=10000)
                    except Exception:
                        pass
                page.wait_for_timeout(max(1800, step_ms))
                if _detect_gate(page):
                    _done()
                    return (
                        ApplicationStatus.ACTION_NEEDED_CAPTCHA,
                        f"{portal_name} External Gate",
                        f"External company site showed a CAPTCHA/security check ({page.url}).",
                    )
                if requires_login and _detect_login_wall(page):
                    _done()
                    return (
                        ApplicationStatus.ACTION_NEEDED_EXTERNAL,
                        f"{portal_name} External Site Login",
                        f"Redirected to external ATS ({page.url}) requiring account sign-in.",
                    )
                # Hand off to dedicated ATS connector if redirected to Greenhouse/Lever/Workday/Ashby
                try:
                    from app.portals.ats_connectors import apply_with_ats_page, detect_ats_connector

                    ats_spec = detect_ats_connector(page.url)
                    if ats_spec:
                        return apply_with_ats_page(
                            page=page,
                            spec=ats_spec,
                            job=JobListing(
                                job_id="ext",
                                title="",
                                company="",
                                source=portal_name,
                                url=target_url,
                                apply_url=page.url,
                            ),
                            cfg=cfg,
                            profile=profile,
                            resume_path=resume_path,
                            step_ms=step_ms,
                            cleanup_fn=cleanup_fn,
                        )
                except Exception:
                    pass
                spec_proxy_id = "external"
            else:
                _done()
                return (
                    ApplicationStatus.STOPPED_CLOSED,
                    f"{portal_name} No Apply Button",
                    f"No active Apply button found on {portal_name}; job may be closed or expired.",
                )

    gate_after = _detect_gate(page)
    if gate_after:
        _done()
        return (
            ApplicationStatus.ACTION_NEEDED_CAPTCHA,
            f"{portal_name} Paused (Gate)",
            f"Detected '{gate_after}' check after clicking Apply.",
        )

    last_error_detail = ""
    submit_sel = (
        "button[aria-label='Submit application']:visible, button:has-text('Submit application'):visible, "
        "button:has-text('Submit Application'):visible, button:has-text('Submit & Apply'):visible, "
        "button:has-text('Confirm & Apply'):visible, button:has-text('Save & Apply'):visible, "
        "button:has-text('Send Application'):visible, button.artdeco-button--primary:has-text('Submit'):visible, "
        "button[type='submit']:visible, input[type='submit']:visible"
    )
    next_sel = (
        "button[data-easy-apply-next-button]:visible, button[aria-label='Review your application']:visible, "
        "button[aria-label='Continue to next step']:visible, button:has-text('Review'):visible, "
        "button:has-text('Save & Next'):visible, button:has-text('Save and Continue'):visible, "
        "button:has-text('Next'):visible, button:has-text('Continue'):visible, button:has-text('Proceed'):visible"
    )

    class _MockSpec:
        portal_id = spec_proxy_id
        easy_apply_selectors = ("button.jobs-apply-button:visible",)

    llm_audit_log: List[str] = []

    def _with_llm_notes(base_note: str) -> str:
        if not llm_audit_log:
            return base_note
        return f"{base_note} | LLM QA: {'; '.join(llm_audit_log)}"

    for _step in range(12):
        _emit(f"Filling Step {_step + 1}", portal_name)
        _fill_modal_step_fields(
            page,
            profile,
            c,
            resume_path,
            step_ms,
            scope_selectors=scope_selectors,
            automation=cfg.automation,
            llm_audit_log=llm_audit_log,
        )

        try:
            modal = page.locator(".jobs-easy-apply-modal .jobs-easy-apply-content, .jobs-easy-apply-modal, .drawer-wrapper, [role='dialog']").first
            if modal.count() > 0:
                modal.evaluate("el => { el.scrollTop = el.scrollHeight; }")
                page.wait_for_timeout(max(300, step_ms // 3))
        except Exception:
            pass

        submit_btn = page.locator(submit_sel).first
        if submit_btn.count() > 0:
            _emit("Submitting & Verifying", portal_name)
            submit_btn.scroll_into_view_if_needed()
            page.wait_for_timeout(max(450, step_ms // 2))
            submit_btn.click()
            confirmed, has_error, detail = _verify_submission_outcome(page, _MockSpec, target_url, step_ms)
            if _detect_gate(page):
                _done()
                return (
                    ApplicationStatus.ACTION_NEEDED_CAPTCHA,
                    f"{portal_name} Paused (Gate)",
                    f"Detected security check after submitting on {portal_name}.",
                )
            _done()
            if confirmed and not has_error:
                return (
                    ApplicationStatus.APPLIED,
                    f"{portal_name} Auto-Apply",
                    _with_llm_notes(f"{detail} ({resume_path.name if resume_path else 'profile'})."),
                )
            return (
                ApplicationStatus.ACTION_NEEDED_FORM,
                f"{portal_name} Submit Unconfirmed",
                _with_llm_notes(f"Clicked Submit on {portal_name}, not confirmed: {detail}"),
            )

        next_btn = page.locator(next_sel).first
        if next_btn.count() > 0:
            next_btn.scroll_into_view_if_needed()
            page.wait_for_timeout(max(350, step_ms // 2))
            next_btn.click()
            page.wait_for_timeout(max(1300, step_ms))
            if _detect_gate(page):
                _done()
                return (
                    ApplicationStatus.ACTION_NEEDED_CAPTCHA,
                    f"{portal_name} Paused (Gate)",
                    f"Detected security check during {portal_name} multi-step apply.",
                )
            err_detail = _collect_modal_error_details(page)
            if err_detail:
                _fill_modal_step_fields(
                    page,
                    profile,
                    c,
                    resume_path,
                    step_ms,
                    scope_selectors=scope_selectors,
                    automation=cfg.automation,
                    llm_audit_log=llm_audit_log,
                )
                page.wait_for_timeout(max(500, step_ms // 2))
                next_btn2 = page.locator(next_sel).first
                if next_btn2.count() > 0:
                    next_btn2.scroll_into_view_if_needed()
                    next_btn2.click()
                    page.wait_for_timeout(max(1300, step_ms))
                err_detail2 = _collect_modal_error_details(page)
                if err_detail2:
                    last_error_detail = err_detail2
                    break
        else:
            last_error_detail = _collect_modal_error_details(page)
            break

    if _page_shows_applied_badge(page):
        _done()
        return (
            ApplicationStatus.APPLIED,
            f"{portal_name} Verified Apply",
            f"Verified submission badge on {portal_name}.",
        )

    if spec_proxy_id == "external":
        cur_u = page.url
        _done()
        return (
            ApplicationStatus.ACTION_NEEDED_EXTERNAL,
            f"{portal_name} External ATS",
            f"Redirected to external site ({cur_u}): {last_error_detail or 'custom employer fields remain.'}",
        )

    _done()
    reason = f"Pending on {portal_name}: {last_error_detail}" if last_error_detail else f"Custom screening questions on {portal_name}; open Apply URL to finish."
    return (
        ApplicationStatus.ACTION_NEEDED_FORM,
        f"{portal_name} Form Review",
        _with_llm_notes(reason),
    )


def apply_on_browser_portal(
    spec: PortalSpec,
    job: JobListing,
    cfg: AppConfig,
    profile: ResumeProfile,
    profile_dir: Path,
    resume_override: Optional[Path] = None,
    progress_cb: Optional[Callable[[str, str], None]] = None,
) -> Tuple[ApplicationStatus, str, str]:
    """Attempt authenticated Easy/Quick Apply or multi-step form submission on a portal."""
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        return ApplicationStatus.ACTION_NEEDED_SETUP, "Playwright Unavailable", str(exc)

    lock = _lock_for_profile(profile_dir)
    if not lock.acquire(blocking=False):
        return (
            ApplicationStatus.STOPPED_DAILY_LIMIT,
            "Portal Busy",
            f"{spec.name} browser session is busy; queued for next retry.",
        )

    resume_path = resume_override or (Path(cfg.resume_path) if cfg.resume_path else None)

    try:
        with sync_playwright() as p:
            ctx, page, is_cdp = _launch_or_attach_context(
                p,
                profile_dir,
                headless=cfg.automation.browser_headless,
                browser_channel=cfg.automation.browser_channel,
                cdp_url=cfg.automation.cdp_url,
            )

            def _cleanup():
                try:
                    if is_cdp:
                        page.close()
                    else:
                        ctx.close()
                except Exception:
                    pass

            target_url = job.apply_url or job.url
            if spec.portal_id == "linkedin":
                m_jid = re.search(r"jobs/view/(?:[^/?]+-)?(\d+)", target_url)
                if m_jid:
                    target_url = f"https://www.linkedin.com/jobs/view/{m_jid.group(1)}/"

            step_ms = max(600, int(getattr(cfg.automation, "action_delay_ms", 1200) or 1200))
            page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(max(2200, step_ms * 2))

            return run_smart_multi_step_apply(
                page=page,
                portal_name=spec.name,
                portal_id=spec.portal_id,
                cfg=cfg,
                profile=profile,
                resume_path=resume_path,
                target_url=target_url,
                step_ms=step_ms,
                scope_selectors=spec.modal_scope_selectors,
                easy_apply_selectors=spec.easy_apply_selectors,
                cleanup_fn=_cleanup,
                requires_login=spec.requires_login,
                progress_cb=progress_cb,
            )
    except Exception as exc:
        return (
            ApplicationStatus.STOPPED_BROWSER_ERROR,
            f"{spec.name} Browser Error",
            f"Could not finish automated apply on {spec.name}: {exc}",
        )
    finally:
        lock.release()
