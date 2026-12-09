"""Declarative plugin registry for all supported job hunting websites."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional
from urllib.parse import quote_plus

from app.models import CustomPortalConfig, LoginMethod


@dataclass(frozen=True)
class PortalSpec:
    portal_id: str
    name: str
    kind: str  # "api" | "browser"
    requires_login: bool
    login_url: str
    search_url_template: str
    verify_url: str = ""
    auth_cookie_names: tuple[str, ...] = ()
    public_search: bool = False
    supported_login_methods: tuple[str, ...] = (
        LoginMethod.BROWSER_SESSION.value,
        LoginMethod.GOOGLE.value,
        LoginMethod.CREDENTIALS.value,
    )
    description: str = ""
    card_selectors: tuple[str, ...] = ()
    title_selectors: tuple[str, ...] = ()
    company_selectors: tuple[str, ...] = ()
    link_selectors: tuple[str, ...] = ()
    easy_apply_selectors: tuple[str, ...] = (
        "button:has-text('Easy Apply'):visible",
        "button:has-text('Quick Apply'):visible",
        "button:has-text('One-Click Apply'):visible",
        "button:has-text('Apply Now'):visible",
        "button:has-text('Apply now'):visible",
        "a:has-text('Apply Now'):visible",
        "a:has-text('Apply now'):visible",
        "button:has-text('Apply'):visible",
    )
    modal_scope_selectors: tuple[str, ...] = (
        ".jobs-easy-apply-modal",
        ".drawer-wrapper",
        ".chatbot_DrawerContent",
        "[role='dialog']",
        "form[action*='apply' i]",
        "form",
        "main",
    )
    google_sso_selectors: tuple[str, ...] = (
        "button:has-text('Google')",
        "a:has-text('Google')",
        "[data-testid*='google' i]",
    )
    linkedin_sso_selectors: tuple[str, ...] = (
        "button:has-text('LinkedIn')",
        "a:has-text('LinkedIn')",
    )
    username_selectors: tuple[str, ...] = (
        "input[type='email']",
        "input[name*='email' i]",
        "input[name*='user' i]",
        "input[id*='username' i]",
        "input[id*='email' i]",
    )
    password_selectors: tuple[str, ...] = (
        "input[type='password']",
        "input[name*='pass' i]",
    )

    def build_search_url(self, query: str, location: str = "") -> str:
        q = query.strip() or "software developer"
        slug = "-".join(q.lower().split())
        loc = location.strip() or "India"
        loc_slug = "-".join(loc.lower().replace(",", " ").split())
        return self.search_url_template.format(
            query=quote_plus(q),
            query_slug=slug,
            location=quote_plus(loc),
            location_slug=loc_slug,
        )


PORTAL_REGISTRY: Dict[str, PortalSpec] = {
    "remotive": PortalSpec(
        portal_id="remotive",
        name="Remotive",
        kind="api",
        requires_login=False,
        login_url="https://remotive.com",
        search_url_template="https://remotive.com/api/remote-jobs?search={query}",
        supported_login_methods=(LoginMethod.NONE.value,),
        description="Free public remote tech jobs API (no login needed).",
    ),
    "arbeitnow": PortalSpec(
        portal_id="arbeitnow",
        name="Arbeitnow",
        kind="api",
        requires_login=False,
        login_url="https://www.arbeitnow.com",
        search_url_template="https://www.arbeitnow.com/api/job-board-api",
        supported_login_methods=(LoginMethod.NONE.value,),
        description="Free public global & remote jobs API (no login needed).",
    ),
    "remoteok": PortalSpec(
        portal_id="remoteok",
        name="RemoteOK",
        kind="api",
        requires_login=False,
        login_url="https://remoteok.com",
        search_url_template="https://remoteok.com/api",
        supported_login_methods=(LoginMethod.NONE.value,),
        description="Free public remote jobs feed (no login needed).",
    ),
    "himalayas": PortalSpec(
        portal_id="himalayas",
        name="Himalayas (India & Global)",
        kind="api",
        requires_login=False,
        login_url="https://himalayas.app/jobs",
        search_url_template="https://himalayas.app/jobs/api?limit=50",
        supported_login_methods=(LoginMethod.NONE.value,),
        description="Free public API with India & Worldwide remote tech jobs (no login needed).",
    ),
    "jobicy": PortalSpec(
        portal_id="jobicy",
        name="Jobicy (APAC / India)",
        kind="api",
        requires_login=False,
        login_url="https://jobicy.com",
        search_url_template="https://jobicy.com/api/v2/remote-jobs?count=50&geo=apac",
        supported_login_methods=(LoginMethod.NONE.value,),
        description="Free public APAC & India remote jobs API (no login needed).",
    ),
    "naukri": PortalSpec(
        portal_id="naukri",
        name="Naukri.com",
        kind="browser",
        requires_login=True,
        public_search=True,
        login_url="https://www.naukri.com/nlogin/login",
        search_url_template="https://www.naukri.com/{query_slug}-jobs-in-{location_slug}",
        verify_url="https://www.naukri.com/mnjuser/homepage",
        auth_cookie_names=("nauk_at", "NKWAP"),
        description="India's #1 job portal — supports Google, Email/Password, or OTP browser session.",
        card_selectors=("div.srp-jobtuple-wrapper", "article.jobTuple", "div.cust-job-tuple"),
        title_selectors=("a.title", "a[title]"),
        company_selectors=("a.comp-name", "span.comp-name", ".subTitle"),
        link_selectors=("a.title", "a[href*='naukri.com/job-listings']"),
        easy_apply_selectors=(
            "button#apply-button:visible",
            "button.apply-button:visible",
            "button:has-text('Apply on Naukri'):visible",
            "button:has-text('Apply'):visible",
            "a#apply-button:visible",
        ),
        modal_scope_selectors=(
            ".chatbot_DrawerContent",
            ".drawer-wrapper",
            "[class*='chatbot' i]",
            "[role='dialog']",
            "form",
            "main",
        ),
    ),
    "linkedin": PortalSpec(
        portal_id="linkedin",
        name="LinkedIn Jobs",
        kind="browser",
        requires_login=True,
        login_url="https://www.linkedin.com/login",
        search_url_template="https://www.linkedin.com/jobs/search/?keywords={query}&location={location}&f_AL=true",
        verify_url="https://www.linkedin.com/feed/",
        auth_cookie_names=("li_at",),
        description="LinkedIn Jobs & Easy Apply — supports Google, Email/Password, and 2FA session.",
        card_selectors=("li.scaffold-layout__list-item", "li.jobs-search-results__list-item", "div.job-card-container", "div.base-card"),
        title_selectors=("a.job-card-container__link", "a.job-card-list__title", "h3.base-search-card__title", "a[href*='/jobs/view/']"),
        company_selectors=("div.artdeco-entity-lockup__subtitle", "span.job-card-container__primary-description", "h4.base-search-card__subtitle"),
        link_selectors=("a.job-card-container__link", "a.job-card-list__title", "a.base-card__full-link", "a[href*='/jobs/view/']"),
        easy_apply_selectors=(
            "button.jobs-apply-button:visible",
            "button[aria-label*='Easy Apply' i]:visible",
            "button:has-text('Easy Apply'):visible",
        ),
    ),
    "indeed": PortalSpec(
        portal_id="indeed",
        name="Indeed",
        kind="browser",
        requires_login=True,
        public_search=True,
        login_url="https://secure.indeed.com/auth",
        search_url_template="https://in.indeed.com/jobs?q={query}&l={location}",
        verify_url="https://in.indeed.com/",
        auth_cookie_names=("SHOE", "PPID", "SID"),
        description="Indeed India / Global — supports Google or Email login via browser session.",
        card_selectors=("div.job_seen_beacon", "td.resultContent", "div.cardOutline"),
        title_selectors=("h2.jobTitle a", "a.jcs-JobTitle", "h2.jobTitle span"),
        company_selectors=("span[data-testid='company-name']", "span.companyName"),
        link_selectors=("h2.jobTitle a", "a.jcs-JobTitle"),
        easy_apply_selectors=(
            "button#indeedApplyButton:visible",
            "button[data-testid='indeedApplyButton']:visible",
            "button:has-text('Apply now'):visible",
            "a:has-text('Apply now'):visible",
            "span:has-text('Easily apply'):visible",
        ),
    ),
    "internshala": PortalSpec(
        portal_id="internshala",
        name="Internshala",
        kind="browser",
        requires_login=True,
        public_search=True,
        login_url="https://internshala.com/login/user",
        search_url_template="https://internshala.com/jobs/{query_slug}-jobs/",
        verify_url="https://internshala.com/student/dashboard",
        auth_cookie_names=("PHPSESSID", "l_t"),
        description="Fresher jobs & internships in India — supports Google or Email/Password login.",
        card_selectors=("div.individual_internship", "div.internship_meta"),
        title_selectors=("h3.job-internship-name a", "a.view_detail_button", ".profile h3"),
        company_selectors=("p.company-name", ".company_name"),
        link_selectors=("h3.job-internship-name a", "a.view_detail_button"),
        easy_apply_selectors=(
            "button#easy_apply_button:visible",
            "button:has-text('Apply now'):visible",
            "a:has-text('Apply now'):visible",
        ),
    ),
    "wellfound": PortalSpec(
        portal_id="wellfound",
        name="Wellfound (AngelList)",
        kind="browser",
        requires_login=True,
        login_url="https://wellfound.com/login",
        search_url_template="https://wellfound.com/jobs?q={query}",
        description="Startup jobs globally — supports Google or Email login via browser session.",
        card_selectors=("div[data-test='StartupResult']", "div.styles_component__Wb41N"),
        title_selectors=("a[data-test='job-title']", "a[href*='/jobs/']"),
        company_selectors=("h2", "a[href*='/company/']"),
        link_selectors=("a[data-test='job-title']", "a[href*='/jobs/']"),
        easy_apply_selectors=("button:has-text('Apply'):visible", "a:has-text('Apply'):visible"),
    ),
    "foundit": PortalSpec(
        portal_id="foundit",
        name="Foundit (Monster India)",
        kind="browser",
        requires_login=True,
        public_search=True,
        login_url="https://www.foundit.in/rio/login",
        search_url_template="https://www.foundit.in/srp/results?query={query}",
        description="Foundit India — supports Google, Email/Password, or OTP browser login.",
        card_selectors=("div.cardContainer", "div.srpResultCardContainer"),
        title_selectors=("div.jobTitle", "a[href*='/job/']"),
        company_selectors=("div.companyName", "span.companyName"),
        link_selectors=("a[href*='/job/']", "div.jobTitle a"),
        easy_apply_selectors=("button:has-text('Apply'):visible", "a:has-text('Apply'):visible", "button[class*='apply' i]:visible"),
    ),
    "glassdoor": PortalSpec(
        portal_id="glassdoor",
        name="Glassdoor",
        kind="browser",
        requires_login=True,
        login_url="https://www.glassdoor.com/profile/login_input.htm",
        search_url_template="https://www.glassdoor.co.in/Job/jobs.htm?sc.keyword={query}",
        description="Glassdoor Jobs — supports Google or Email/Password login via browser session.",
        card_selectors=("li[data-test='jobListing']", "li.react-job-listing"),
        title_selectors=("a[data-test='job-title']", "a.job-title"),
        company_selectors=("span.EmployerProfile_compactEmployerName__LE242", "div[data-test='employer-name']"),
        link_selectors=("a[data-test='job-title']", "a.job-title"),
        easy_apply_selectors=(
            "button[data-test='easyApply']:visible",
            "button:has-text('Easy Apply'):visible",
            "button:has-text('Apply'):visible",
        ),
    ),
    "cutshort": PortalSpec(
        portal_id="cutshort",
        name="Cutshort",
        kind="browser",
        requires_login=True,
        public_search=True,
        login_url="https://cutshort.io/",
        search_url_template="https://cutshort.io/jobs/{query_slug}-jobs",
        supported_login_methods=(
            LoginMethod.BROWSER_SESSION.value,
            LoginMethod.GOOGLE.value,
            LoginMethod.LINKEDIN.value,
            LoginMethod.CREDENTIALS.value,
        ),
        description="Indian tech & startup hiring — supports Google, LinkedIn, or Email login.",
        card_selectors=("div[class*='job-card' i]", "a[href*='/job/']"),
        title_selectors=("h2", "h3", "a[href*='/job/']"),
        company_selectors=("div[class*='company' i]", "span[class*='company' i]"),
        link_selectors=("a[href*='/job/']",),
        easy_apply_selectors=("button:has-text('Apply'):visible", "button:has-text('Interested'):visible", "a:has-text('Apply'):visible"),
    ),
    "instahyre": PortalSpec(
        portal_id="instahyre",
        name="Instahyre",
        kind="browser",
        requires_login=True,
        login_url="https://www.instahyre.com/login/",
        search_url_template="https://www.instahyre.com/search-jobs/?job_functions={query}",
        verify_url="https://www.instahyre.com/candidate/opportunities/",
        auth_cookie_names=("sessionid",),
        supported_login_methods=(
            LoginMethod.BROWSER_SESSION.value,
            LoginMethod.GOOGLE.value,
            LoginMethod.LINKEDIN.value,
            LoginMethod.CREDENTIALS.value,
        ),
        description="Curated tech jobs in India — supports Google, LinkedIn, or Email login.",
        card_selectors=("div.employer-block", "div.job-card"),
        title_selectors=("div.employer-job-name", "a[href*='/job-']"),
        company_selectors=("div.company-name",),
        link_selectors=("a[href*='/job-']", "a.btn-apply"),
        easy_apply_selectors=("button:has-text('Apply'):visible", "a.btn-apply:visible", "button.btn-apply:visible"),
    ),
    "unstop": PortalSpec(
        portal_id="unstop",
        name="Unstop",
        kind="browser",
        requires_login=True,
        public_search=True,
        login_url="https://unstop.com/auth/login",
        search_url_template="https://unstop.com/jobs?search={query}",
        supported_login_methods=(
            LoginMethod.BROWSER_SESSION.value,
            LoginMethod.GOOGLE.value,
            LoginMethod.LINKEDIN.value,
            LoginMethod.CREDENTIALS.value,
        ),
        description="Fresher jobs, hackathons & off-campus drives — supports Google/LinkedIn/Email.",
        card_selectors=("app-opportunity-card", "div.single_profile", "a[href*='/jobs/']"),
        title_selectors=("h2", "h3", ".opp-title"),
        company_selectors=("p", ".org-name"),
        link_selectors=("a[href*='/jobs/']",),
        easy_apply_selectors=("button:has-text('Apply'):visible", "a:has-text('Apply'):visible", "button:has-text('Register'):visible"),
    ),
}


def spec_from_custom(cp: CustomPortalConfig) -> PortalSpec:
    return PortalSpec(
        portal_id=cp.portal_id,
        name=cp.name,
        kind="browser",
        requires_login=bool(cp.login_url),
        login_url=cp.login_url,
        search_url_template=cp.search_url_template,
        description="Custom user-added job portal plugin.",
        card_selectors=("article", "div[class*='job' i]", "li[class*='job' i]"),
        title_selectors=("h2 a", "h3 a", "a[href*='job' i]", "h2", "h3"),
        company_selectors=("span[class*='company' i]", "div[class*='company' i]", "p"),
        link_selectors=("h2 a", "h3 a", "a[href*='job' i]", "a"),
    )


def get_portal_spec(portal_id: str, custom_portals: Optional[List[CustomPortalConfig]] = None) -> Optional[PortalSpec]:
    if portal_id in PORTAL_REGISTRY:
        return PORTAL_REGISTRY[portal_id]
    for cp in custom_portals or []:
        if cp.portal_id == portal_id:
            return spec_from_custom(cp)
    return None


def list_all_portal_specs(custom_portals: Optional[List[CustomPortalConfig]] = None) -> List[PortalSpec]:
    specs = list(PORTAL_REGISTRY.values())
    for cp in custom_portals or []:
        specs.append(spec_from_custom(cp))
    return specs
