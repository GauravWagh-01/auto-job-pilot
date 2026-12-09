"""Resume parser for PDF, DOCX, and TXT resumes."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from docx import Document
from pypdf import PdfReader

from app.models import ResumeProfile


SKILL_CATALOG: List[str] = [
    # Languages & Frameworks
    "Python", "Java", "JavaScript", "TypeScript", "C++", "C#", "Go", "Rust", "PHP", "Ruby", "Swift", "Kotlin",
    "FastAPI", "Django", "Flask", "React", "Next.js", "Angular", "Vue.js", "Node.js", "Express", "Spring Boot",
    "ASP.NET", "Laravel", "HTML", "CSS", "Tailwind CSS", "Bootstrap", "GraphQL", "REST API", "gRPC",
    # Data, AI & Analytics
    "SQL", "PostgreSQL", "MySQL", "MongoDB", "Redis", "SQLite", "Oracle", "Snowflake", "BigQuery",
    "Pandas", "NumPy", "Scikit-learn", "TensorFlow", "PyTorch", "LangChain", "Machine Learning", "Deep Learning",
    "NLP", "LLM", "Generative AI", "Data Analysis", "Power BI", "Tableau", "Excel", "Advanced Excel", "ETL", "Spark",
    # Cloud & DevOps
    "AWS", "Azure", "GCP", "Google Cloud", "Docker", "Kubernetes", "Terraform", "CI/CD", "GitHub Actions",
    "Jenkins", "Linux", "Git", "Nginx", "Microservices", "Serverless",
    # QA, Automation & Tools
    "Playwright", "Selenium", "Cypress", "Pytest", "Jest", "Postman", "Jira", "Agile", "Scrum",
    # Business, Design, Marketing & Finance
    "Figma", "UI/UX", "Adobe XD", "Photoshop", "Illustrator", "Canva", "Product Management", "Project Management",
    "Digital Marketing", "SEO", "SEM", "Google Analytics", "Content Writing", "Copywriting", "Social Media",
    "Sales", "CRM", "Salesforce", "HubSpot", "Business Analysis", "Financial Modeling", "Accounting", "Tally",
    "Customer Support", "Operations", "Recruiting", "HR",
]

ROLE_CATALOG: List[str] = [
    "Software Engineer", "Software Developer", "Backend Developer", "Frontend Developer", "Full Stack Developer",
    "Python Developer", "Java Developer", "Node.js Developer", "React Developer", "Web Developer",
    "Mobile Developer", "Android Developer", "iOS Developer", "DevOps Engineer", "Cloud Engineer",
    "Site Reliability Engineer", "Data Analyst", "Data Scientist", "Data Engineer", "Machine Learning Engineer",
    "AI Engineer", "QA Engineer", "Automation Engineer", "Test Engineer", "Product Manager", "Project Manager",
    "Business Analyst", "UI/UX Designer", "Product Designer", "Graphic Designer", "Digital Marketing Specialist",
    "SEO Specialist", "Content Writer", "Technical Writer", "Customer Support Specialist", "Operations Manager",
    "HR Specialist", "Recruiter", "Accountant", "Financial Analyst",
]

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3,5}\)?[\s.-]?)?\d{3,5}[\s.-]?\d{4,5}")
LINKEDIN_RE = re.compile(r"https?://(?:www\.)?linkedin\.com/in/[A-Za-z0-9_-]+/?", re.I)
GITHUB_RE = re.compile(r"https?://(?:www\.)?github\.com/[A-Za-z0-9_-]+/?", re.I)
EXP_RE = re.compile(r"(\d+(?:\.\d+)?)\+?\s*(?:years?|yrs?)\s*(?:of)?\s*(?:experience|exp)?", re.I)


def extract_text_from_file(file_path: Path) -> str:
    """Extract plain text from PDF, DOCX, or TXT/MD resume files."""
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Resume file not found: {path}")

    suffix = path.suffix.lower()
    if suffix == ".pdf":
        reader = PdfReader(str(path))
        pages = [page.extract_text() or "" for page in reader.pages]
        return "\n".join(pages).strip()
    if suffix == ".docx":
        doc = Document(str(path))
        parts = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                row_txt = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                if row_txt:
                    parts.append(row_txt)
        return "\n".join(parts).strip()
    if suffix in (".txt", ".md", ".rtf", ".tex"):
        raw = path.read_text(encoding="utf-8", errors="ignore").strip()
        return strip_latex_to_text(raw) if suffix == ".tex" else raw

    raise ValueError(f"Unsupported resume format: {suffix}. Use PDF, DOCX, TXT, or TEX.")


def strip_latex_to_text(latex: str) -> str:
    """Extract readable text from LaTeX source for skill/role parsing."""
    body = latex.split(r"\begin{document}", 1)[-1].split(r"\end{document}", 1)[0]
    body = re.sub(r"(?m)%.*$", "", body)
    body = re.sub(r"\\href\{[^}]*\}\{([^}]*)\}", r"\1", body)
    body = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?\{([^}]*)\}", r" \1 ", body)
    body = re.sub(r"\\[a-zA-Z]+\*?", " ", body)
    body = body.replace("{", " ").replace("}", " ").replace("\\\\", "\n")
    return re.sub(r"[ \t]+", " ", body).strip()


def _skill_pattern(skill: str) -> re.Pattern[str]:
    escaped = re.escape(skill)
    return re.compile(rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])", re.I)


def _guess_name(lines: List[str], email: str) -> str:
    skip_words = {"resume", "curriculum", "vitae", "cv", "profile", "summary", "contact", "email", "phone"}
    for line in lines[:8]:
        cleaned = re.sub(r"[^A-Za-z\s.]", " ", line).strip()
        words = [w for w in cleaned.split() if len(w) > 1]
        if 2 <= len(words) <= 4 and not any(w.lower() in skip_words for w in words):
            if email and email.split("@")[0].lower() in cleaned.lower():
                return cleaned
            if all(w[0].isupper() for w in words):
                return cleaned
    return ""


def parse_resume_text(text: str, filename: str = "resume.txt", is_latex: bool = False) -> ResumeProfile:
    """Parse resume plain text (or LaTeX) into a structured ResumeProfile."""
    clean_text = strip_latex_to_text(text) if is_latex else text
    lines = [ln.strip() for ln in clean_text.splitlines() if ln.strip()]

    email_match = EMAIL_RE.search(clean_text)
    email = email_match.group(0) if email_match else ""

    phone = ""
    for m in PHONE_RE.finditer(clean_text):
        digits = re.sub(r"\D", "", m.group(0))
        if 10 <= len(digits) <= 13:
            phone = m.group(0).strip()
            break

    linkedin_m = LINKEDIN_RE.search(clean_text)
    github_m = GITHUB_RE.search(clean_text)

    skills: List[str] = []
    for skill in SKILL_CATALOG:
        if _skill_pattern(skill).search(clean_text):
            skills.append(skill)

    target_roles: List[str] = []
    for role in ROLE_CATALOG:
        if _skill_pattern(role).search(clean_text):
            target_roles.append(role)

    if not target_roles and skills:
        top = [s.lower() for s in skills[:5]]
        if any(s in top for s in ("python", "fastapi", "django", "java", "node.js")):
            target_roles.append("Software Developer")
        if any(s in top for s in ("sql", "power bi", "tableau", "pandas", "data analysis")):
            target_roles.append("Data Analyst")
        if any(s in top for s in ("react", "javascript", "typescript", "html", "css")):
            target_roles.append("Frontend Developer")

    exp_years: Optional[float] = None
    exp_matches = [float(m.group(1)) for m in EXP_RE.finditer(clean_text) if float(m.group(1)) <= 40]
    if exp_matches:
        exp_years = max(exp_matches)

    name = _guess_name(lines, email)
    summary = " ".join(lines[:6])[:400]

    return ResumeProfile(
        filename=filename,
        raw_text=clean_text,
        name=name,
        email=email,
        phone=phone,
        linkedin_url=linkedin_m.group(0) if linkedin_m else "",
        github_url=github_m.group(0) if github_m else "",
        skills=skills,
        target_roles=target_roles,
        experience_years=exp_years,
        summary=summary,
        parsed_at=datetime.now(timezone.utc),
    )


def parse_resume(file_path: Path) -> ResumeProfile:
    """Parse a resume file into a structured ResumeProfile."""
    text = extract_text_from_file(file_path)
    return parse_resume_text(text, filename=Path(file_path).name, is_latex=False)
