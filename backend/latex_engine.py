from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Optional

from backend.llm_client import LLMClient
from backend.models import MasterProfile, TailoredResumeData
from backend.resume_engine import KNOWN_SKILLS, _deterministic_tailor, _relevance_score, compute_match_score


def find_latex_compiler(prefer_xelatex: bool = False) -> Optional[str]:
    """Return path/command for an installed LaTeX compiler, or None if unavailable."""
    candidates = (
        ["xelatex", "lualatex", "tectonic", "pdflatex"]
        if prefer_xelatex
        else ["pdflatex", "xelatex", "lualatex", "tectonic"]
    )
    for name in candidates:
        found = shutil.which(name)
        if found:
            return found

    if os.name == "nt":
        win_dirs = [
            Path(r"C:\Program Files\MiKTeX\miktex\bin\x64"),
            Path.home() / "AppData" / "Local" / "Programs" / "MiKTeX" / "miktex" / "bin" / "x64",
        ]
        texlive_root = Path(r"C:\texlive")
        if texlive_root.exists():
            for yr in sorted(texlive_root.iterdir(), reverse=True):
                win_dirs.append(yr / "bin" / "windows")
        for d in win_dirs:
            for name in candidates:
                exe = d / f"{name}.exe"
                if exe.exists():
                    return str(exe)
    return None


def _needs_xelatex(tex_source: str) -> bool:
    return bool(re.search(r"\\usepackage(?:\[[^\]]*\])?\{(?:fontspec|unicode-math|polyglossia)\}", tex_source))


def validate_latex_source(tex_source: str) -> tuple[bool, str]:
    """Verify minimal structural sanity before passing LaTeX to a compiler."""
    src = (tex_source or "").strip()
    if not src:
        return False, "LaTeX source is empty."
    if "\\documentclass" not in src:
        return False, "Missing \\documentclass declaration."
    if "\\begin{document}" not in src or "\\end{document}" not in src:
        return False, "Missing \\begin{document} or \\end{document}."
    return True, ""


def compile_latex_to_pdf(
    tex_source: str,
    output_pdf_path: Path,
    timeout_s: int = 45,
) -> tuple[bool, str, Optional[str]]:
    """Compile LaTeX source into output_pdf_path without shell-escape.

    Returns (ok, error_message, compiler_name).
    """
    valid, valid_err = validate_latex_source(tex_source)
    if not valid:
        return False, valid_err, None

    compiler = find_latex_compiler(prefer_xelatex=_needs_xelatex(tex_source))
    if not compiler:
        return False, "No LaTeX compiler (pdflatex/xelatex/tectonic) found in environment.", None

    compiler_name = Path(compiler).stem.lower()
    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)

    with TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        tmp = Path(tmpdir)
        tex_path = tmp / "resume.tex"
        pdf_path = tmp / "resume.pdf"
        tex_path.write_text(tex_source, encoding="utf-8")

        if compiler_name == "tectonic":
            runs = 1
            cmd = [compiler, str(tex_path), "--outdir", str(tmp)]
        else:
            runs = 2
            cmd = [
                compiler,
                "-no-shell-escape",
                "-interaction=nonstopmode",
                "-halt-on-error",
                f"-output-directory={tmp}",
                str(tex_path),
            ]

        last_output = ""
        for _ in range(runs):
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(tmp),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="ignore",
                    timeout=timeout_s,
                )
                last_output = (proc.stdout or "") + "\n" + (proc.stderr or "")
                if proc.returncode != 0:
                    err_lines = [ln.strip() for ln in last_output.splitlines() if ln.strip().startswith("!") or "Error" in ln]
                    summary = " | ".join(err_lines[:4]) if err_lines else last_output.strip()[-400:]
                    return False, summary or f"{compiler_name} exited with code {proc.returncode}", compiler_name
            except subprocess.TimeoutExpired:
                return False, f"LaTeX compilation timed out after {timeout_s}s.", compiler_name
            except Exception as exc:
                return False, f"LaTeX execution failed: {exc}", compiler_name

        if not pdf_path.exists() or pdf_path.stat().st_size < 100:
            return False, "LaTeX compiler finished without generating a valid PDF.", compiler_name

        shutil.copy2(pdf_path, output_pdf_path)
        return True, "", compiler_name


