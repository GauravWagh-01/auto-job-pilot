# Auto Job Pilot 24/7

An automated job-search, resume-matching, auto-apply, email-result-tracking, and Excel-reporting assistant that starts automatically with your Windows laptop.

## Features
- **Resume Parsing (`.pdf`, `.docx`, `.txt`)**: Automatically extracts skills, target roles, contact info, and experience.
- **Live Job Search**: Fetches remote/global roles from **Remotive**, **Arbeitnow**, and **RemoteOK** and scores every job against your resume.
- **Auto-Apply**:
  - **Email Auto-Apply (SMTP)**: Sends tailored applications with your resume attached when jobs accept email applications.
  - **Browser Form Apply (Playwright)**: Optional automated form filling; **never bypasses CAPTCHAs or login walls** — instead flags them as `Action Needed (CAPTCHA/Login)` with a direct link in Excel & the dashboard.
- **Excel Tracker (`data/tracker/job_applications.xlsx`)**: Auto-saves Job Title, Company, Match %, Applied Date/Time, Expected Result Date, Current Status, How Result Will Arrive, and Status Notes, plus a live `Summary` sheet.
- **Email Status Sync (IMAP)**: Scans your inbox for confirmation, assessment, interview, offer, or rejection replies and automatically updates the Excel tracker.
- **24/7 Windows Auto-Start**: Runs silently in the background as soon as Windows starts.

## Quick Start
1. Run `scripts\start_app.bat` (or install 24/7 startup with `powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1`).
2. Open `http://127.0.0.1:8765`.
3. Upload your resume, enter your Gmail + App Password (for SMTP auto-apply & IMAP result tracking), and click **Save Settings**.
4. Your Excel workbook is saved continuously at `data\tracker\job_applications.xlsx`.
