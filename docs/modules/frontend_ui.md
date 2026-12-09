# Module: `app/static/index.html` & `app/static/logo.svg`

## Purpose
Zero-dependency, semantic, SEO-tagged, mobile-responsive single-page web UI for controlling Auto Job Pilot on `http://127.0.0.1:8765/`.

## Source Paths
- `app/static/index.html`
- `app/static/logo.svg`

## Architecture & Sections (9 Independent Hash-Routed Functional Views)
| Hash / Tab | Controls & Features |
|---|---|
| `#overview` | Command Overview: KPI cards, clickable **Stop-Reason Category** breakdown cards, `Quick Setup Checklist`, recent applications, latest logs |
| `#engine` | Search & Auto-Apply Engine: active source pills, last cycle metrics (`fetched`, `matched`, `applied`, `action_needed`), quick execution toggles, cycle errors |
| `#resumes` | Default resume upload + parsed skill chips, **Resume Folder** path scanner + `webkitdirectory` picker, Active/Paused Multi-Profile cards with 1-click Pause/Activate |
| `#latex` | Dedicated LaTeX Tailor & PDF Studio (`Load Sample LaTeX`, `Save Profile`, `Preview Tailored PDF`) |
| `#portals` | Search/filter bar, portal cards with `Login Via`, `Open Tab`, `Shared Tab`, `Cookies`, **✓ Verify Sessions**, and `Add Custom Website` modal |
| `#stopped` | Dedicated **Stopped Applications by Reason Category** workspace: category filter cards, **Retry Category**, search filter, per-row `⚡ Retry`, `Open ↗`, and `✕` dismiss |
| `#tracker` | Searchable applications table with Status + Stop Category filters, `Stop Category` badge column, `⚡ Apply Pending`, `📂 Open Excel`, `⬇ .xlsx` |
| `#settings` | Candidate profile, **Screening Question Auto-Answers** (Notice Period, Current/Expected CTC, LinkedIn/GitHub URLs, Work Auth, Relocate, Sponsorship), Gmail SMTP/IMAP, 24/7 schedule + pacing delays + Browser Engine/CDP |
| `#logs` | Live System Capabilities Health grid (`GET /api/system/capabilities`) + severity-filtered background activity log viewer |

## Sidebar, Dynamic Navbar & UX Conventions
- Grouped collapsible sidebar (`Monitor`, `Prepare Resumes`, `Connect & Track`, `System`) + mobile slide-out drawer (`<= 980px`).
- Dynamic top navbar with live pulsing `Cycle Running Live...` / `Idle` indicator, Quick Search input (`/` keyboard shortcut), Auto-Apply pill toggle, and adaptive polling (`3s` during active cycles, `18s` idle).
- Uses semantic landmarks (`<aside>`, `<nav>`, `<header>`, `<main>`, `<section>`, `<article>`, `<footer>`), skip-to-content link, `for=`/`aria-label` attributes, `<meta>` + Open Graph + Twitter + JSON-LD `SoftwareApplication` tags.
- Always escape dynamic server strings with `esc()` before inserting into `innerHTML`.
