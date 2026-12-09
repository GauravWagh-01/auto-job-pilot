# Module: `app/static/index.html` & `app/static/logo.svg`

## Purpose
Zero-dependency, semantic, SEO-tagged, mobile-responsive single-page web UI for controlling Auto Job Pilot on `http://127.0.0.1:8765/`.

## Source Paths
- `app/static/index.html`
- `app/static/logo.svg`

## Architecture & Sections (9 Independent Hash-Routed Functional Views)
| Hash / Tab | Controls & Features |
|---|---|
| `#overview` | Command Overview: KPI cards, inline-SVG conversion funnel (`GET /api/analytics`) + per-portal/profile rates, clickable **Stop-Reason Category** cards, `Quick Setup Checklist`, recent applications, latest logs |
| `#engine` | Search & Auto-Apply Engine: active source pills, last cycle metrics (`fetched`, `matched`, `applied`, `action_needed`), quick execution toggles, live SSE pipeline event stream (`EventSource("/api/events")`), cycle errors |
| `#resumes` | Default resume upload + parsed skill chips, **Resume Folder** path scanner + `webkitdirectory` picker, Active/Paused Multi-Profile cards with 1-click Pause/Activate |
| `#latex` | Dedicated LaTeX Tailor & PDF Studio (`Load Sample LaTeX`, `Save Profile`, `Preview Tailored PDF`) |
| `#portals` | Search/filter bar, live CDP reachability banner (`#portals-cdp-banner`), honest `connection_state` badges (`Connected ✓`, `CDP Live ✓`, `Cookies Unverified`, `CDP Offline`, `Sign In Needed`), portal cards with `Login Via`, `Open Tab` (with offline-CDP warning), `Shared Tab`, per-portal **✓ Verify**, `Cookies`, **✓ Verify Sessions**, and `Add Custom Website` modal; auto-refreshes via SSE `portal_status` |
| `#stopped` | Dedicated **Stopped Applications by Reason Category** workspace: category filter cards, per-category **How to Fix** guidance & recommended action button, multi-select checkboxes + **Retry Selected** / **Dismiss Selected**, search filter, per-row `⚡ Retry`, `Open ↗`, and `✕` dismiss |
| `#tracker` | `#excel-sync-banner` workbook health + **🔄 Sync Excel** / `📂 Open Excel` / `⬇ .xlsx` / `⬇ CSV`, Status/Category/Source/Profile/Sort filters, local timezone timestamps, bulk checkboxes (`⚡ Retry Selected`, `🗑 Dismiss Selected`), row `✎ Notes` modal + `✕` remove button, and `⚡ Apply Pending` honoring active filters |
| `#settings` | Candidate profile, **Screening Question Auto-Answers** (Notice Period, Current/Expected CTC, LinkedIn/GitHub URLs, Work Auth, Relocate, Sponsorship), Gmail SMTP/IMAP, 24/7 schedule + pacing delays + Browser Engine/CDP + **Local Ollama Screening QA Fallback** |
| `#logs` | Live System Capabilities Health grid (`GET /api/system/capabilities`) + severity-filtered background activity log viewer updated live via SSE |

## Sidebar, Dynamic Navbar & UX Conventions
- Grouped collapsible sidebar (`Monitor`, `Prepare Resumes`, `Connect & Track`, `System`) + mobile slide-out drawer (`<= 980px`) with keyboard navigation (`ArrowUp`, `ArrowDown`, `Home`, `End`) and `aria-current="page"`.
- Dynamic top navbar with live `Cycle Running Live...` / `Idle` indicator driven by `EventSource("/api/events")` (with automatic HTTP polling fallback), Dark/Light theme toggle persisted in `localStorage` (`ajp_theme`), Quick Search input (`/` shortcut), and Auto-Apply pill toggle.
- Skeleton shimmer loaders and reusable SVG empty-state illustrations + CTAs across tabs.
- Uses semantic landmarks (`<aside>`, `<nav>`, `<header>`, `<main>`, `<section>`, `<article>`, `<footer>`), skip-to-content link, `for=`/`aria-label` attributes, `<meta>` + Open Graph + Twitter + JSON-LD `SoftwareApplication` tags.
- Always escape dynamic server strings with `esc()` before inserting into `innerHTML`.
