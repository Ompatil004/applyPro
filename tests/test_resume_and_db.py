from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from pypdf import PdfReader

from backend.database import Database
from backend.models import (
    EducationEntry,
    ExperienceEntry,
    JobRecord,
    MasterProfile,
    PersonalInfo,
    ProjectEntry,
    QAEntry,
    SkillCategory,
)
from backend.resume_engine import (
    compute_match_score,
    generate_resume_pdf,
    parse_resume_to_profile,
    render_resume_html,
    save_tailored_docx,
    tailor_resume,
)


def _sample_profile() -> MasterProfile:
    return MasterProfile(
        personal=PersonalInfo(
            first_name="Aarav",
            last_name="Patel",
            email="aarav.patel@example.com",
            phone="555-019-2834",
            city="Austin",
            state="TX",
            postal_code="78701",
            country="United States",
            linkedin_url="https://linkedin.com/in/aaravpatel",
            github_url="https://github.com/aaravpatel",
            headline="Software Engineer",
            summary="Software engineer experienced in backend APIs and frontend web applications.",
        ),
        skills=[
            SkillCategory(category="Languages", items=["Java", "Python", "TypeScript", "SQL"]),
            SkillCategory(category="Frameworks & Cloud", items=["React", "FastAPI", "Docker", "AWS"]),
        ],
        experience=[
            ExperienceEntry(
                company="Northstar Labs",
                title="Software Engineer Intern",
                location="Austin, TX",
                start_date="May 2025",
                end_date="Aug 2025",
                bullets=[
                    "Built React dashboard features for tracking internal operations.",
                    "Developed FastAPI REST microservices backed by PostgreSQL and Docker.",
                ],
            )
        ],
        projects=[
            ProjectEntry(
                name="TaskQueue Engine",
                tech_stack=["Python", "FastAPI", "Redis"],
                bullets=[
                    "Designed async job worker pipeline handling 500 tasks/min.",
                ],
            )
        ],
        education=[
            EducationEntry(
                school="University of Texas at Austin",
                degree="Bachelor of Science",
                field_of_study="Computer Science",
                start_date="2022",
                end_date="2026",
                gpa="3.8",
            )
        ],
    )


def test_database_profile_qa_and_jobs(tmp_path: Path) -> None:
    db = Database(db_path=tmp_path / "test.db")

    profile = _sample_profile()
    db.save_profile(profile)
    loaded = db.get_profile()
    assert loaded.personal.email == "aarav.patel@example.com"
    assert loaded.experience[0].company == "Northstar Labs"

    qa = db.upsert_qa(
        QAEntry(
            question_pattern="What is your expected graduation date?",
            answer="May 2026",
            category="custom",
        )
    )
    match, score = db.find_best_qa_match("Expected graduation date")
    assert match is not None
    assert match.id == qa.id
    assert match.answer == "May 2026"
    assert score >= 0.72

    job = JobRecord(url="https://acme.wd5.myworkdayjobs.com/en-US/Careers/job/SWE_123", title="SWE")
    db.save_job(job)
    jobs = db.list_jobs()
    assert len(jobs) == 1
    assert jobs[0].title == "SWE"


@pytest.mark.asyncio
async def test_resume_parsing_tailoring_and_pdf_generation(tmp_path: Path) -> None:
    raw_resume = """
    Priya Sharma
    priya.sharma@example.com | +1 555-321-9876 | linkedin.com/in/priyasharma | github.com/priyasharma
    Skills
    Python, FastAPI, React, Docker, PostgreSQL, AWS
    Experience
    Cloud Systems Intern
    Acme Corp
    - Built FastAPI microservices and deployed containers on AWS.
    Education
    State University
    B.S. in Computer Science
    """
    parsed = await parse_resume_to_profile(raw_resume, "priya_resume.txt")
    assert parsed.personal.first_name == "Priya"
    assert parsed.personal.email == "priya.sharma@example.com"
    assert "linkedin.com/in/priyasharma" in parsed.personal.linkedin_url

    profile = _sample_profile()
    jd = """
    We are hiring a Python Backend Engineer to build FastAPI microservices,
    deploy Docker containers to AWS, and manage PostgreSQL databases.
    Knowledge of Kubernetes is a plus.
    """
    score, matched, missing = compute_match_score(profile, jd, "Python Backend Engineer")
    assert score > 50
    assert "python" in matched
    assert "fastapi" in matched
    assert "docker" in matched
    assert "kubernetes" in missing

    tailored = await tailor_resume(
        profile=profile,
        job_title="Python Backend Engineer",
        company="CloudScale",
        job_description=jd,
        llm=None,
    )
    # Must preserve real employer and prioritize Python/FastAPI bullet first
    assert tailored.experience[0].company == "Northstar Labs"
    assert "FastAPI" in tailored.experience[0].bullets[0]
    # Must NOT fabricate missing skills like Kubernetes into the candidate's skill list
    all_skills = [s.lower() for grp in tailored.skills for s in grp.items]
    assert "kubernetes" not in all_skills

    html = render_resume_html(profile, tailored)
    assert "Aarav Patel" in html
    assert "Northstar Labs" in html

    pdf_path = tmp_path / "tailored.pdf"
    await generate_resume_pdf(html, pdf_path, use_system_chrome=False)
    assert pdf_path.exists()
    reader = PdfReader(str(pdf_path))
    pdf_text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "Aarav Patel" in pdf_text
    assert "FastAPI" in pdf_text

    docx_path = tmp_path / "tailored.docx"
    save_tailored_docx(profile, tailored, docx_path)
    assert docx_path.exists() and docx_path.stat().st_size > 1000
