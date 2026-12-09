"""JD-aware LaTeX resume tailoring and PDF compilation engine."""

from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import List, Optional, Tuple

import httpx

from app.models import JobListing, ResumeProfile
from app.resume_parser import SKILL_CATALOG


DEFAULT_SAMPLE_LATEX = r"""\documentclass[letterpaper,11pt]{article}
\usepackage[margin=0.6in]{geometry}
\usepackage[hidelinks]{hyperref}
\begin{document}

\begin{center}
    {\LARGE \textbf{Gaurav Wagh}} \\
    Pune, Maharashtra $|$ +91 8208556012 $|$ \href{mailto:gauravwa9806@gmail.com}{gauravwa9806@gmail.com}
\end{center}

\section*{Summary}
Software Engineer targeting {{TARGET_ROLE}} roles, with internship experience building Spring Boot REST APIs, relational databases, and CI/CD pipelines.

\section*{Technical Skills}
\textbf{Core Match:} {{JD_KEYWORDS}} \\
\textbf{Backend \& Languages:} Java, SQL, JavaScript, Spring Boot, Spring Security, JWT, REST APIs \\
\textbf{Databases \& DevOps:} PostgreSQL, MySQL, Docker, CI/CD, Git, GitHub, Postman, React

\section*{Experience}
\textbf{Java Developer Intern} --- Stoical Technologies Pvt. Ltd. \hfill Jul 2025 -- Jan 2026 \\
\begin{itemize}
    \item Developed Spring Boot REST APIs and designed relational MySQL schemas.
    \item Configured CI/CD pipeline steps to automate builds and deployments.
\end{itemize}

\section*{Projects}
\textbf{Civic Infrastructure Tracking Platform} (Spring Boot, PostgreSQL, React, Firebase) \\
\begin{itemize}
    \item Built 12+ REST endpoints with Spring Data JPA and stateless Firebase JWT authorization.
\end{itemize}

\end{document}
"""


def escape_latex(text: str) -> str:
    """Escape special LaTeX characters in plain text."""
    replacements = [
        ("\\", r"\textbackslash{}"),
        ("&", r"\&"),
        ("%", r"\%"),
        ("$", r"\$"),
        ("#", r"\#"),
        ("_", r"\_"),
        ("{", r"\{"),
        ("}", r"\}"),
    ]
    out = text
    for old, new in replacements:
        out = out.replace(old, new)
    return out


def extract_jd_keywords(job: JobListing, matched_skills: List[str]) -> List[str]:
    """Return ordered list of JD-relevant keywords/skills."""
    combined = f"{job.title} {' '.join(job.tags)} {job.description}".lower()
    keywords: List[str] = list(dict.fromkeys(matched_skills))
    for skill in SKILL_CATALOG:
        pat = rf"(?<![a-z0-9_]){re.escape(skill.lower())}(?![a-z0-9_])"
        if re.search(pat, combined) and skill not in keywords:
            keywords.append(skill)
    return keywords[:12]


def _ollama_tailor_latex(
    latex_code: str,
    job: JobListing,
    keywords: List[str],
    ollama_url: str,
    ollama_model: str,
) -> Optional[str]:
    prompt = (
        "You are a resume editor. Modify ONLY the Summary and Technical Skills lines in this LaTeX resume "
        "to align truthfully with the target job description. Keep all LaTeX commands valid and keep "
        "\\begin{document} and \\end{document} intact. Return ONLY raw LaTeX.\n\n"
        f"Target Job: {job.title} at {job.company}\n"
        f"Key JD Skills: {', '.join(keywords[:10])}\n"
        f"JD Snippet: {job.description[:1200]}\n\n"
        f"LaTeX Resume:\n{latex_code}"
    )
    try:
        resp = httpx.post(
            f"{ollama_url.rstrip('/')}/api/generate",
            json={"model": ollama_model, "prompt": prompt, "stream": False},
            timeout=25.0,
        )
        resp.raise_for_status()
        out = (resp.json().get("response") or "").strip()
        if out.startswith("```"):
            out = re.sub(r"^```[a-zA-Z]*\n?", "", out)
            out = re.sub(r"\n?```$", "", out)
        if r"\begin{document}" in out and r"\end{document}" in out:
            return out
    except Exception:
        return None
    return None


