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


SAMPLE_MASTER_LATEX = r"""\documentclass[10.5pt,a4paper]{article}
\usepackage{enumitem}
\newcommand{\resumeEntry}[4]{\textbf{#1} #2 #3 #4}
\newcommand{\projectEntry}[3]{\textbf{#1} #2 #3}
\begin{document}
\begin{center}
  {\LARGE\textbf{Aarav Patel}} \\ aarav.patel@example.com
\end{center}
\section{SUMMARY}
Computer Science graduate with experience in React, JavaScript, and Python, seeking a software engineering role.
\section{TECHNICAL SKILLS}
\textbf{Languages:} Java, JavaScript, Python, SQL\\[2pt]
\textbf{Frameworks:} React, FastAPI, Docker
\section{PROJECTS}
\projectEntry
  {Chat App -- Messaging}
  {}
  {React, JavaScript, Socket.IO}
\begin{itemize}
  \item Built real-time chat UI with React components.
  \item Managed WebSocket state for users.
\end{itemize}
\projectEntry
  {TaskQueue Engine}
  {}
  {Python, FastAPI, Redis, Docker}
\begin{itemize}
  \item Built responsive UI dashboard cards.
  \item Designed Python and FastAPI microservices containerized with Docker.
\end{itemize}
\section{EDUCATION}
\resumeEntry{UT Austin}{2022 -- 2026}{B.S. in CS}{GPA: 3.8}
\end{document}
"""


@pytest.mark.asyncio
async def test_latex_tailoring_and_compile_mock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import backend.latex_engine as latex_mod
    from backend.latex_engine import compile_latex_to_pdf, strip_latex_to_text, tailor_latex_resume

    plain = strip_latex_to_text(SAMPLE_MASTER_LATEX)
    assert "TaskQueue Engine" in plain
    assert "\\documentclass" not in plain

    profile = _sample_profile()
    profile.base_resume_latex = SAMPLE_MASTER_LATEX
    jd = "Hiring a Python Backend Engineer experienced with Python, FastAPI, Docker, and Kubernetes."

    tailored_tex, tailored_data = await tailor_latex_resume(
        base_tex=SAMPLE_MASTER_LATEX,
        profile=profile,
        job_title="Python Backend Engineer",
        company="CloudScale",
        job_description=jd,
        llm=None,
    )
    assert tailored_data.match_score > 50
    assert "seeking a Python Backend Engineer role" in tailored_tex
    assert "\\textbf{Languages:} Python, Java, JavaScript, SQL\\\\[2pt]" in tailored_tex
    assert "\\textbf{Frameworks:} FastAPI, Docker, React" in tailored_tex
    # Most JD-relevant project rises first cleanly, and most relevant bullet inside project rises first
    assert tailored_tex.index("TaskQueue Engine") < tailored_tex.index("Chat App")
    assert tailored_tex.index("FastAPI microservices containerized with Docker") < tailored_tex.index("dashboard cards")
    # Never injects unverified missing skill Kubernetes into LaTeX skills
    assert "Kubernetes" not in tailored_tex
    # Hyphenated prose must not get partially bolded on non-skill words like 'real-time'
    assert "real-\\textbf{time}" not in tailored_tex
    assert "\\textbf{web}" not in tailored_tex

    # HTML5 / CSS3 synonyms match html / css in compute_match_score
    syn_score, syn_matched, syn_missing = compute_match_score(
        _sample_profile() if False else MasterProfile(
            personal=profile.personal,
            skills=[SkillCategory(category="Frontend", items=["HTML5", "CSS3", "React.js"])],
        ),
        "Need HTML, CSS, React developer with real-time web experience.",
        "Front-end Developer",
    )
    assert "html" in syn_matched
    assert "css" in syn_matched
    assert "html" not in syn_missing
    assert "time" not in syn_matched and "time" not in syn_missing

    # Missing compiler fails safely without throwing
    monkeypatch.setattr(latex_mod, "find_latex_compiler", lambda prefer_xelatex=False: None)
    ok_none, err_none, _ = compile_latex_to_pdf(tailored_tex, tmp_path / "missing.pdf")
    assert ok_none is False
    assert "compiler" in err_none.lower()

    # Valid mocked pdflatex invocation writes PDF cleanly with -no-shell-escape
    recorded_cmds: list[list[str]] = []

    class _Proc:
        returncode = 0
        stdout = "Output written on resume.pdf"
        stderr = ""

    def _fake_run(cmd, cwd, capture_output, text, encoding, errors, timeout):
        recorded_cmds.append(cmd)
        (Path(cwd) / "resume.pdf").write_bytes(b"%PDF-1.4\n" + b"0" * 200 + b"\n%%EOF")
        return _Proc()

    monkeypatch.setattr(latex_mod, "find_latex_compiler", lambda prefer_xelatex=False: "/usr/bin/pdflatex")
    monkeypatch.setattr(latex_mod.subprocess, "run", _fake_run)
    out_pdf = tmp_path / "compiled.pdf"
    ok_pdf, err_pdf, comp_name = compile_latex_to_pdf(tailored_tex, out_pdf)
    assert ok_pdf is True
    assert err_pdf == ""
    assert comp_name == "pdflatex"
    assert out_pdf.exists() and out_pdf.read_bytes().startswith(b"%PDF-1.4")
    assert len(recorded_cmds) == 2
    assert "-no-shell-escape" in recorded_cmds[0]
