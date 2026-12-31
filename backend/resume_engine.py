from __future__ import annotations

import io
import json
import os
import re
from pathlib import Path
from typing import Any, Optional

from docx import Document as DocxDocument
from jinja2 import Environment, FileSystemLoader, select_autoescape
from playwright.async_api import async_playwright
from pypdf import PdfReader

from backend.config import TEMPLATES_DIR, is_cloud_mode
from backend.llm_client import LLMClient
from backend.models import (
    CertificationEntry,
    EducationEntry,
    ExperienceEntry,
    MasterProfile,
    PersonalInfo,
    ProjectEntry,
    SkillCategory,
    TailoredResumeData,
)

KNOWN_SKILLS = [
    "python", "java", "javascript", "typescript", "c++", "c#", "go", "golang", "rust",
    "sql", "nosql", "html", "css", "sass", "tailwind", "react", "next.js", "nextjs",
    "vue", "angular", "node.js", "nodejs", "express", "fastapi", "django", "flask",
    "spring", "spring boot", ".net", "graphql", "rest", "microservices",
    "postgresql", "postgres", "mysql", "mongodb", "redis", "sqlite", "elasticsearch",
    "aws", "azure", "gcp", "google cloud", "docker", "kubernetes", "terraform",
    "ci/cd", "github actions", "jenkins", "linux", "git", "playwright", "selenium",
    "pytest", "jest", "cypress", "pandas", "numpy", "scikit-learn", "pytorch",
    "tensorflow", "langchain", "llm", "rag", "machine learning", "deep learning",
    "data structures", "algorithms", "distributed systems", "kafka", "rabbitmq",
    "spark", "airflow", "power bi", "tableau", "excel", "figma", "agile", "scrum",
]

_JD_STOPWORDS = {
    "about", "above", "across", "actively", "activities", "after", "all", "also", "amp",
    "and", "any", "application", "applications", "apply", "are", "as", "assets", "at",
    "audience", "be", "because", "been", "being", "benefits", "best", "better",
    "between", "both", "brand", "build", "building", "business", "but", "by", "can",
    "candidate", "center", "client", "clients", "closely", "collaborate",
    "collaborating", "commitment", "company", "component", "components", "continuous",
    "continuously", "core", "create", "daily", "data", "day", "degree", "delivery",
    "design", "develop", "developer", "development", "digital", "do", "drive", "email",
    "employees", "engage", "engineer", "engineering", "entire", "environment", "equal",
    "exciting", "experience", "experiences", "external", "fast", "features", "firm",
    "first", "focus", "for", "forward", "frameworks", "from", "function", "functions",
    "global", "goal", "good", "great", "growing", "has", "have", "help", "helping",
    "high", "how", "hybrid", "ideal", "impact", "improve", "in", "inception",
    "including", "innovate", "into", "investors", "is", "it", "job", "join",
    "knowledge", "last", "launch", "lead", "leads", "learn", "least", "leveraging",
    "line", "linkedin", "looking", "make", "managers", "marketing", "may", "mobile",
    "model", "models", "more", "most", "multi", "must", "name", "new", "not", "of",
    "on", "one", "open", "operations", "opportunity", "optional", "or", "other", "our",
    "out", "over", "owners", "part", "people", "phone", "platform", "platforms",
    "please", "preferred", "processes", "product", "products", "profile", "project",
    "projects", "qualifications", "refining", "related", "required", "requirements",
    "responsibilities", "results", "resume", "roadmap", "role", "roles", "scale",
    "scaled", "sdlc", "seeks", "select", "serve", "service", "services", "skills",
    "software", "solutions", "spearheading", "standards", "status", "strong",
    "submit", "support", "supporting", "system", "systems", "team", "teams",
    "technical", "technology", "technologies", "testing", "that", "the", "their",
    "them", "this", "through", "time", "to", "tools", "understanding", "us", "use",
    "user", "users", "using", "various", "vendors", "vision", "ways", "we", "web",
    "well", "what", "when", "where", "which", "while", "who", "will", "willing",
    "with", "work", "working", "world", "years", "you", "your",
}

_SKILL_SYNONYMS: dict[str, tuple[str, ...]] = {
    "html": ("html", "html5"),
    "css": ("css", "css3"),
    "react": ("react", "react.js", "reactjs"),
    "node.js": ("node.js", "nodejs", "node js"),
    "express": ("express", "express.js", "expressjs"),
    "next.js": ("next.js", "nextjs"),
    "postgres": ("postgres", "postgresql"),
    "postgresql": ("postgresql", "postgres"),
    "go": ("go", "golang"),
    "golang": ("golang", "go"),
}

