from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from bs4 import BeautifulSoup
from playwright.async_api import Page

from backend.config import SCREENSHOTS_DIR
from backend.database import Database, normalize_question
from backend.llm_client import LLMClient
from backend.models import MasterProfile, PendingQuestion


@dataclass
class ResolvedField:
    value: str
    confidence: float
    source: str


class FieldResolver:
    """Resolves application form questions from Master Profile, Q&A Bank, user answers, and optional LLM."""

    def __init__(
        self,
        profile: MasterProfile,
        db: Database,
        llm: Optional[LLMClient] = None,
        user_answers: Optional[dict[str, str]] = None,
        job_title: str = "",
        company: str = "",
        job_description: str = "",
    ) -> None:
        self.profile = profile
        self.db = db
        self.llm = llm
        self.user_answers = user_answers or {}
        self.job_title = job_title
        self.company = company
        self.job_description = job_description

    def resolve_rule_based(
        self,
        field_id: str,
        label: str,
        field_type: str = "text",
        options: Optional[list[str]] = None,
    ) -> ResolvedField:
        options = options or []

        # 1. Explicit user answers supplied upon Resume
        if field_id in self.user_answers and str(self.user_answers[field_id]).strip():
            return ResolvedField(str(self.user_answers[field_id]).strip(), 1.0, "user_resume_input")
        norm_label = normalize_question(label)
        for k, v in self.user_answers.items():
            if normalize_question(k) == norm_label and str(v).strip():
                return ResolvedField(str(v).strip(), 1.0, "user_resume_input")

        p = self.profile.personal
        d = self.profile.defaults
        q = f" {norm_label} "

        # 2. High-confidence canonical personal & application fields
        # Check full-name compound variants before "first name" / "last name" so "First and Last Name" maps to full_name
        if any(tok in q for tok in (" full name ", " legal name ", " your name ", " first and last name ", " first last name ")) or norm_label == "name":
            return ResolvedField(p.full_name, 0.97 if p.full_name else 0.0, "profile")
        if any(tok in q for tok in (" first name ", " given name ", " fname ")) or norm_label == "first":
            return ResolvedField(p.first_name, 0.98 if p.first_name else 0.0, "profile")
        if any(tok in q for tok in (" last name ", " family name ", " surname ", " lname ")) or norm_label == "last":
            return ResolvedField(p.last_name, 0.98 if p.last_name else 0.0, "profile")
        if " email " in q or " e mail " in q:
            return ResolvedField(p.email, 0.99 if p.email else 0.0, "profile")
        if " phone country " in q or " country phone " in q or " dial code " in q:
            return ResolvedField(p.phone_country_code, 0.92 if p.phone_country_code else 0.0, "profile")
        if " phone device " in q:
            return ResolvedField("Mobile", 0.92, "profile")
        if " extension " in q or norm_label.endswith(" ext"):
            return ResolvedField("", 0.0, "profile")
        if " phone " in q or " mobile " in q or " telephone " in q:
            return ResolvedField(p.phone, 0.97 if p.phone else 0.0, "profile")
        if " linkedin " in q:
            return ResolvedField(p.linkedin_url, 0.98 if p.linkedin_url else 0.0, "profile")
        if " github " in q:
            return ResolvedField(p.github_url, 0.98 if p.github_url else 0.0, "profile")
        if any(tok in q for tok in (" portfolio ", " website ", " personal url ", " blog ")):
            val = p.portfolio_url or p.github_url or p.linkedin_url
            return ResolvedField(val, 0.92 if val else 0.0, "profile")
        if " address line 2 " in q or " apt " in q or " suite " in q:
            return ResolvedField(p.address_line2, 0.9 if p.address_line2 else 0.7, "profile")
        if " street " in q or " address line 1 " in q or norm_label == "address":
            return ResolvedField(p.address_line1, 0.95 if p.address_line1 else 0.0, "profile")
        if " city " in q or " town " in q:
            return ResolvedField(p.city, 0.96 if p.city else 0.0, "profile")
        if " state " in q or " province " in q or " region " in q:
            return ResolvedField(p.state, 0.94 if p.state else 0.0, "profile")
        if " postal " in q or " zip " in q or " pincode " in q:
            return ResolvedField(p.postal_code, 0.95 if p.postal_code else 0.0, "profile")
        if " country " in q:
            return ResolvedField(p.country, 0.95 if p.country else 0.0, "profile")

        # Work authorization & common screening questions
        if any(tok in q for tok in (" authorized to work ", " legally authorized ", " eligible to work ", " legally permitted ", " work authorization ")):
            ans = "Yes" if d.work_authorized else "No"
            return ResolvedField(self._match_option(ans, options), 0.94, "defaults")
        if any(tok in q for tok in (" sponsorship ", " visa sponsor ", " require sponsorship ", " immigration sponsorship ")):
            ans = "Yes" if d.requires_sponsorship else "No"
            return ResolvedField(self._match_option(ans, options), 0.94, "defaults")
        if " 18 years " in q or " legal age " in q or " at least 18 " in q:
            return ResolvedField(self._match_option("Yes", options), 0.92, "defaults")
        if " background check " in q:
            return ResolvedField(self._match_option("Yes", options), 0.90, "defaults")
        if " relocate " in q or " relocation " in q or " willing to travel " in q or " commute " in q:
            ans = "Yes" if d.willing_to_relocate else "No"
            return ResolvedField(self._match_option(ans, options), 0.90, "defaults")
        if any(tok in q for tok in (" worked here before ", " previously worked ", " former employee ", " worked for ")):
            ans = "Yes" if d.worked_here_before else "No"
            return ResolvedField(self._match_option(ans, options), 0.90, "defaults")
        if " how did you hear " in q or " hear about " in q or " referral source " in q or " source " == norm_label:
            return ResolvedField(self._match_option(d.how_did_you_hear, options), 0.88, "defaults")
        if " notice period " in q or " immediately available " in q or " available to join " in q:
            if " immediately " in q and field_type in ("radio", "select", "listbox"):
                return ResolvedField(self._match_option("Yes", options), 0.88, "defaults")
            return ResolvedField(self._match_option(d.notice_period, options), 0.88 if d.notice_period else 0.0, "defaults")
        if " start date " in q or " earliest start " in q or " available to start " in q:
            return ResolvedField(d.earliest_start_date or d.notice_period, 0.84 if (d.earliest_start_date or d.notice_period) else 0.0, "defaults")
        if any(tok in q for tok in (" current ctc ", " current salary ", " last drawn ", " annual ctc ", " current annual ", " fixed compensation ")) and " expected " not in q and " desired " not in q:
            for qa_key in ("Current annual fixed compensation (Rs LPA)", "Current Salary", "Current CTC"):
                qa_entry, qa_score = self.db.find_best_qa_match(qa_key)
                if qa_entry and qa_score >= 0.72 and qa_entry.answer.strip():
                    matched_val = self._match_option(qa_entry.answer, options) if options else qa_entry.answer
                    return ResolvedField(matched_val, 0.88, "qa_bank")
            qa_entry, qa_score = self.db.find_best_qa_match(label)
            if qa_entry and qa_score >= 0.65 and qa_entry.answer.strip():
                matched_val = self._match_option(qa_entry.answer, options) if options else qa_entry.answer
                return ResolvedField(matched_val, qa_score, "qa_bank")
            return ResolvedField("", 0.0, "none")
        if any(tok in q for tok in (" salary ", " compensation ", " pay expectation ", " desired pay ", " expected ctc ")):
            return ResolvedField(self._match_option(d.desired_salary, options), 0.88 if d.desired_salary else 0.0, "defaults")
        if any(tok in q for tok in (" years of experience ", " how many years ", " work experience ", " total experience ")):
            yoe = d.years_of_experience
            if options and yoe.strip().lower() in {"0", "0.0", "fresher", "none", "less than 1"}:
                for preferred in ("Fresher", "0-1 Year", "0-1", "Less than 1"):
                    for opt in options:
                        if preferred.lower() in opt.lower():
                            return ResolvedField(opt, 0.88, "defaults")
            return ResolvedField(self._match_option(yoe, options), 0.85 if yoe else 0.0, "defaults")
        if " highest level of education " in q or " education level " in q:
            edu_target = d.highest_education or (self.profile.education[0].degree if self.profile.education else "")
            return ResolvedField(self._match_option(edu_target, options), 0.86 if edu_target else 0.0, "defaults")
        if " university " in q or " school " in q or " college " in q:
            school = self.profile.education[0].school if self.profile.education else ""
            return ResolvedField(school, 0.86 if school else 0.0, "profile")
        if " degree " in q:
            deg = self.profile.education[0].degree if self.profile.education else d.highest_education
            return ResolvedField(self._match_option(deg, options), 0.86 if deg else 0.0, "profile")
        if any(tok in q for tok in (" major field of study ", " field of study ", " major ", " branch ", " specialisation ", " specialization ")):
            field = self.profile.education[0].field_of_study if self.profile.education else ""
            return ResolvedField(field, 0.86 if field else 0.0, "profile")
        if " graduation year " in q or " year of passing " in q or " passing year " in q:
            yr = self.profile.education[0].end_date if self.profile.education else ""
            return ResolvedField(self._match_option(yr, options), 0.86 if yr else 0.0, "profile")
        if " gpa " in q or " cgpa " in q or " percentage " in q:
            gpa = self.profile.education[0].gpa if self.profile.education else ""
            return ResolvedField(gpa, 0.86 if gpa else 0.0, "profile")
        if " current company " in q or " current employer " in q:
            comp = self.profile.experience[0].company if self.profile.experience else ""
            return ResolvedField(comp, 0.85 if comp else 0.0, "profile")
        if " current title " in q or " job title " in q:
            title = self.profile.experience[0].title if self.profile.experience else ""
            return ResolvedField(title, 0.83 if title else 0.0, "profile")

        # EEO Self-Identification
        if " gender " in q:
            return ResolvedField(self._match_option(d.gender, options), 0.90, "defaults")
        if " race " in q or " ethnicity " in q or " hispanic " in q:
            return ResolvedField(self._match_option(d.race_ethnicity, options), 0.90, "defaults")
        if " veteran " in q:
            return ResolvedField(self._match_option(d.veteran_status, options), 0.90, "defaults")
        if " disability " in q:
            return ResolvedField(self._match_option(d.disability_status, options), 0.90, "defaults")

        # Terms / Privacy consent checkboxes & acknowledgment radios
        if any(tok in q for tok in (" agree ", " consent ", " terms ", " privacy ", " certify ", " acknowledge ", " declaration ")):
            if field_type == "checkbox":
                return ResolvedField("true", 0.90, "defaults")
            if field_type in ("radio", "select", "listbox") and options:
                for positive in ("Yes", "I agree", "Agree", "Accept", "I acknowledge", "True"):
                    matched = self._match_option(positive, options)
                    if matched != positive or positive.lower() in [o.strip().lower() for o in options]:
                        return ResolvedField(matched, 0.88, "defaults")

        # 3. Saved Q&A Knowledge Base
        qa_entry, qa_score = self.db.find_best_qa_match(label)
        if qa_entry and (qa_score >= 0.72 or (options and qa_score >= 0.62)):
            matched_val = self._match_option(qa_entry.answer, options) if options else qa_entry.answer
            if not options or matched_val in options:
                return ResolvedField(matched_val, max(qa_score, 0.80) if options else qa_score, "qa_bank")

        return ResolvedField("", 0.0, "none")

    async def resolve_batch(
        self,
        questions: list[dict[str, Any]],
        confidence_threshold: float = 0.78,
    ) -> tuple[dict[str, ResolvedField], list[PendingQuestion]]:
        resolved: dict[str, ResolvedField] = {}
        unresolved_for_llm: list[dict[str, Any]] = []

        for q in questions:
            fid = q["field_id"]
            label = q["label"]
            ftype = q.get("field_type", "text")
            options = q.get("options") or []
            res = self.resolve_rule_based(fid, label, ftype, options)
            if res.confidence >= confidence_threshold and (res.value != "" or not q.get("required", True)):
                resolved[fid] = res
            else:
                unresolved_for_llm.append(q)

        # Try LLM for remaining questions if configured
        if unresolved_for_llm and self.llm and self.llm.is_configured:
            llm_answers = await self._ask_llm_questions(unresolved_for_llm)
            remaining_after_llm: list[dict[str, Any]] = []
            for q in unresolved_for_llm:
                fid = q["field_id"]
                item = llm_answers.get(fid)
                if item and item.confidence >= confidence_threshold and item.value.strip():
                    val = self._match_option(item.value, q.get("options") or [])
                    resolved[fid] = ResolvedField(val, item.confidence, "llm")
                else:
                    remaining_after_llm.append(q)
                    if item:
                        resolved[fid] = item
            unresolved_for_llm = remaining_after_llm

        pending: list[PendingQuestion] = []
        for q in unresolved_for_llm:
            if not q.get("required", True):
                continue
            fid = q["field_id"]
            suggestion = resolved.get(fid)
            pending.append(
                PendingQuestion(
                    field_id=fid,
                    label=q["label"],
                    field_type=q.get("field_type", "text"),
                    required=True,
                    options=q.get("options") or [],
                    suggested_answer=suggestion.value if suggestion else "",
                    confidence=suggestion.confidence if suggestion else 0.0,
                )
            )
        return resolved, pending

    async def _ask_llm_questions(self, questions: list[dict[str, Any]]) -> dict[str, ResolvedField]:
        system_prompt = (
            "You fill job application screening questions strictly based on the candidate's Master Profile. "
            "Never fabricate credentials, years of experience, or personal attributes not in the profile. "
            "If a question cannot be answered truthfully from the profile (e.g., unknown salary, specific license number, or sensitive unknown requirement), "
            "set confidence below 0.45 so the user is asked. "
            "Return JSON: {\"answers\": {\"<field_id>\": {\"value\": \"...\", \"confidence\": 0.0-1.0}}}."
        )
        compact_questions = [
            {
                "field_id": q["field_id"],
                "label": q["label"],
                "field_type": q.get("field_type", "text"),
                "required": q.get("required", True),
                "options": (q.get("options") or [])[:25],
            }
            for q in questions[:25]
        ]
        user_prompt = (
            f"Target Job: {self.job_title} at {self.company}\n"
            f"Job Summary: {self.job_description[:2500]}\n\n"
            f"Candidate Profile:\n{self.profile.model_dump_json(exclude={'base_resume_raw_text'})[:6500]}\n\n"
            f"Questions:\n{json.dumps(compact_questions, indent=2)}"
        )
        out: dict[str, ResolvedField] = {}
        try:
            resp = await self.llm.complete_json(system_prompt=system_prompt, user_prompt=user_prompt)
            raw_answers = (resp or {}).get("answers") or {}
            for fid, payload in raw_answers.items():
                if isinstance(payload, dict):
                    val = str(payload.get("value") or "").strip()
                    conf = float(payload.get("confidence") or 0.0)
                    out[fid] = ResolvedField(val, max(0.0, min(1.0, conf)), "llm")
        except Exception:
            pass
        return out

    @staticmethod
    def _match_option(target: str, options: list[str]) -> str:
        if not options or not target:
            return target
        t_low = target.strip().lower()
        for opt in options:
            if opt.strip().lower() == t_low:
                return opt

        # Dial code matching (e.g. "+91" -> "India (+91)")
        if t_low.startswith("+") and re.fullmatch(r"\+\d{1,4}", t_low):
            wrapped = f"({t_low})"
            for opt in options:
                o_low = opt.strip().lower()
                if wrapped in o_low or o_low.endswith(t_low) or f" {t_low}" in o_low:
                    return opt

        # Numeric value matching against range options (e.g., "0" -> "0-1 LPA", "0-1 Year")
        if re.fullmatch(r"\d+(?:\.\d+)?", t_low):
            num_val = float(t_low)
            for opt in options:
                rng = re.search(r"(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)", opt)
                if rng:
                    lo, hi = float(rng.group(1)), float(rng.group(2))
                    if lo <= num_val <= hi:
                        return opt
                if num_val == 0 and any(tok in opt.lower() for tok in ("fresher", "none", "not applicable", "0 year")):
                    return opt

        # Common education degree equivalence matching (prefer generic options without unrelated country qualifiers)
        norm_t = f" {normalize_question(target)} "
        degree_groups = (
            (" bachelor ", " bachelors ", " bachelor s ", " bachelor s degree ", " b tech ", " btech ", " b e ", " be ", " b sc ", " bsc ", " undergraduate "),
            (" master ", " masters ", " master s ", " master s degree ", " m tech ", " mtech ", " m e ", " me ", " m sc ", " msc ", " postgraduate "),
            (" diploma ", " associate "),
            (" phd ", " doctorate ", " doctoral "),
        )
        for group in degree_groups:
            if any(tok in norm_t for tok in group):
                candidates = [
                    opt for opt in options if any(tok in f" {normalize_question(opt)} " for tok in group)
                ]
                if candidates:
                    candidates.sort(
                        key=lambda opt: (
                            1 if ("(" in opt and "(" not in target) else 0,
                            0 if any(p in opt.lower() for p in ("bachelor's", "bachelor degree", "bachelor of", "master's", "master degree")) else 1,
                            len(opt),
                        )
                    )
                    return candidates[0]

        # Prefer whole-word boundary matches before substring (avoids "india" matching "british indian...")
        word_re = re.compile(rf"\b{re.escape(t_low)}\b")
        for opt in options:
            if word_re.search(opt.strip().lower()):
                return opt

        for opt in options:
            o_low = opt.strip().lower()
            if t_low in o_low or o_low in t_low:
                return opt
        if t_low in {"yes", "true", "1"}:
            for opt in options:
                if opt.strip().lower().startswith("yes"):
                    return opt
        if t_low in {"no", "false", "0"}:
            for opt in options:
                if opt.strip().lower().startswith("no"):
                    return opt
        return target