def escape_latex_text(text: str) -> str:
    """Escape special LaTeX characters in plain text replacements."""
    replacements = [
        ("\\", r"\textbackslash{}"),
        ("&", r"\&"),
        ("%", r"\%"),
        ("$", r"\$"),
        ("#", r"\#"),
        ("_", r"\_"),
    ]
    out = text
    for old, new in replacements:
        out = out.replace(old, new)
    return out


def strip_latex_to_text(tex_source: str) -> str:
    """Convert LaTeX resume markup into clean readable text for keyword/profile parsing."""
    lines = [ln for ln in tex_source.splitlines() if not ln.lstrip().startswith("%")]
    text = "\n".join(lines)
    doc_match = re.search(r"\\begin\{document\}(.*?)\\end\{document\}", text, re.S)
    if doc_match:
        text = doc_match.group(1)
    text = re.sub(r"\\href\{([^}]*)\}\{([^}]*)\}", r"\2 (\1)", text)
    text = re.sub(r"\\(?:section|subsection)\*?\{([^}]*)\}", r"\n\1\n", text)
    text = re.sub(r"\\projectEntry\s*\{([^}]*)\}\s*\{[^}]*\}\s*\{([^}]*)\}", r"\1\n\2", text)
    text = re.sub(r"\\resumeEntry\s*\{([^}]*)\}\s*\{([^}]*)\}\s*\{([^}]*)\}\s*\{([^}]*)\}", r"\1 | \2\n\3 | \4", text)
    text = re.sub(r"\\item\b", "- ", text)
    text = re.sub(r"\\textbar\{\}?", " | ", text)
    text = re.sub(r"\\(?:textbf|textit|emph|LARGE|Large|large|normalsize)\b", "", text)
    text = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?", " ", text)
    text = text.replace("{", "").replace("}", "").replace(r"\&", "&").replace(r"\%", "%")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _sort_itemize_blocks(section_body: str, keywords: list[str]) -> tuple[str, bool]:
    changed = False

    def _replace_itemize(match: re.Match[str]) -> str:
        nonlocal changed
        head, body, tail = match.group(1), match.group(2), match.group(3)
        parts = re.split(r"(?m)(?=^\s*\\item\b)", body)
        prefix = ""
        items: list[str] = []
        for p in parts:
            if re.match(r"^\s*\\item\b", p):
                items.append(p)
            else:
                prefix += p
        if len(items) <= 1:
            return match.group(0)
        sorted_items = sorted(items, key=lambda it: _relevance_score(it, keywords), reverse=True)
        if sorted_items != items:
            changed = True
        return head + prefix + "".join(sorted_items) + tail

    updated = re.sub(
        r"(\\begin\{itemize\}(?:\[[^\]]*\])?[ \t]*\r?\n?)(.*?)([ \t]*\\end\{itemize\})",
        _replace_itemize,
        section_body,
        flags=re.S,
    )
    return updated, changed


def _reorder_skills_section(section_body: str, matched: list[str]) -> tuple[str, bool]:
    """Reorder skills within each category line so JD-matched keywords appear first."""
    if not matched:
        return section_body, False

    raw_lines = section_body.splitlines()
    category_indices: list[int] = []
    parsed_lines: list[tuple[str, str, list[str], str]] = []
    changed = False

    for idx, line in enumerate(raw_lines):
        m = re.match(r"^(\s*\\textbf\{[^}]+\}\s*:?\s*)(.+?)(\s*(?:\\\\(?:\[[^\]]*\])?)?\s*)$", line)
        if not m:
            continue
        prefix, items_raw, line_end = m.group(1), m.group(2), m.group(3)
        items = [it.strip() for it in items_raw.split(",") if it.strip()]
        if len(items) < 2:
            continue
        scored = sorted(
            items,
            key=lambda s: 1 if any(k in s.lower() or s.lower() in k for k in matched) else 0,
            reverse=True,
        )
        if scored != items:
            changed = True
        category_indices.append(idx)
        parsed_lines.append((prefix, ", ".join(scored), scored, line_end))

    if not changed:
        return section_body, False

    for idx, (prefix, joined, _scored, line_end) in zip(category_indices, parsed_lines):
        raw_lines[idx] = f"{prefix}{joined}{line_end}"

    trailing_ws = section_body[len(section_body.rstrip("\r\n")) :]
    return "\n".join(raw_lines) + trailing_ws, True


