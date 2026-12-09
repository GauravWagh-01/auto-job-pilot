from pathlib import Path
from docx import Document

from app.resume_parser import parse_resume


def test_parse_txt_resume(tmp_path: Path):
    resume = tmp_path / "resume.txt"
    resume.write_text(
        "Aarav Sharma\n"
        "Email: aarav.sharma@example.com | Phone: +91 9876543210\n"
        "LinkedIn: https://linkedin.com/in/aaravsharma\n"
        "Target Role: Backend Developer\n"
        "4+ years of experience building APIs using Python, FastAPI, SQL, Docker, and AWS.\n",
        encoding="utf-8",
    )
    profile = parse_resume(resume)
    assert profile.name == "Aarav Sharma"
    assert profile.email == "aarav.sharma@example.com"
    assert "9876543210" in profile.phone
    assert "Python" in profile.skills
    assert "FastAPI" in profile.skills
    assert "Docker" in profile.skills
    assert "Backend Developer" in profile.target_roles
    assert profile.experience_years == 4.0


def test_parse_docx_resume(tmp_path: Path):
    docx_path = tmp_path / "cv.docx"
    doc = Document()
    doc.add_paragraph("Priya Verma")
    doc.add_paragraph("priya.verma@example.org")
    doc.add_paragraph("Data Analyst with 3 years experience in SQL, Power BI, Excel, and Python.")
    doc.save(docx_path)

    profile = parse_resume(docx_path)
    assert profile.email == "priya.verma@example.org"
    assert "SQL" in profile.skills
    assert "Power BI" in profile.skills
    assert "Data Analyst" in profile.target_roles