async def extract_job_details(page: Page, url: str) -> tuple[str, str, str, str]:
    """Extract (title, company, location, job_description) from the loaded page."""
    html = await page.content()
    soup = BeautifulSoup(html, "html.parser")

    title = ""
    company = ""
    location = ""
    description = ""

    # 1. Check JSON-LD JobPosting schema
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(script.string or "{}")
            items = data if isinstance(data, list) else [data]
            for item in items:
                if isinstance(item, dict) and item.get("@type") == "JobPosting":
                    title = title or str(item.get("title") or "").strip()
                    org = item.get("hiringOrganization")
                    if isinstance(org, dict):
                        company = company or str(org.get("name") or "").strip()
                    loc = item.get("jobLocation")
                    if isinstance(loc, dict):
                        addr = loc.get("address") or {}
                        if isinstance(addr, dict):
                            location = location or ", ".join(
                                str(x) for x in [addr.get("addressLocality"), addr.get("addressRegion"), addr.get("addressCountry")] if x
                            )
                    raw_desc = str(item.get("description") or "").strip()
                    if raw_desc:
                        description = BeautifulSoup(raw_desc, "html.parser").get_text("\n", strip=True)
        except Exception:
            continue

    # 2. Workday specific selectors
    wd_title = soup.select_one('[data-automation-id="jobPostingHeader"]')
    if wd_title and not title:
        title = wd_title.get_text(" ", strip=True)
    wd_desc = soup.select_one('[data-automation-id="jobPostingDescription"]')
    if wd_desc:
        description = wd_desc.get_text("\n", strip=True)
    wd_loc = soup.select_one('[data-automation-id="locations"]')
    if wd_loc and not location:
        location = wd_loc.get_text(" ", strip=True)

    # 3. Greenhouse / Lever / Ashby / MS Forms / generic selectors
    if not title:
        for hdr_sel in ('[data-automation-id="formTitle"]', '[role="heading"][aria-level="1"]', "h1"):
            hdr = soup.select_one(hdr_sel)
            if hdr and hdr.get_text(" ", strip=True):
                title = hdr.get_text(" ", strip=True)
                break
        if not title and soup.title:
            raw_title = soup.title.get_text(" ", strip=True)
            title = re.split(r"\s+\|\s+|\s+-\s+|\s+–\s+", raw_title)[0].strip()

    if not company:
        og_site = soup.find("meta", attrs={"property": "og:site_name"})
        if og_site and og_site.get("content"):
            company = str(og_site["content"]).strip()
        elif "myworkdayjobs.com" in url.lower() or "avature.net" in url.lower():
            host = url.split("//")[-1].split("/")[0]
            company = host.split(".")[0].replace("-", " ").title()
        elif "greenhouse.io" in url.lower() or "lever.co" in url.lower() or "ashbyhq.com" in url.lower():
            parts = [p for p in url.split("//")[-1].split("/") if p]
            if len(parts) >= 2:
                company = parts[1].replace("-", " ").title()

    if not description:
        for sel in ["#content", ".posting-page", ".section-wrapper", "main", "article"]:
            node = soup.select_one(sel)
            if node:
                clone = BeautifulSoup(str(node), "html.parser")
                for form_el in clone.find_all("form"):
                    form_el.decompose()
                txt = clone.get_text("\n", strip=True)
                if len(txt) > 40:
                    description = txt
                    break
        if not description and soup.body:
            clone = BeautifulSoup(str(soup.body), "html.parser")
            for form_el in clone.find_all("form"):
                form_el.decompose()
            description = clone.get_text("\n", strip=True)

    return title[:180], company[:120], location[:120], description[:18000]


