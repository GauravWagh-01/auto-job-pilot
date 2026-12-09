# Module: `app/email_tracker.py`

## Purpose
Polls the user's IMAP inbox to match employer replies to tracked applications, classify application outcomes, and flag overdue follow-ups.

## Source Path
`app/email_tracker.py`

## Classification Rules (`STATUS_RULES`)
Evaluated in priority order against lowercase `subject + "\n" + body`:
1. `Offer Received`: `"offer letter"`, `"pleased to offer"`, `"formal offer"`, `"job offer"`, `"compensation package"`
2. `Interview Scheduled`: `"schedule an interview"`, `"interview invitation"`, `"invite you to interview"`, `"zoom link"`, `"google meet"`, `"calendly"`, `"technical round"`, `"hr round"`, `"interview with"`
3. `Assessment / Test`: `"coding challenge"`, `"online assessment"`, `"technical assessment"`, `"hackerrank"`, `"codility"`, `"take-home assignment"`
4. `Rejected`: `"unfortunately"`, `"not moving forward"`, `"moved forward with other candidates"`, `"not selected"`, `"regret to inform"`, `"decided not to proceed"`, `"position has been filled"`
5. `Email Confirmed`: `"application received"`, `"thank you for applying"`, `"thanks for applying"`, `"received your application"`, `"application confirmation"`

## Public Functions
- **`classify_email_status(subject: str, body: str) -> Optional[str]`**
- **`match_email_to_record(sender: str, subject: str, body: str, records: List[ApplicationRecord]) -> Optional[ApplicationRecord]`**: Strips corporate suffixes (`inc`, `llc`, `ltd`, `pvt`, `corp`, `gmbh`, `technologies`, `labs`) and matches company name (`len >= 3`) or job title (`len >= 5`) against email metadata/body.
- **`sync_statuses_from_email(records, email_cfg) -> Tuple[List[ApplicationRecord], int, int, Optional[str]]`**:
  - Marks `Applied` / `Email Confirmed` records past `expected_result_date` as `Follow-up Due` even when IMAP is disabled.
  - When `imap_enabled=True`, connects via `imaplib.IMAP4_SSL`, scans up to the latest 100 emails since `imap_lookback_days`, skips records already in `FINAL_STATUSES` (`Offer Received`, `Rejected`), and updates changed records.