def _reorder_projects_section(section_body: str, keywords: list[str]) -> tuple[str, bool]:
    marker_re = re.compile(r"(?m)^(?=\\(?:projectEntry|resumeProjectHeading|resumeSubheading)\b)")
    chunks = marker_re.split(section_body)
    if len(chunks) <= 2:
        # Still reorder bullets inside existing itemize blocks
        return _sort_itemize_blocks(section_body, keywords)

    lead = chunks[0]
    blocks = chunks[1:]
    changed = False

    updated_blocks: list[str] = []
    for blk in blocks:
        blk_sorted, blk_changed = _sort_itemize_blocks(blk, keywords)
        if blk_changed:
            changed = True
        updated_blocks.append(blk_sorted)

    reordered = sorted(updated_blocks, key=lambda b: _relevance_score(b, keywords), reverse=True)
    if reordered != updated_blocks:
        changed = True
    return lead + "".join(reordered), changed


def _update_summary_section(section_body: str, job_title: str, matched: list[str]) -> tuple[str, bool]:
    updated = section_body
    changed = False

    # Bold recognized technical skills already present in Summary before rewriting target role clause
    known_set = {s.lower() for s in KNOWN_SKILLS}
    for kw in matched[:10]:
        if kw.lower() not in known_set:
            continue
        pattern = re.compile(r"(?<![\\A-Za-z0-9{-])(" + re.escape(kw) + r"(?:3|5|\.js)?)(?![A-Za-z0-9}-])", re.I)

        def _bold_if_plain(m: re.Match[str]) -> str:
            start = m.start()
            before = updated[max(0, start - 15) : start]
            if "\\textbf{" in before or "\\href{" in before:
                return m.group(0)
            return f"\\textbf{{{m.group(1)}}}"

        candidate = pattern.sub(_bold_if_plain, updated, count=1)
        if candidate != updated:
            updated = candidate
            changed = True

    clean_title = re.sub(r"[^A-Za-z0-9 &/+().-]", "", job_title or "").strip()
    if clean_title and len(clean_title) <= 55:
        safe_title = escape_latex_text(clean_title)
        new_summary, sub_count = re.subn(
            r"seeking\s+(?:a|an)\s+software\s+engineering\s+role",
            f"seeking a {safe_title} role",
            updated,
            count=1,
            flags=re.I,
        )
        if sub_count > 0 and new_summary != updated:
            updated = new_summary
            changed = True

    return updated, changed