async def save_screenshot(
    page: Page,
    job_id: str,
    tag: str,
    full_page: bool = False,
    db: Optional[Database] = None,
) -> str:
    SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    clean_tag = re.sub(r"[^a-zA-Z0-9_-]+", "_", tag)
    filename = f"{job_id}_{clean_tag}.png"
    target = SCREENSHOTS_DIR / filename
    try:
        png_bytes = await page.screenshot(type="png", full_page=full_page)
        target.write_bytes(png_bytes)
        if db is not None:
            db.save_screenshot_bytes(filename, png_bytes)
        return filename
    except Exception:
        return ""


async def find_first_visible(page: Page, selector: str) -> Optional[Any]:
    """Return the first visible Playwright locator matching selector, skipping hidden DOM nodes."""
    locs = page.locator(selector)
    try:
        count = await locs.count()
    except Exception:
        return None
    for idx in range(count):
        cand = locs.nth(idx)
        try:
            if await cand.is_visible(timeout=150):
                return cand
        except Exception:
            continue
    return None


async def eval_with_nav_retry(page: Page, script: str, arg: Any = None, retries: int = 2) -> Any:
    """Run page.evaluate safely even if a transient reload/navigation destroys context once."""
    for attempt in range(retries + 1):
        try:
            return await page.evaluate(script) if arg is None else await page.evaluate(script, arg)
        except Exception as exc:
            msg = str(exc).lower()
            if attempt < retries and ("execution context" in msg or "cannot find context" in msg or "navigation" in msg):
                await page.wait_for_timeout(900)
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=8000)
                except Exception:
                    pass
                continue
            raise


