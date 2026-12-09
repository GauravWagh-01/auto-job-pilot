# Module: `app/portals/registry.py`

## Purpose
Declarative registry of all supported job websites (public APIs + browser portals) and builder for user-added custom websites.

## Source Path
`app/portals/registry.py` (exported via `app/portals/__init__.py`)

## `PortalSpec` Dataclass
Defines metadata and CSS/Playwright selectors for each portal:
- Identity & URLs: `portal_id`, `name`, `kind` (`"api" | "browser"`), `requires_login`, `public_search` (allows unauthenticated search when `True`), `login_url`, `search_url_template`, `supported_login_methods`, `description`.
- Selectors: `card_selectors`, `title_selectors`, `company_selectors`, `link_selectors`, `easy_apply_selectors`, `google_sso_selectors`, `linkedin_sso_selectors`, `username_selectors`, `password_selectors`.
- **`build_search_url(query, location="") -> str`**: Formats `{query}`, `{query_slug}`, `{location}`, `{location_slug}` into `search_url_template`.

## Built-in Portals in `PORTAL_REGISTRY`
- **Public APIs (`kind="api"`):** `remotive`, `arbeitnow`, `remoteok`, `himalayas`, `jobicy`
- **Browser Portals (`kind="browser"`):**
  - `public_search=True`: `naukri`, `indeed`, `internshala`, `foundit`, `cutshort`, `unstop`
  - `public_search=False` (login required to search): `linkedin`, `wellfound`, `glassdoor`, `instahyre`

## Helper Functions
- **`spec_from_custom(cp: CustomPortalConfig) -> PortalSpec`**
- **`get_portal_spec(portal_id: str, custom_portals=None) -> Optional[PortalSpec]`**
- **`list_all_portal_specs(custom_portals=None) -> List[PortalSpec]`**

## How to Add a New Portal Plugin
1. Add a `PortalSpec(...)` entry to `PORTAL_REGISTRY`.
2. Add its default `PortalAccountConfig` to `default_portal_configs()` in `app/config.py`.
3. If `kind="api"`, add its fetcher to `api_fetchers` in `app/job_searchers.py`; if `kind="browser"`, `browser_portal.py` handles it automatically via its selectors.
