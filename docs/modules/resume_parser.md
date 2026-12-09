# Module: `app/resume_parser.py`

## Purpose
Extracts plain text from uploaded or folder-scanned resumes (`.pdf`, `.docx`, `.txt`, `.md`, `.rtf`, `.tex`) and parses structured candidate metadata (`ResumeProfile`).

## Source Path
`app/resume_parser.py`

## Catalogs & Regex Extractors
- **`SKILL_CATALOG`**: Curated list covering languages/frameworks (`Python`, `Java`, `Spring Boot`, `React`, `FastAPI`, etc.), databases/data (`PostgreSQL`, `MySQL`, `Power BI`, `Pandas`, etc.), cloud/DevOps (`Docker`, `Kubernetes`, `AWS`, `CI/CD`, etc.), QA, and business/design/marketing skills.
- **`ROLE_CATALOG`**: Curated job titles (`Software Engineer`, `Java Developer`, `Backend Developer`, `Data Analyst`, etc.).
- Regexes: `EMAIL_RE`, `PHONE_RE`, `LINKEDIN_RE`, `GITHUB_RE`, `EXP_RE` (matches e.g. `4+ years of experience`, capped at `<= 40`).

## Public Functions
- **`extract_text_from_file(file_path: Path) -> str`**
  - `.pdf`: reads all pages via `pypdf.PdfReader`.
  - `.docx`: extracts paragraphs and table cell text via `python-docx`.
  - `.txt`, `.md`, `.rtf`: UTF-8 read (`errors="ignore"`).
  - `.tex`: reads source and passes through `strip_latex_to_text()`.
- **`strip_latex_to_text(latex: str) -> str`**
  - Extracts document body (`\begin{document}`..`\end{document}`), strips `%` comments, unwraps `\href{url}{label}` and macros, removes braces.
- **`parse_resume_text(text: str, filename: str = "resume.txt", is_latex: bool = False) -> ResumeProfile`**
  - Extracts `email`, `phone` (10–13 digits), `linkedin_url`, `github_url`, matched `skills` (word-boundary regex `_skill_pattern`), `target_roles` (with skill-based fallback if no explicit role phrase appears), `experience_years`, guessed `name` (`_guess_name`), and `summary` (first 400 chars).
- **`parse_resume(file_path: Path) -> ResumeProfile`**
  - Calls `extract_text_from_file()` + `parse_resume_text()`.

## Edge Cases & Extension
- Add new skills/roles directly to `SKILL_CATALOG` / `ROLE_CATALOG`. `_skill_pattern()` uses `(?<![A-Za-z0-9_])...(?![A-Za-z0-9_])` so `C++`, `C#`, and `Node.js` match safely without matching substrings like `go` inside `good`.