async def dismiss_cookie_banners(page: Page) -> None:
    """Dismiss visible cookie consent overlays and wait cleanly for any delayed consent-triggered reload."""
    button_labels = [
        "Agree to necessary",
        "Accept necessary",
        "Necessary only",
        "Reject non-essential",
        "Reject all",
        "Accept all cookies",
        "Agree to all",
        "Accept cookies",
        "Got it",
    ]
    for label in button_labels:
        try:
            clicked = await eval_with_nav_retry(
                page,
                """(lbl) => {
                    const targetLow = lbl.toLowerCase();
                    const isVis = (el) => {
                        const s = window.getComputedStyle(el);
                        const r = el.getBoundingClientRect();
                        return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 10 && r.height > 10;
                    };
                    const buttons = Array.from(document.querySelectorAll('button, a[role="button"]'));
                    for (const btn of buttons) {
                        if (!isVis(btn)) continue;
                        const txt = (btn.innerText || '').trim().toLowerCase();
                        if (txt !== targetLow) continue;
                        let ancestor = btn.parentElement;
                        for (let depth = 0; depth < 6 && ancestor && ancestor !== document.body; depth++) {
                            const boxText = (ancestor.innerText || '').toLowerCase();
                            if (boxText.includes('cookie') && boxText.length < 1500) {
                                btn.click();
                                return true;
                            }
                            ancestor = ancestor.parentElement;
                        }
                    }
                    return false;
                }""",
                label,
            )
            if clicked:
                # Some portals (e.g., Avature CookieBanner) POST consent then trigger window.location.reload() ~1s later.
                # Listen briefly for load/navigation so we finish reloading before scanning DOM.
                reload_fired = False

                def _on_load() -> None:
                    nonlocal reload_fired
                    reload_fired = True

                try:
                    page.once("load", _on_load)
                except Exception:
                    pass
                for _ in range(7):
                    await page.wait_for_timeout(400)
                    if reload_fired:
                        break
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=10000)
                except Exception:
                    pass
                await page.wait_for_timeout(450)
                return
        except Exception:
            continue