def tailor_latex_to_jd(
    latex_code: str,
    job: JobListing,
    matched_skills: List[str],
    profile: Optional[ResumeProfile] = None,
    use_ollama: bool = False,
    ollama_url: str = "http://127.0.0.1:11434",
    ollama_model: str = "llama3.2",
) -> str:
    """Tailor a LaTeX resume template to match a specific Job Description."""
    keywords = extract_jd_keywords(job, matched_skills)
    kw_str = ", ".join(keywords[:8]) if keywords else "Backend & Full-Stack Engineering"
    role_escaped = escape_latex(job.title)
    company_escaped = escape_latex(job.company)
    kw_escaped = escape_latex(kw_str)
    matched_escaped = escape_latex(", ".join(matched_skills[:8]) or kw_str)

    tailored = latex_code

    # 1. Explicit placeholder substitution if present
    placeholders = {
        "{{TARGET_ROLE}}": role_escaped,
        "{{COMPANY}}": company_escaped,
        "{{JD_KEYWORDS}}": kw_escaped,
        "{{MATCHED_SKILLS}}": matched_escaped,
        "{{TAILORED_SUMMARY}}": (
            f"Candidate targeting {role_escaped} at {company_escaped} with core alignment in {kw_escaped}."
        ),
    }
    had_placeholders = any(k in tailored for k in placeholders)
    for key, val in placeholders.items():
        tailored = tailored.replace(key, val)

    if use_ollama:
        llm_out = _ollama_tailor_latex(tailored, job, keywords, ollama_url, ollama_model)
        if llm_out:
            return llm_out

    if had_placeholders:
        return tailored

    # 2. Automatic section-level tailoring for standard LaTeX resumes without placeholders
    summary_pattern = re.compile(
        r"(\\section\*?\{(?:Summary|Professional Summary|Profile|Objective)\}\s*)",
        re.IGNORECASE,
    )
    if summary_pattern.search(tailored):
        tailored = summary_pattern.sub(
            lambda m: (
                f"{m.group(1)}"
                f"\\textbf{{Target Focus ({role_escaped} -- {company_escaped}):}} "
                f"Aligned with {kw_escaped}.\\\\[2pt]\n"
            ),
            tailored,
            count=1,
        )

    skills_pattern = re.compile(
        r"(\\section\*?\{(?:Technical Skills|Skills|Core Competencies)\}\s*)",
        re.IGNORECASE,
    )
    if skills_pattern.search(tailored):
        tailored = skills_pattern.sub(
            lambda m: f"{m.group(1)}\\textbf{{JD Key Match:}} {kw_escaped}\\\\\n",
            tailored,
            count=1,
        )

    return tailored


def find_native_latex_compiler() -> Optional[Tuple[str, str]]:
    """Return (compiler_name, executable_path) if pdflatex/xelatex/tectonic is installed."""
    for name in ("tectonic", "pdflatex", "xelatex", "lualatex"):
        found = shutil.which(name)
        if found:
            return name, found
    return None


def _extract_braced_arg(text: str, pos: int) -> Tuple[str, int]:
    """Extract {...} argument starting at pos; handles nested braces."""
    if pos >= len(text) or text[pos] != "{":
        return "", pos
    depth = 0
    start = pos + 1
    i = pos
    while i < len(text):
        ch = text[i]
        if ch == "{" and (i == 0 or text[i - 1] != "\\"):
            depth += 1
        elif ch == "}" and (i == 0 or text[i - 1] != "\\"):
            depth -= 1
            if depth == 0:
                return text[start:i], i + 1
        i += 1
    return text[start:], len(text)