_jinja_env = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=select_autoescape(["html", "xml"]),
)


def extract_text_from_resume(file_bytes: bytes, filename: str) -> str:
    lower = filename.lower()
    if lower.endswith(".pdf"):
        try:
            reader = PdfReader(io.BytesIO(file_bytes))
            pages = [page.extract_text() or "" for page in reader.pages]
            return "\n".join(pages).strip()
        except Exception:
            return ""
    if lower.endswith(".docx"):
        doc = DocxDocument(io.BytesIO(file_bytes))
        parts: list[str] = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                if row_text:
                    parts.append(row_text)
        return "\n".join(parts).strip()
    return file_bytes.decode("utf-8", errors="ignore").strip()


def _heuristic_parse_resume(raw_text: str, filename: str, existing: Optional[MasterProfile]) -> MasterProfile:
    profile = existing.model_copy(deep=True) if existing else MasterProfile()
    profile.base_resume_filename = filename
    profile.base_resume_raw_text = raw_text

    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    if lines and not profile.personal.first_name:
        first_line = re.sub(r"[|•].*$", "", lines[0]).strip()
        tokens = [t for t in first_line.split() if t.isalpha() or "-" in t]
        if 1 <= len(tokens) <= 4:
            profile.personal.first_name = tokens[0]
            if len(tokens) > 1:
                profile.personal.last_name = " ".join(tokens[1:])

    email_match = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", raw_text)
    if email_match and not profile.personal.email:
        profile.personal.email = email_match.group(0)

    phone_match = re.search(r"(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}|\d{10})", raw_text)
    if phone_match and not profile.personal.phone:
        profile.personal.phone = phone_match.group(0).strip()

    linkedin_match = re.search(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[A-Za-z0-9_-]+/?", raw_text, re.I)
    if linkedin_match and not profile.personal.linkedin_url:
        val = linkedin_match.group(0)
        profile.personal.linkedin_url = val if val.startswith("http") else f"https://{val}"

    github_match = re.search(r"(?:https?://)?(?:www\.)?github\.com/[A-Za-z0-9_-]+/?", raw_text, re.I)
    if github_match and not profile.personal.github_url:
        val = github_match.group(0)
        profile.personal.github_url = val if val.startswith("http") else f"https://{val}"

    # Extract matched technical skills if user hasn't filled skills yet
    if not profile.skills:
        lower_text = raw_text.lower()
        found_skills: list[str] = []
        for skill in KNOWN_SKILLS:
            pattern = r"(?<![a-z0-9])" + re.escape(skill) + r"(?![a-z0-9])"
            if re.search(pattern, lower_text):
                found_skills.append(skill.title() if len(skill) > 3 else skill.upper())
        if found_skills:
            profile.skills = [SkillCategory(category="Extracted Technical Skills", items=sorted(set(found_skills)))]

    # Split sections heuristically for summary/experience/projects/education when empty
    sections: dict[str, list[str]] = {}
    current_sec = "header"
    section_headers = {
        "summary": {"summary", "profile", "objective", "about"},
        "skills": {"skills", "technical skills", "technologies", "core competencies"},
        "experience": {"experience", "work experience", "employment", "internships"},
        "projects": {"projects", "personal projects", "academic projects"},
        "education": {"education", "academics"},
    }
    for line in lines[1:]:
        clean_hdr = re.sub(r"[:\-_]+$", "", line.lower()).strip()
        matched_sec = None
        if len(clean_hdr) <= 35:
            for sec_name, aliases in section_headers.items():
                if clean_hdr in aliases:
                    matched_sec = sec_name
                    break
        if matched_sec:
            current_sec = matched_sec
            sections.setdefault(current_sec, [])
        else:
            sections.setdefault(current_sec, []).append(line)

    if not profile.personal.summary and sections.get("summary"):
        profile.personal.summary = " ".join(sections["summary"])[:600]

    if not profile.experience and sections.get("experience"):
        bullets = [ln.lstrip("•-* ").strip() for ln in sections["experience"] if ln.startswith(("•", "-", "*"))]
        non_bullets = [ln for ln in sections["experience"] if not ln.startswith(("•", "-", "*"))]
        if non_bullets or bullets:
            profile.experience.append(
                ExperienceEntry(
                    title=non_bullets[0] if non_bullets else "Experience",
                    company=non_bullets[1] if len(non_bullets) > 1 else "",
                    bullets=bullets[:6],
                )
            )

    if not profile.projects and sections.get("projects"):
        bullets = [ln.lstrip("•-* ").strip() for ln in sections["projects"] if ln.startswith(("•", "-", "*"))]
        non_bullets = [ln for ln in sections["projects"] if not ln.startswith(("•", "-", "*"))]
        if non_bullets or bullets:
            profile.projects.append(
                ProjectEntry(
                    name=non_bullets[0] if non_bullets else "Highlighted Project",
                    bullets=bullets[:5],
                )
            )

    if not profile.education and sections.get("education"):
        edu_lines = sections["education"]
        profile.education.append(
            EducationEntry(
                school=edu_lines[0],
                degree=edu_lines[1] if len(edu_lines) > 1 else "",
            )
        )

    return profile


async def parse_resume_to_profile(
    raw_text: str,
    filename: str,
    llm: Optional[LLMClient] = None,
    existing: Optional[MasterProfile] = None,
) -> MasterProfile:
    base = _heuristic_parse_resume(raw_text, filename, existing)
    if not llm or not llm.is_configured or not raw_text.strip():
        return base

    system_prompt = (
        "You are an exact resume parser. Extract only facts explicitly present in the resume text. "
        "Return a JSON object with keys: personal, education, experience, projects, skills, certifications. "
        "personal: {first_name, last_name, email, phone, city, state, country, linkedin_url, github_url, portfolio_url, headline, summary}. "
        "education: [{school, degree, field_of_study, start_date, end_date, gpa, location, highlights}]. "
        "experience: [{company, title, location, start_date, end_date, current, bullets}]. "
        "projects: [{name, role, url, tech_stack, start_date, end_date, bullets}]. "
        "skills: [{category, items}]. "
        "certifications: [{name, issuer, date}]."
    )
    user_prompt = f"Resume text:\n\n{raw_text[:14000]}"
    try:
        parsed = await llm.complete_json(system_prompt=system_prompt, user_prompt=user_prompt)
        if not parsed:
            return base
        personal_data = parsed.get("personal") or {}
        merged_personal = existing.personal.model_dump() if existing else {}
        for k, v in personal_data.items():
            if isinstance(v, str) and v.strip():
                merged_personal[k] = v.strip()
        personal = PersonalInfo.model_validate({**base.personal.model_dump(), **merged_personal})

        education = [EducationEntry.model_validate(e) for e in (parsed.get("education") or []) if isinstance(e, dict)]
        experience = [ExperienceEntry.model_validate(e) for e in (parsed.get("experience") or []) if isinstance(e, dict)]
        projects = [ProjectEntry.model_validate(p) for p in (parsed.get("projects") or []) if isinstance(p, dict)]
        skills = [SkillCategory.model_validate(s) for s in (parsed.get("skills") or []) if isinstance(s, dict)]
        certs = [CertificationEntry.model_validate(c) for c in (parsed.get("certifications") or []) if isinstance(c, dict)]

        return MasterProfile(
            personal=personal,
            defaults=base.defaults,
            education=education or base.education,
            experience=experience or base.experience,
            projects=projects or base.projects,
            skills=skills or base.skills,
            certifications=certs or base.certifications,
            base_resume_filename=filename,
            base_resume_raw_text=raw_text,
            base_resume_latex=base.base_resume_latex,
            has_master_pdf=base.has_master_pdf,
        )
    except Exception:
        return base


def extract_job_keywords(job_description: str, job_title: str = "", company: str = "") -> list[str]:
    combined = f"{job_title}\n{job_description}"
    lower = combined.lower()
    company_tokens = {
        tok.lower()
        for tok in re.findall(r"[A-Za-z][A-Za-z0-9+#.-]{2,}", company or "")
        if len(tok) >= 3
    }
    keywords: list[str] = []
    seen: set[str] = set()

    for skill in KNOWN_SKILLS:
        pattern = r"(?<![a-z0-9])" + re.escape(skill) + r"(?![a-z0-9])"
        if re.search(pattern, lower) and skill not in seen:
            seen.add(skill)
            keywords.append(skill)

    # Also capture repeated meaningful domain tokens (>= 2 occurrences or in job title)
    title_words = {
        w.lower()
        for w in re.findall(r"[A-Za-z][A-Za-z0-9+#.-]{2,}", job_title)
        if w.lower() not in _JD_STOPWORDS
    }
    counts: dict[str, int] = {}
    for token in re.findall(r"[A-Za-z][A-Za-z0-9+#.-]{2,}", combined):
        low = token.lower().strip(".")
        if low in _JD_STOPWORDS or low in company_tokens or len(low) < 3:
            continue
        counts[low] = counts.get(low, 0) + 1

    for tok, cnt in sorted(counts.items(), key=lambda kv: kv[1], reverse=True):
        if (cnt >= 2 or tok in title_words) and tok not in seen:
            seen.add(tok)
            keywords.append(tok)
        if len(keywords) >= 25:
            break

    return keywords


def _profile_searchable_text(profile: MasterProfile) -> str:
    parts: list[str] = [
        profile.personal.headline,
        profile.personal.summary,
        profile.base_resume_raw_text,
    ]
    for group in profile.skills:
        parts.append(group.category)
        parts.extend(group.items)
    for exp in profile.experience:
        parts.extend([exp.title, exp.company, *exp.bullets])
    for proj in profile.projects:
        parts.extend([proj.name, proj.role, *proj.tech_stack, *proj.bullets])
    for edu in profile.education:
        parts.extend([edu.degree, edu.field_of_study, edu.school, *edu.highlights])
    for cert in profile.certifications:
        parts.extend([cert.name, cert.issuer])
    return "\n".join(parts).lower()


def compute_match_score(
    profile: MasterProfile,
    job_description: str,
    job_title: str = "",
    company: str = "",
) -> tuple[int, list[str], list[str]]:
    keywords = extract_job_keywords(job_description, job_title, company=company)
    if not keywords:
        return 75, [], []

    corpus = _profile_searchable_text(profile)
    matched: list[str] = []
    missing: list[str] = []
    for kw in keywords:
        low_kw = kw.lower()
        variants = _SKILL_SYNONYMS.get(low_kw, (low_kw,))
        hit = any(
            re.search(r"(?<![a-z0-9])" + re.escape(var) + r"(?![a-z0-9])", corpus)
            for var in variants
        )
        if hit:
            matched.append(kw)
        else:
            missing.append(kw)

    score = int(round((len(matched) / max(len(keywords), 1)) * 100))
    return max(0, min(100, score)), matched, missing


def _relevance_score(text: str, keywords: list[str]) -> int:
    lower = text.lower()
    return sum(1 for kw in keywords if kw.lower() in lower)


def _deterministic_tailor(
    profile: MasterProfile,
    job_title: str,
    company: str,
    job_description: str,
) -> TailoredResumeData:
    score, matched, missing = compute_match_score(profile, job_description, job_title, company=company)
    keywords = matched + missing

    # Reorder skills so JD-matched skills come first within each category
    tailored_skills: list[SkillCategory] = []
    for group in profile.skills:
        matched_items = [s for s in group.items if any(k in s.lower() or s.lower() in k for k in matched)]
        other_items = [s for s in group.items if s not in matched_items]
        tailored_skills.append(SkillCategory(category=group.category, items=matched_items + other_items))
    tailored_skills.sort(
        key=lambda g: sum(1 for item in g.items if any(k in item.lower() for k in matched)),
        reverse=True,
    )

    # Reorder bullets within each experience & project based on keyword relevance
    tailored_exp: list[ExperienceEntry] = []
    for exp in profile.experience:
        sorted_bullets = sorted(exp.bullets, key=lambda b: _relevance_score(b, keywords), reverse=True)
        tailored_exp.append(exp.model_copy(update={"bullets": sorted_bullets}))

    tailored_proj: list[ProjectEntry] = []
    for proj in profile.projects:
        sorted_bullets = sorted(proj.bullets, key=lambda b: _relevance_score(b, keywords), reverse=True)
        tailored_proj.append(proj.model_copy(update={"bullets": sorted_bullets}))
    tailored_proj.sort(
        key=lambda p: _relevance_score(" ".join([p.name, *p.tech_stack, *p.bullets]), keywords),
        reverse=True,
    )

    headline = profile.personal.headline.strip()
    if job_title.strip():
        headline = f"{job_title.strip()}" if not headline else f"{headline} | Target: {job_title.strip()}"

    summary = profile.personal.summary.strip()
    if matched and not summary:
        top_skills = ", ".join(matched[:6])
        target = job_title.strip() or "this role"
        summary = f"Candidate targeting {target} with hands-on experience in {top_skills}."
    elif matched and summary and job_title.strip():
        top_skills = ", ".join(matched[:5])
        if company.strip():
            note_tail = f" Focused on applying {top_skills} to deliver reliable solutions for {company.strip()}'s {job_title.strip()} team."
        else:
            note_tail = f" Focused on applying {top_skills} for {job_title.strip()}."
        if top_skills.lower() not in summary.lower():
            summary = f"{summary.rstrip('.')}." + note_tail

    notes = [
        f"Matched {len(matched)} of {len(keywords)} extracted job keywords.",
        "Reordered skills, projects, and experience bullets to surface relevant qualifications first without adding unverified claims.",
    ]
    if missing:
        notes.append(f"Gaps not present in Master Profile (left out intentionally): {', '.join(missing[:8])}")

    return TailoredResumeData(
        headline=headline,
        summary=summary,
        skills=tailored_skills,
        experience=tailored_exp,
        projects=tailored_proj,
        education=[e.model_copy(deep=True) for e in profile.education],
        certifications=[c.model_copy(deep=True) for c in profile.certifications],
        matched_keywords=matched,
        missing_keywords=missing,
        match_score=score,
        tailoring_notes=notes,
    )


async def tailor_resume(
    profile: MasterProfile,
    job_title: str,
    company: str,
    job_description: str,
    llm: Optional[LLMClient] = None,
) -> TailoredResumeData:
    baseline = _deterministic_tailor(profile, job_title, company, job_description)
    if not llm or not llm.is_configured or not job_description.strip():
        return baseline

    system_prompt = (
        "You are an ethical ATS resume tailoring assistant. "
        "Your ONLY job is to tailor wording, bullet emphasis, ordering, and summary using ONLY facts present in the candidate's Master Profile. "
        "STRICT RULES: Never invent companies, job titles, dates, schools, certifications, metrics, or skills that are not in the Master Profile. "
        "Return a JSON object with keys: headline (string), summary (string), skills ([{category, items}]), "
        "experience ([{id, company, title, location, start_date, end_date, current, bullets}]), "
        "projects ([{id, name, role, url, tech_stack, start_date, end_date, bullets}]), "
        "tailoring_notes ([string])."
    )
    user_prompt = (
        f"Target Role: {job_title or 'Not specified'}\n"
        f"Company: {company or 'Not specified'}\n"
        f"Job Description:\n{job_description[:7000]}\n\n"
        f"Candidate Master Profile JSON:\n{json.dumps(profile.model_dump(exclude={'base_resume_raw_text', 'defaults'}), indent=2)[:8000]}"
    )

    try:
        raw = await llm.complete_json(system_prompt=system_prompt, user_prompt=user_prompt)
        if not raw:
            return baseline

        # Grounded merge: preserve canonical ids, companies, dates, titles from master profile when matching by id or index
        exp_by_id = {e.id: e for e in profile.experience}
        tailored_exp: list[ExperienceEntry] = []
        for idx, item in enumerate(raw.get("experience") or []):
            if not isinstance(item, dict):
                continue
            orig = exp_by_id.get(item.get("id", "")) or (profile.experience[idx] if idx < len(profile.experience) else None)
            if orig is None:
                continue
            bullets = [str(b).strip() for b in (item.get("bullets") or []) if str(b).strip()]
            tailored_exp.append(orig.model_copy(update={"bullets": bullets or orig.bullets}))

        proj_by_id = {p.id: p for p in profile.projects}
        tailored_proj: list[ProjectEntry] = []
        for idx, item in enumerate(raw.get("projects") or []):
            if not isinstance(item, dict):
                continue
            orig = proj_by_id.get(item.get("id", "")) or (profile.projects[idx] if idx < len(profile.projects) else None)
            if orig is None:
                continue
            bullets = [str(b).strip() for b in (item.get("bullets") or []) if str(b).strip()]
            tailored_proj.append(orig.model_copy(update={"bullets": bullets or orig.bullets}))

        # Only allow skills that already exist in master profile so LLM cannot hallucinate new skills
        allowed_skill_map = {
            s.lower(): s for group in profile.skills for s in group.items
        }
        tailored_skills: list[SkillCategory] = []
        for grp in raw.get("skills") or []:
            if not isinstance(grp, dict):
                continue
            clean_items = []
            for s in grp.get("items") or []:
                canonical = allowed_skill_map.get(str(s).strip().lower())
                if canonical and canonical not in clean_items:
                    clean_items.append(canonical)
            if clean_items:
                tailored_skills.append(SkillCategory(category=str(grp.get("category") or "Skills"), items=clean_items))

        notes = [str(n) for n in (raw.get("tailoring_notes") or []) if str(n).strip()]
        return TailoredResumeData(
            headline=str(raw.get("headline") or baseline.headline).strip(),
            summary=str(raw.get("summary") or baseline.summary).strip(),
            skills=tailored_skills or baseline.skills,
            experience=tailored_exp or baseline.experience,
            projects=tailored_proj or baseline.projects,
            education=baseline.education,
            certifications=baseline.certifications,
            matched_keywords=baseline.matched_keywords,
            missing_keywords=baseline.missing_keywords,
            match_score=baseline.match_score,
            tailoring_notes=notes or baseline.tailoring_notes,
        )
    except Exception:
        return baseline


def render_resume_html(profile: MasterProfile, tailored: TailoredResumeData) -> str:
    template = _jinja_env.get_template("resume.html.j2")
    return template.render(profile=profile, tailored=tailored)


def save_tailored_docx(profile: MasterProfile, tailored: TailoredResumeData, output_path: Path) -> Path:
    doc = DocxDocument()
    name_p = doc.add_heading(profile.personal.full_name or "Candidate Name", level=0)
    name_p.runs[0].bold = True
    if tailored.headline:
        doc.add_paragraph(tailored.headline)
    contact_bits = [
        b
        for b in [
            profile.personal.email,
            profile.personal.phone,
            ", ".join(p for p in [profile.personal.city, profile.personal.state, profile.personal.country] if p),
            profile.personal.linkedin_url,
            profile.personal.github_url,
        ]
        if b
    ]
    if contact_bits:
        doc.add_paragraph(" | ".join(contact_bits))

    if tailored.summary:
        doc.add_heading("Summary", level=1)
        doc.add_paragraph(tailored.summary)

    if tailored.skills:
        doc.add_heading("Technical Skills", level=1)
        for group in tailored.skills:
            if group.items:
                p = doc.add_paragraph()
                r = p.add_run(f"{group.category}: ")
                r.bold = True
                p.add_run(", ".join(group.items))

    if tailored.experience:
        doc.add_heading("Experience", level=1)
        for exp in tailored.experience:
            date_span = f"{exp.start_date} - {'Present' if exp.current else exp.end_date}".strip(" -")
            doc.add_heading(f"{exp.title} — {exp.company} ({date_span})".strip(), level=2)
            for b in exp.bullets:
                doc.add_paragraph(b, style="List Bullet")

    if tailored.projects:
        doc.add_heading("Projects", level=1)
        for proj in tailored.projects:
            doc.add_heading(proj.name, level=2)
            if proj.tech_stack:
                doc.add_paragraph(f"Tech Stack: {', '.join(proj.tech_stack)}")
            for b in proj.bullets:
                doc.add_paragraph(b, style="List Bullet")

    if tailored.education:
        doc.add_heading("Education", level=1)
        for edu in tailored.education:
            degree_line = " in ".join(x for x in [edu.degree, edu.field_of_study] if x)
            doc.add_paragraph(f"{edu.school} — {degree_line} ({edu.start_date} - {edu.end_date})".strip())

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return output_path


async def generate_resume_pdf(
    html_content: str,
    output_path: Path,
    use_system_chrome: bool = True,
    browser_context: Optional[Any] = None,
) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if browser_context is not None:
        pdf_page = await browser_context.new_page()
        try:
            await pdf_page.set_content(html_content, wait_until="load")
            await pdf_page.pdf(
                path=str(output_path),
                format="Letter",
                print_background=True,
                margin={"top": "0.45in", "bottom": "0.45in", "left": "0.5in", "right": "0.5in"},
            )
            return output_path
        finally:
            await pdf_page.close()

    chrome_exists = os.path.exists(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    container_args = (
        ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"]
        if (is_cloud_mode() or os.name != "nt")
        else []
    )

    async with async_playwright() as p:
        launch_kwargs: dict[str, Any] = {"headless": True, "args": container_args}
        if use_system_chrome and chrome_exists and not is_cloud_mode():
            launch_kwargs["channel"] = "chrome"
        try:
            browser = await p.chromium.launch(**launch_kwargs)
        except Exception:
            browser = await p.chromium.launch(headless=True, args=container_args)
        try:
            page = await browser.new_page()
            await page.set_content(html_content, wait_until="load")
            await page.pdf(
                path=str(output_path),
                format="Letter",
                print_background=True,
                margin={"top": "0.45in", "bottom": "0.45in", "left": "0.5in", "right": "0.5in"},
            )
        finally:
            await browser.close()
    return output_path