async def try_click_apply_button(page: Page, log_fn: Callable[[str, str], None]) -> bool:
    """If the page shows a job listing instead of the form, click Apply / Apply Manually."""
    try:
        has_form = await eval_with_nav_retry(
            page,
            """() => {
                const inputs = document.querySelectorAll('input[type="file"], input[type="email"], input[name*="first" i], [data-automation-id="bottom-navigation-next-button"]');
                return Array.from(inputs).some(el => el.offsetWidth > 0 || el.offsetHeight > 0);
            }""",
        )
    except Exception:
        return False
    if has_form:
        return False

    selectors = [
        '[data-automation-id="adventureButton"]',
        'a[data-automation-id="applyManually"]',
        'button[data-automation-id="applyManually"]',
        'a:has-text("Apply Manually")',
        'button:has-text("Apply Manually")',
        'a:has-text("Apply Now")',
        'button:has-text("Apply Now")',
        'a:has-text("Apply for this job")',
        'button:has-text("Apply for this job")',
        'a:has-text("Apply")',
        'button:has-text("Apply")',
    ]
    for sel in selectors:
        try:
            loc = await find_first_visible(page, sel)
            if loc is not None:
                btn_text = (await loc.inner_text()).strip()
                btn_low = btn_text.lower()
                if len(btn_text) <= 40 and not any(bad in btn_low for bad in ("linkedin", "sign in", "log in")):
                    log_fn("info", f"Clicking '{btn_text}' to open application form...")
                    await loc.click()
                    await page.wait_for_timeout(1500)
                    try:
                        await page.wait_for_load_state("domcontentloaded", timeout=8000)
                    except Exception:
                        pass
                    # Workday or Avature often opens a modal/chooser asking Apply Manually or Upload From Computer
                    chooser = await find_first_visible(
                        page,
                        '[data-automation-id="applyManually"], a:has-text("Apply Manually"), button:has-text("Apply Manually"), '
                        'a:has-text("Upload From Computer"), button:has-text("Upload From Computer"), '
                        'a:has-text("Upload Resume"), button:has-text("Upload Resume")',
                    )
                    if chooser is not None:
                        chooser_txt = (await chooser.inner_text()).strip()
                        log_fn("info", f"Selecting '{chooser_txt}' on application method step...")
                        await chooser.click()
                        await page.wait_for_timeout(1500)
                        try:
                            await page.wait_for_load_state("domcontentloaded", timeout=8000)
                        except Exception:
                            pass
                    return True
        except Exception:
            continue

    # Also check intermediate method-chooser pages (e.g., Avature ApplicationMethods)
    chooser_selectors = [
        'a:has-text("Upload From Computer")',
        'button:has-text("Upload From Computer")',
        'a:has-text("Upload Resume")',
        'button:has-text("Upload Resume")',
        'a:has-text("Fill Manually")',
        'button:has-text("Fill Manually")',
    ]
    for sel in chooser_selectors:
        try:
            loc = await find_first_visible(page, sel)
            if loc is not None:
                btn_text = (await loc.inner_text()).strip()
                if len(btn_text) <= 45:
                    log_fn("info", f"Clicking '{btn_text}' to open application inputs...")
                    await loc.click()
                    await page.wait_for_timeout(1500)
                    return True
        except Exception:
            continue
    return False