def _replace_macro(text: str, macro: str, replacer) -> str:
    """Replace `\\macro{arg1}{arg2}...` cleanly supporting nested braces."""
    pattern = re.compile(rf"\\{macro}\*?(?=\s*\{{)")
    out = []
    idx = 0
    for m in pattern.finditer(text):
        if m.start() < idx:
            continue
        out.append(text[idx:m.start()])
        cur = m.end()
        args = []
        while cur < len(text):
            ws = cur
            while ws < len(text) and text[ws] in " \t\r\n":
                ws += 1
            if ws < len(text) and text[ws] == "{":
                arg, nxt = _extract_braced_arg(text, ws)
                args.append(arg)
                cur = nxt
            else:
                break
        if args:
            out.append(replacer(args))
            idx = cur
        else:
            out.append(m.group(0))
            idx = m.end()
    out.append(text[idx:])
    return "".join(out)


def latex_to_html(latex_code: str) -> str:
    """Convert common LaTeX resume syntax into crisp ATS-ready HTML for PDF rendering."""
    body = latex_code
    if r"\begin{document}" in body:
        body = body.split(r"\begin{document}", 1)[1]
    if r"\end{document}" in body:
        body = body.split(r"\end{document}", 1)[0]

    # Remove comments and non-visual formatting commands
    body = re.sub(r"(?m)(?<!\\)%.*$", "", body)
    body = html.escape(body)

    # Restore escaped LaTeX symbols cleanly
    body = body.replace(r"\&amp;", "&amp;").replace(r"\&", "&amp;")
    body = body.replace(r"\%", "%").replace(r"\$", "$").replace(r"\#", "#").replace(r"\_", "_")
    body = body.replace("$|$", " | ").replace("---", "&mdash;").replace("--", "&ndash;")

    # Handle structured resume macros (e.g. Jake's Resume / Overleaf templates)
    body = _replace_macro(
        body,
        "resumeSubheading",
        lambda a: (
            f"<div class='row-between'><strong>{a[0] if len(a)>0 else ''}</strong><span>{a[1] if len(a)>1 else ''}</span></div>"
            f"<div class='row-between muted'><em>{a[2] if len(a)>2 else ''}</em><span>{a[3] if len(a)>3 else ''}</span></div>"
        ),
    )
    body = _replace_macro(
        body,
        "resumeProjectHeading",
        lambda a: f"<div class='row-between'><span>{a[0] if len(a)>0 else ''}</span><span>{a[1] if len(a)>1 else ''}</span></div>",
    )
    body = _replace_macro(body, "resumeItem", lambda a: f"<li>{a[0]}</li>")
    body = _replace_macro(body, "href", lambda a: f"<a href='{a[0]}'>{a[1] if len(a)>1 else a[0]}</a>")
    body = _replace_macro(body, "url", lambda a: f"<a href='{a[0]}'>{a[0]}</a>")
    body = _replace_macro(body, "section", lambda a: f"<h2>{a[0]}</h2>")
    body = _replace_macro(body, "subsection", lambda a: f"<h3>{a[0]}</h3>")
    body = _replace_macro(body, "textbf", lambda a: f"<strong>{a[0]}</strong>")
    body = _replace_macro(body, "textit", lambda a: f"<em>{a[0]}</em>")
    body = _replace_macro(body, "emph", lambda a: f"<em>{a[0]}</em>")
    body = _replace_macro(body, "underline", lambda a: f"<u>{a[0]}</u>")

    body = body.replace(r"\begin{center}", "<div class='center'>").replace(r"\end{center}", "</div>")
    body = body.replace(r"\begin{itemize}", "<ul>").replace(r"\end{itemize}", "</ul>")
    body = body.replace(r"\resumeSubHeadingListStart", "<div class='sublist'>").replace(r"\resumeSubHeadingListEnd", "</div>")
    body = body.replace(r"\resumeItemListStart", "<ul>").replace(r"\resumeItemListEnd", "</ul>")
    body = re.sub(r"\\item\b", "<li>", body)
    body = re.sub(r"\\hfill\s*([^\n<]+)", r"<span class='right'>\1</span>", body)
    body = re.sub(r"\\\\(?:\[[^\]]*\])?", "<br/>", body)
    body = re.sub(r"\\(?:Huge|LARGE|Large|large|small|footnotesize|scshape|raggedright|noindent|vspace\*?\{[^}]*\}|hspace\*?\{[^}]*\})", " ", body)
    body = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?", "", body)
    body = body.replace("{", "").replace("}", "")

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<style>
  @page {{ size: A4; margin: 12mm 14mm; }}
  body {{
    font-family: "Georgia", "Times New Roman", serif;
    color: #111827;
    font-size: 10.2pt;
    line-height: 1.38;
    margin: 0;
  }}
  .center {{ text-align: center; margin-bottom: 8px; }}
  .center strong {{ font-size: 16pt; letter-spacing: 0.02em; }}
  h2 {{
    font-size: 11pt;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    border-bottom: 1px solid #1f2937;
    margin: 10px 0 5px;
    padding-bottom: 2px;
  }}
  h3 {{ font-size: 10.3pt; margin: 6px 0 2px; }}
  ul {{ margin: 3px 0 6px 18px; padding: 0; }}
  li {{ margin-bottom: 2px; }}
  a {{ color: #1d4ed8; text-decoration: none; }}
  .row-between {{ display: flex; justify-content: space-between; gap: 10px; }}
  .right {{ float: right; color: #374151; }}
  .muted {{ color: #374151; font-size: 9.6pt; }}
</style>
</head>
<body>{body}</body>
</html>"""


def _render_latex_via_chromium_pdf(tex_code: str, output_pdf_path: Path) -> Path:
    from playwright.sync_api import sync_playwright

    html_doc = latex_to_html(tex_code)
    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content(html_doc, wait_until="load")
        page.pdf(
            path=str(output_pdf_path),
            format="A4",
            print_background=True,
            margin={"top": "10mm", "right": "12mm", "bottom": "10mm", "left": "12mm"},
        )
        browser.close()
    return output_pdf_path


def compile_latex_to_pdf(tex_code: str, output_pdf_path: Path) -> Tuple[Path, str]:
    """Compile LaTeX source to PDF using native TeX if available, else Chromium PDF renderer.

    Returns (pdf_path, engine_used).
    """
    output_pdf_path = Path(output_pdf_path)
    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)
    tex_file = output_pdf_path.with_suffix(".tex")
    tex_file.write_text(tex_code, encoding="utf-8")

    compiler = find_native_latex_compiler()
    if compiler:
        name, exe = compiler
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_tex = Path(tmpdir) / "resume.tex"
            tmp_tex.write_text(tex_code, encoding="utf-8")
            cmd = (
                [exe, str(tmp_tex)]
                if name == "tectonic"
                else [exe, "-interaction=nonstopmode", "-output-directory", tmpdir, str(tmp_tex)]
            )
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            built_pdf = Path(tmpdir) / "resume.pdf"
            if proc.returncode == 0 and built_pdf.exists():
                shutil.copy2(built_pdf, output_pdf_path)
                return output_pdf_path, f"native:{name}"

    _render_latex_via_chromium_pdf(tex_code, output_pdf_path)
    return output_pdf_path, "chromium-latex-pdf"


def tailor_and_compile_resume(
    latex_code: str,
    job: JobListing,
    matched_skills: List[str],
    output_pdf_path: Path,
    profile: Optional[ResumeProfile] = None,
    use_ollama: bool = False,
    ollama_url: str = "http://127.0.0.1:11434",
    ollama_model: str = "llama3.2",
) -> Tuple[Path, str, str]:
    """Modify LaTeX resume according to JD and compile to PDF.

    Returns (pdf_path, tailored_latex_code, engine_used).
    """
    tailored = tailor_latex_to_jd(
        latex_code=latex_code,
        job=job,
        matched_skills=matched_skills,
        profile=profile,
        use_ollama=use_ollama,
        ollama_url=ollama_url,
        ollama_model=ollama_model,
    )
    pdf_path, engine = compile_latex_to_pdf(tailored, output_pdf_path)
    return pdf_path, tailored, engine
