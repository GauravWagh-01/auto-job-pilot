# Module: `app/latex_resume.py`

## Purpose
Modifies a user's LaTeX (`.tex`) resume template to align with a target Job Description (JD) and compiles it to `.pdf` using a native TeX engine if installed or Playwright Chromium's HTML-to-PDF renderer as a zero-install fallback.

## Source Path
`app/latex_resume.py`

## Key Functions
- **`escape_latex(text: str) -> str`**: Escapes `\`, `&`, `%`, `$`, `#`, `_`, `{`, `}` before injecting JD text into `.tex`.
- **`extract_jd_keywords(job: JobListing, matched_skills: List[str]) -> List[str]`**: Combines `matched_skills` with `SKILL_CATALOG` hits from `job.title`, `job.tags`, and `job.description` (up to 12).
- **`tailor_latex_to_jd(latex_code, job, matched_skills, profile=None, use_ollama=False, ollama_url=..., ollama_model=...) -> str`**:
  1. Replaces explicit placeholders if present: `{{TARGET_ROLE}}`, `{{COMPANY}}`, `{{JD_KEYWORDS}}`, `{{MATCHED_SKILLS}}`, `{{TAILORED_SUMMARY}}`.
  2. If `use_ollama=True`, attempts `_ollama_tailor_latex()` (requires local Ollama and preserves `\begin{document}`..`\end{document}`). Falls back safely on error/timeout.
  3. If no placeholders were used, performs non-destructive regex injection into `\section*{Summary|Professional Summary|Profile|Objective}` and `\section*{Technical Skills|Skills|Core Competencies}`.
- **`find_native_latex_compiler() -> Optional[Tuple[str, str]]`**: Checks `shutil.which` in order: `tectonic`, `pdflatex`, `xelatex`, `lualatex`.
- **`latex_to_html(latex_code: str) -> str`**: Converts LaTeX commands (`\section`, `\subsection`, `\textbf`, `\textit`, `\emph`, `\underline`, `\href`, `\url`, `\item`, `\begin{itemize}`, `\resumeSubheading`, `\resumeProjectHeading`, `\resumeItem`, `\hfill`, `\\`) into styled A4 HTML.
- **`compile_latex_to_pdf(tex_code: str, output_pdf_path: Path) -> Tuple[Path, str]`**:
  - Writes `.tex` alongside `output_pdf_path`.
  - Runs native compiler in `tempfile.TemporaryDirectory()` if available (`native:<name>`).
  - Otherwise renders `latex_to_html()` via Playwright `page.pdf(format="A4")` (`chromium-latex-pdf`).
- **`tailor_and_compile_resume(...) -> Tuple[Path, str, str]`**: Runs `tailor_latex_to_jd()` then `compile_latex_to_pdf()`, returning `(pdf_path, tailored_tex, engine_used)`.

## Constants
- `DEFAULT_SAMPLE_LATEX`: Ready-to-edit starter LaTeX resume template loaded by `GET /api/profiles`.

## Dependencies
- `playwright.sync_api` (for Chromium PDF fallback), `httpx` (optional Ollama), `app.resume_parser.SKILL_CATALOG`.