def tailor_latex_deterministic(
    base_tex: str,
    profile: MasterProfile,
    job_title: str,
    company: str,
    job_description: str,
) -> tuple[str, list[str]]:
    """Deterministically prioritize relevant sections, skills, and bullets inside user LaTeX."""
    score, matched, missing = compute_match_score(profile, job_description, job_title, company=company)
    keywords = matched + missing
    if not keywords and not job_title.strip():
        return base_tex, ["Kept Master LaTeX unchanged (no job description keywords extracted)."]

    section_re = re.compile(r"(\\section\*?\{([^}]*)\})")
    matches = list(section_re.finditer(base_tex))
    if not matches:
        return base_tex, ["No standard \\section blocks detected; kept Master LaTeX unchanged."]

    end_doc_pos = base_tex.rfind("\\end{document}")
    body_end_limit = end_doc_pos if end_doc_pos != -1 else len(base_tex)

    notes: list[str] = []
    out_parts: list[str] = [base_tex[: matches[0].start()]]

    for i, sec_match in enumerate(matches):
        sec_header = sec_match.group(1)
        sec_name = sec_match.group(2).strip().lower()
        body_start = sec_match.end()
        body_end = matches[i + 1].start() if i + 1 < len(matches) else body_end_limit
        sec_body = base_tex[body_start:body_end]

        new_body = sec_body
        if "summary" in sec_name or "objective" in sec_name or "profile" in sec_name:
            new_body, ch = _update_summary_section(sec_body, job_title, matched)
            if ch:
                notes.append("Aligned SUMMARY focus and bolded job-matched technologies.")
        elif "skill" in sec_name or "technolog" in sec_name:
            new_body, ch = _reorder_skills_section(sec_body, matched)
            if ch:
                notes.append("Prioritized JD-matched skills first inside TECHNICAL SKILLS.")
        elif "project" in sec_name:
            new_body, ch = _reorder_projects_section(sec_body, keywords)
            if ch:
                notes.append("Reordered PROJECTS and bullets by JD keyword relevance.")
        elif "experience" in sec_name or "employment" in sec_name:
            new_body, ch = _sort_itemize_blocks(sec_body, keywords)
            if ch:
                notes.append("Reordered EXPERIENCE bullets by JD relevance.")

        out_parts.append(sec_header + new_body)

    if body_end_limit < len(base_tex):
        out_parts.append(base_tex[body_end_limit:])

    if not notes:
        notes.append(f"Evaluated LaTeX against JD ({score}% keyword match); existing order already optimal.")
    return "".join(out_parts), notes


async def tailor_latex_resume(
    base_tex: str,
    profile: MasterProfile,
    job_title: str,
    company: str,
    job_description: str,
    llm: Optional[LLMClient] = None,
) -> tuple[str, TailoredResumeData]:
    """Tailor user's Master LaTeX source conservatively, returning (tailored_tex, metrics_data)."""
    baseline_data = _deterministic_tailor(profile, job_title, company, job_description)
    det_tex, det_notes = tailor_latex_deterministic(base_tex, profile, job_title, company, job_description)
    baseline_data.tailoring_notes = det_notes

    if not llm or not llm.is_configured or not job_description.strip():
        return det_tex, baseline_data

    system_prompt = (
        "You are an expert LaTeX ATS resume editor. Given the candidate's original LaTeX resume and a target job description, "
        "return JSON {\"tailored_latex\": \"...\", \"notes\": [\"...\"]}. "
        "STRICT RULES:\n"
        "1. Preserve the EXACT \\documentclass, packages, custom commands (\\resumeEntry, \\projectEntry), margins, contact info, dates, companies, degrees, schools, achievements, and certifications.\n"
        "2. ONLY refine SUMMARY phrasing, reorder skills within existing TECHNICAL SKILLS categories, and reorder/lightly align bullets or projects in PROJECTS and EXPERIENCE.\n"
        "3. NEVER invent metrics, skills, tools, employers, degrees, certifications, or URLs not present in the original LaTeX or Master Profile.\n"
        "4. Output must be 100% valid compilable LaTeX with matching braces and both \\begin{document} and \\end{document}."
    )
    user_prompt = (
        f"Target Role: {job_title or 'Not specified'}\n"
        f"Company: {company or 'Not specified'}\n"
        f"Job Description:\n{job_description[:6000]}\n\n"
        f"Original Master LaTeX:\n{base_tex[:12000]}"
    )

    try:
        resp = await llm.complete_json(system_prompt=system_prompt, user_prompt=user_prompt)
        cand_tex = str((resp or {}).get("tailored_latex") or "").strip()
        ok, _ = validate_latex_source(cand_tex)
        if ok:
            # Verify essential contact anchor wasn't dropped
            email = (profile.personal.email or "").strip().lower()
            if not email or email in cand_tex.lower():
                llm_notes = [str(n).strip() for n in (resp or {}).get("notes", []) if str(n).strip()]
                baseline_data.tailoring_notes = llm_notes or ["Tailored LaTeX resume via AI while preserving structure and facts."]
                return cand_tex, baseline_data
    except Exception:
        pass

    return det_tex, baseline_data
