from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path
from typing import Any, Optional

from playwright.async_api import BrowserContext, Page, Playwright, async_playwright

from backend.automation.base import FieldResolver, dismiss_cookie_banners, extract_job_details, find_first_visible, save_screenshot, try_click_apply_button
from backend.automation.detector import detect_auth_mode, detect_captcha_or_block, detect_login_wall, detect_platform
from backend.automation.generic_ats import run_generic_ats_flow
from backend.automation.workday import AutomationOutcome, _wait_for_workday_ready, run_workday_flow
from backend.config import BROWSER_PROFILE_DIR, RESUMES_DIR, TAILORED_DIR, is_cloud_mode
from backend.database import Database
from backend.latex_engine import compile_latex_to_pdf, tailor_latex_deterministic, tailor_latex_resume
from backend.llm_client import LLMClient
from backend.models import JobLogEntry, JobRecord, JobStatus, QAEntry
from backend.resume_engine import (
    compute_match_score,
    generate_resume_pdf,
    render_resume_html,
    save_tailored_docx,
    tailor_resume,
)


def _slugify(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip().lower()).strip("-")
    return cleaned[:40] or "job"


class AutomationManager:
    """Coordinates persistent Playwright context, sequential job queue, pause/resume, and SSE events."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self._queue: asyncio.Queue[tuple[str, dict[str, str], Optional[bool]]] = asyncio.Queue()
        self._worker_task: Optional[asyncio.Task[None]] = None
        self._playwright: Optional[Playwright] = None
        self._context: Optional[BrowserContext] = None
        self._context_headless: Optional[bool] = None
        self._paused_pages: dict[str, Page] = {}
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._lock = asyncio.Lock()

    def start(self) -> None:
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._worker_loop())

    async def shutdown(self) -> None:
        if self._worker_task and not self._worker_task.done():
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
        await self._close_browser_context()

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=100)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    def _broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        dead: list[asyncio.Queue[dict[str, Any]]] = []
        for q in self._subscribers:
            try:
                q.put_nowait({"type": event_type, "data": payload})
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self._subscribers.discard(q)

    def _emit_job(self, job: JobRecord) -> JobRecord:
        saved = self.db.save_job(job)
        self._broadcast("job_updated", saved.model_dump())
        return saved

    async def enqueue_job(
        self,
        job_id: str,
        user_answers: Optional[dict[str, str]] = None,
        auto_submit_override: Optional[bool] = None,
    ) -> None:
        await self._queue.put((job_id, user_answers or {}, auto_submit_override))

    async def cancel_job(self, job_id: str) -> Optional[JobRecord]:
        page = self._paused_pages.pop(job_id, None)
        if page:
            try:
                await page.close()
            except Exception:
                pass
        job = self.db.get_job(job_id)
        if job and job.status not in (JobStatus.SUBMITTED, JobStatus.CANCELLED):
            job.status = JobStatus.CANCELLED
            job.pause_reason = ""
            job.logs.append(JobLogEntry(level="warning", message="Job cancelled by user."))
            return self._emit_job(job)
        return job

    async def _ensure_context(self, headless: bool, use_system_chrome: bool, slow_mo_ms: int) -> BrowserContext:
        effective_headless = True if is_cloud_mode() else headless
        if self._context is not None and self._context_headless == effective_headless:
            try:
                _ = self._context.pages
                if self._context.browser is None or self._context.browser.is_connected():
                    return self._context
            except Exception:
                pass
        await self._close_browser_context()

        self._playwright = await async_playwright().start()
        BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        chrome_exists = os.path.exists(r"C:\Program Files\Google\Chrome\Application\chrome.exe")

        args = ["--disable-blink-features=AutomationControlled"]
        if is_cloud_mode() or os.name != "nt":
            args.extend([
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--disable-extensions",
                "--disable-background-networking",
            ])

        launch_kwargs: dict[str, Any] = {
            "user_data_dir": str(BROWSER_PROFILE_DIR),
            "headless": effective_headless,
            "slow_mo": max(0, slow_mo_ms),
            "viewport": {"width": 1360, "height": 880},
            "args": args,
        }
        if use_system_chrome and chrome_exists and not is_cloud_mode():
            launch_kwargs["channel"] = "chrome"

        try:
            self._context = await self._playwright.chromium.launch_persistent_context(**launch_kwargs)
        except Exception:
            launch_kwargs.pop("channel", None)
            self._context = await self._playwright.chromium.launch_persistent_context(**launch_kwargs)
        self._context_headless = effective_headless
        return self._context

    async def _close_browser_context(self) -> None:
        for p in list(self._paused_pages.values()):
            try:
                await p.close()
            except Exception:
                pass
        self._paused_pages.clear()
        if self._context is not None:
            try:
                await self._context.close()
            except Exception:
                pass
            self._context = None
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:
                pass
            self._playwright = None
        self._context_headless = None

    async def _worker_loop(self) -> None:
        while True:
            job_id, user_answers, auto_submit_override = await self._queue.get()
            try:
                await self._execute_job(job_id, user_answers, auto_submit_override)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                job = self.db.get_job(job_id)
                if job:
                    err_shot = ""
                    try:
                        paused_pg = self._paused_pages.get(job_id)
                        if paused_pg and not paused_pg.is_closed():
                            err_shot = await save_screenshot(paused_pg, job_id, "error", full_page=True, db=self.db)
                        elif self._context and self._context.pages:
                            last_pg = self._context.pages[-1]
                            if not last_pg.is_closed():
                                err_shot = await save_screenshot(last_pg, job_id, "error", full_page=True, db=self.db)
                    except Exception:
                        pass
                    job.status = JobStatus.FAILED
                    job.error_message = str(exc)
                    if err_shot:
                        job.screenshot_path = err_shot
                    job.logs.append(JobLogEntry(level="error", message=f"Unexpected runner error: {exc}"))
                    self._emit_job(job)
            finally:
                self._queue.task_done()

    async def _execute_job(
        self,
        job_id: str,
        user_answers: dict[str, str],
        auto_submit_override: Optional[bool],
    ) -> None:
        async with self._lock:
            job = self.db.get_job(job_id)
            if not job or job.status == JobStatus.CANCELLED:
                return

            settings = self.db.get_settings()
            profile = self.db.get_profile()
            llm = LLMClient(settings)
            effective_auto_submit = job.auto_submit if auto_submit_override is None else auto_submit_override

            def log(level: str, msg: str) -> None:
                latest = self.db.get_job(job_id)
                if not latest:
                    return
                latest.logs.append(JobLogEntry(level=level, message=msg))
                self._emit_job(latest)

            # Reuse paused browser tab if still open
            page = self._paused_pages.pop(job_id, None)
            is_resumed_page = page is not None and not page.is_closed()

            context = await self._ensure_context(
                headless=settings.headless,
                use_system_chrome=settings.use_system_chrome,
                slow_mo_ms=settings.slow_mo_ms,
            )

            if not is_resumed_page:
                try:
                    page = await context.new_page()
                except Exception:
                    await self._close_browser_context()
                    context = await self._ensure_context(
                        headless=settings.headless,
                        use_system_chrome=settings.use_system_chrome,
                        slow_mo_ms=settings.slow_mo_ms,
                    )
                    page = await context.new_page()
                job.status = JobStatus.SCRAPING
                job.pause_reason = ""
                job.pending_questions = []
                job.error_message = ""
                job.logs.append(JobLogEntry(level="info", message=f"Opening job link: {job.url}"))
                self._emit_job(job)

                try:
                    await page.goto(job.url, wait_until="domcontentloaded", timeout=35000)
                    await page.wait_for_timeout(1500)
                    if detect_platform(page.url, "") == "Workday":
                        await _wait_for_workday_ready(page, timeout_ms=7000)
                except Exception as exc:
                    shot = await save_screenshot(page, job_id, "nav_error")
                    await page.close()
                    job.status = JobStatus.FAILED
                    job.screenshot_path = shot or job.screenshot_path
                    job.error_message = f"Failed to load URL: {exc}"
                    job.logs.append(JobLogEntry(level="error", message=job.error_message))
                    self._emit_job(job)
                    return

                html = await page.content()
                platform = detect_platform(page.url, html)
                title, company, location, jd = await extract_job_details(page, page.url)

                job = self.db.get_job(job_id) or job
                job.platform = platform
                job.title = title or job.title or "Role from Career Link"
                job.company = company or job.company
                job.location = location or job.location
                job.job_description = jd
                job.logs.append(
                    JobLogEntry(
                        level="info",
                        message=f"Detected {platform}: '{job.title}'{f' at {job.company}' if job.company else ''}.",
                    )
                )
                self._emit_job(job)

            # Tailor or build resume if not already generated for this job
            job = self.db.get_job(job_id) or job
            resume_pdf_path: Optional[Path] = (
                Path(job.tailored_resume_pdf_path) if job.tailored_resume_pdf_path else None
            )
            if resume_pdf_path and not resume_pdf_path.exists():
                cached_job_pdf = self.db.get_job_resume_pdf(job.id)
                if cached_job_pdf:
                    TAILORED_DIR.mkdir(parents=True, exist_ok=True)
                    restored = TAILORED_DIR / resume_pdf_path.name
                    restored.write_bytes(cached_job_pdf)
                    resume_pdf_path = restored
                    job.tailored_resume_pdf_path = str(restored)
                    self._emit_job(job)

            if not resume_pdf_path or not resume_pdf_path.exists():
                job.status = JobStatus.TAILORING
                job.logs.append(JobLogEntry(level="info", message="Analyzing job description & preparing resume..."))
                self._emit_job(job)

                slug = _slugify(f"{job.company}_{job.title}")
                base_name = f"{job.id}_{slug}"
                TAILORED_DIR.mkdir(parents=True, exist_ok=True)
                json_path = TAILORED_DIR / f"{base_name}.json"
                pdf_path = TAILORED_DIR / f"{base_name}.pdf"
                docx_path = TAILORED_DIR / f"{base_name}.docx"
                tex_path = TAILORED_DIR / f"{base_name}.tex"

                # Recover stored Master PDF bytes if present
                master_pdf_bytes: Optional[bytes] = self.db.get_master_resume_pdf()
                if master_pdf_bytes is None and profile.base_resume_filename:
                    cand_master = RESUMES_DIR / Path(profile.base_resume_filename).name
                    if cand_master.exists() and cand_master.suffix.lower() == ".pdf":
                        master_pdf_bytes = cand_master.read_bytes()

                tailored = None
                source_mode = ""
                saved_tex_path: Optional[str] = None
                pending_warnings: list[str] = []

                if not job.tailor_resume:
                    score, matched, missing = compute_match_score(profile, job.job_description, job.title, company=job.company)
                    tailored = await tailor_resume(
                        profile=profile,
                        job_title="",
                        company="",
                        job_description="",
                        llm=None,
                    )
                    tailored.match_score = score
                    tailored.matched_keywords = matched
                    tailored.missing_keywords = missing

                    if master_pdf_bytes:
                        pdf_path.write_bytes(master_pdf_bytes)
                        self.db.save_job_resume_pdf(job.id, master_pdf_bytes)
                        if profile.base_resume_latex.strip():
                            tex_path.write_text(profile.base_resume_latex, encoding="utf-8")
                            self.db.save_job_resume_tex(job.id, profile.base_resume_latex)
                            saved_tex_path = str(tex_path)
                        tailored.tailoring_notes = [
                            f"Used exact Master Resume PDF ({profile.base_resume_filename or 'master_resume.pdf'}) without tailoring."
                        ]
                        source_mode = "master_pdf"
                    elif profile.base_resume_latex.strip():
                        ok, err, compiler = compile_latex_to_pdf(profile.base_resume_latex, pdf_path)
                        if ok:
                            tex_path.write_text(profile.base_resume_latex, encoding="utf-8")
                            self.db.save_job_resume_tex(job.id, profile.base_resume_latex)
                            self.db.save_job_resume_pdf(job.id, pdf_path.read_bytes())
                            saved_tex_path = str(tex_path)
                            tailored.tailoring_notes = [f"Compiled Master LaTeX resume ({compiler}) without keyword changes."]
                            source_mode = "master_pdf"
                        else:
                            tailored.tailoring_notes = [f"Master LaTeX compile skipped ({err}); used HTML PDF fallback."]
                    else:
                        tailored.tailoring_notes = ["No uploaded Master PDF found; generated PDF from Master Profile."]

                elif profile.base_resume_latex.strip():
                    # LaTeX-backed tailoring path
                    tailored_tex, tailored = await tailor_latex_resume(
                        base_tex=profile.base_resume_latex,
                        profile=profile,
                        job_title=job.title,
                        company=job.company,
                        job_description=job.job_description,
                        llm=llm,
                    )
                    ok, compile_err, compiler = compile_latex_to_pdf(tailored_tex, pdf_path)
                    if not ok:
                        cached_compiled = self.db.get_compiled_tex_pdf(tailored_tex)
                        if cached_compiled:
                            pdf_path.write_bytes(cached_compiled)
                            compiler = "cached-pdflatex"
                            ok = True
                    if not ok and llm and llm.is_configured:
                        # Retry deterministic LaTeX if LLM-edited LaTeX failed compilation
                        det_tex, det_notes = tailor_latex_deterministic(
                            profile.base_resume_latex, profile, job.title, job.company, job.job_description
                        )
                        ok_det, err_det, compiler = compile_latex_to_pdf(det_tex, pdf_path)
                        if ok_det:
                            tailored_tex = det_tex
                            tailored.tailoring_notes = det_notes
                            ok = True
                        else:
                            compile_err = err_det
                    if not ok:
                        # Try unmodified Master LaTeX before falling back
                        ok_orig, _err_orig, compiler = compile_latex_to_pdf(profile.base_resume_latex, pdf_path)
                        if ok_orig:
                            tailored_tex = profile.base_resume_latex
                            tailored.tailoring_notes = [f"Used original Master LaTeX compile fallback ({compile_err})."]
                            ok = True

                    tex_path.write_text(tailored_tex, encoding="utf-8")
                    self.db.save_job_resume_tex(job.id, tailored_tex)
                    saved_tex_path = str(tex_path)

                    if ok:
                        pdf_bytes_out = pdf_path.read_bytes()
                        self.db.save_job_resume_pdf(job.id, pdf_bytes_out)
                        self.db.save_compiled_tex_pdf(tailored_tex, pdf_bytes_out)
                        source_mode = "latex_tailored"
                    elif master_pdf_bytes:
                        pdf_path.write_bytes(master_pdf_bytes)
                        self.db.save_job_resume_pdf(job.id, master_pdf_bytes)
                        source_mode = "master_pdf"
                        pending_warnings.append(
                            f"LaTeX compiler unavailable or errored ({compile_err}); prepared tailored .tex & used Master PDF fallback."
                        )
                    else:
                        pending_warnings.append(
                            f"LaTeX compile failed ({compile_err}); falling back to HTML resume PDF."
                        )
                else:
                    tailored = await tailor_resume(
                        profile=profile,
                        job_title=job.title,
                        company=job.company,
                        job_description=job.job_description,
                        llm=llm,
                    )

                assert tailored is not None
                tailored_json = tailored.model_dump_json(indent=2)
                json_path.write_text(tailored_json, encoding="utf-8")
                self.db.save_tailored_artifact(job.id, tailored_json)

                if not source_mode:
                    html_resume = render_resume_html(profile, tailored)
                    await generate_resume_pdf(
                        html_resume,
                        pdf_path,
                        use_system_chrome=settings.use_system_chrome,
                        browser_context=context if is_cloud_mode() else None,
                    )
                    self.db.save_job_resume_pdf(job.id, pdf_path.read_bytes())
                    source_mode = "html_generated"

                save_tailored_docx(profile, tailored, docx_path)

                job = self.db.get_job(job_id) or job
                job.match_score = tailored.match_score
                job.matched_keywords = tailored.matched_keywords
                job.missing_keywords = tailored.missing_keywords
                job.tailoring_notes = tailored.tailoring_notes
                job.tailored_resume_json_path = str(json_path)
                job.tailored_resume_pdf_path = str(pdf_path)
                job.tailored_resume_tex_path = saved_tex_path
                job.resume_source_mode = source_mode
                for warn_msg in pending_warnings:
                    job.logs.append(JobLogEntry(level="warning", message=warn_msg))
                mode_label = (
                    "Exact Master PDF"
                    if source_mode == "master_pdf"
                    else ("LaTeX Tailored PDF" if source_mode == "latex_tailored" else "Tailored Resume PDF")
                )
                job.logs.append(
                    JobLogEntry(
                        level="success",
                        message=f"Prepared {mode_label} ({tailored.match_score}% JD keyword match).",
                    )
                )
                self._emit_job(job)
                resume_pdf_path = pdf_path

            # Move into form-filling stage
            job = self.db.get_job(job_id) or job
            job.status = JobStatus.FILLING
            job.pause_reason = ""
            job.pending_questions = []
            job.logs.append(JobLogEntry(level="info", message=f"Running {job.platform} application form filler..."))
            self._emit_job(job)

            merged_answers = {**(job.saved_answers or {}), **(user_answers or {})}
            resolver = FieldResolver(
                profile=profile,
                db=self.db,
                llm=llm,
                user_answers=merged_answers,
                job_title=job.title,
                company=job.company,
                job_description=job.job_description,
            )

            assert page is not None
            if not is_resumed_page and job.platform != "Workday":
                for nav_attempt in range(2):
                    try:
                        await dismiss_cookie_banners(page)
                        pages_before = len(context.pages)
                        await try_click_apply_button(page, log)
                        await page.wait_for_timeout(1200)
                        if len(context.pages) > pages_before:
                            newest = context.pages[-1]
                            if not newest.is_closed() and newest.url and newest.url != "about:blank":
                                page = newest
                                try:
                                    await page.wait_for_load_state("domcontentloaded", timeout=15000)
                                except Exception:
                                    pass
                        new_platform = detect_platform(page.url, "")
                        if new_platform != job.platform and new_platform != "Career Portal":
                            job = self.db.get_job(job_id) or job
                            job.platform = new_platform
                            job.logs.append(JobLogEntry(level="info", message=f"Application redirected to {new_platform}."))
                            self._emit_job(job)
                        break
                    except Exception as exc:
                        if nav_attempt == 0 and "execution context" in str(exc).lower():
                            await page.wait_for_timeout(1200)
                            try:
                                await page.wait_for_load_state("domcontentloaded", timeout=8000)
                            except Exception:
                                pass
                            continue
                        raise

            if job.platform == "Workday":
                outcome: AutomationOutcome = await run_workday_flow(
                    page=page,
                    job_id=job.id,
                    profile=profile,
                    resolver=resolver,
                    resume_pdf_path=resume_pdf_path,
                    auto_submit=effective_auto_submit,
                    confidence_threshold=settings.confidence_threshold,
                    log_fn=log,
                )
            else:
                outcome = await run_generic_ats_flow(
                    page=page,
                    job_id=job.id,
                    profile=profile,
                    resolver=resolver,
                    resume_pdf_path=resume_pdf_path,
                    auto_submit=effective_auto_submit,
                    confidence_threshold=settings.confidence_threshold,
                    log_fn=log,
                )

            job = self.db.get_job(job_id) or job
            job.status = outcome.status
            job.pause_reason = outcome.pause_reason
            job.pending_questions = outcome.pending_questions
            if outcome.filled_summary:
                job.filled_summary = {**job.filled_summary, **outcome.filled_summary}
            if outcome.pre_submit_screenshot_path:
                job.pre_submit_screenshot_path = outcome.pre_submit_screenshot_path
            if outcome.screenshot_path:
                job.screenshot_path = outcome.screenshot_path
            if outcome.submitted_url:
                job.submitted_url = outcome.submitted_url
            if outcome.error_message:
                job.error_message = outcome.error_message

            self._emit_job(job)

            if outcome.status in (JobStatus.WAITING_USER, JobStatus.READY_TO_SUBMIT):
                # Keep browser tab open so user can inspect/solve CAPTCHA/login and click Resume
                self._paused_pages[job_id] = page
            else:
                try:
                    await page.close()
                except Exception:
                    pass
                if is_cloud_mode() and not self._paused_pages and self._queue.empty():
                    await self._close_browser_context()

    def save_resume_answers_to_qa_bank(
        self,
        job: JobRecord,
        answers: dict[str, str],
        save_to_qa_bank: bool,
    ) -> None:
        if not save_to_qa_bank or not answers:
            return
        pending_by_id = {pq.field_id: pq for pq in job.pending_questions}
        for key, val in answers.items():
            clean_val = str(val).strip()
            if not clean_val:
                continue
            pq = pending_by_id.get(key)
            question_text = (pq.label if pq else key).strip()
            if not question_text or re.fullmatch(r"aa_field_\d+", question_text):
                continue
            self.db.upsert_qa(
                QAEntry(
                    question_pattern=question_text,
                    answer=clean_val,
                    category="custom",
                )
            )

    async def get_paused_browser_status(self, job_id: str) -> dict[str, Any]:
        page = self._paused_pages.get(job_id)
        if not page or page.is_closed():
            return {
                "has_live_session": False,
                "current_url": "",
                "title": "",
                "is_login_wall": False,
                "auth_mode": "none",
                "has_captcha": False,
            }
        try:
            title = await page.title()
        except Exception:
            title = ""
        auth_mode = await detect_auth_mode(page)
        is_login = auth_mode in ("login", "register") or bool(await detect_login_wall(page))
        has_captcha = bool(await detect_captcha_or_block(page))
        return {
            "has_live_session": True,
            "current_url": page.url,
            "title": title,
            "is_login_wall": is_login,
            "auth_mode": auth_mode,
            "has_captcha": has_captcha,
        }

    async def capture_paused_screenshot(self, job_id: str) -> Optional[bytes]:
        page = self._paused_pages.get(job_id)
        if not page or page.is_closed():
            return None
        try:
            return await page.screenshot(type="png", full_page=False)
        except Exception:
            return None

    async def interact_paused_browser(
        self,
        job_id: str,
        action: str,
        x: Optional[float] = None,
        y: Optional[float] = None,
        text: str = "",
        key: str = "",
        delta_y: float = 400.0,
    ) -> dict[str, Any]:
        page = self._paused_pages.get(job_id)
        if not page or page.is_closed():
            raise RuntimeError("No active paused browser tab for this job.")

        viewport = page.viewport_size or {"width": 1360, "height": 880}
        if action == "click":
            if x is None or y is None or not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
                raise ValueError("Click coordinates must be normalized between 0.0 and 1.0.")
            px = int(round(x * viewport["width"]))
            py = int(round(y * viewport["height"]))
            await page.mouse.click(px, py)
            await page.wait_for_timeout(450)
        elif action == "type":
            if text:
                await page.keyboard.type(text, delay=25)
                await page.wait_for_timeout(250)
        elif action == "key":
            allowed_keys = {"Enter", "Tab", "Escape", "Backspace", "ArrowDown", "ArrowUp", "Space"}
            key_name = key if key in allowed_keys else "Enter"
            await page.keyboard.press(key_name)
            await page.wait_for_timeout(350)
        elif action == "scroll":
            await page.mouse.wheel(0, delta_y)
            await page.wait_for_timeout(250)

        shot = await save_screenshot(page, job_id, "remote_live", db=self.db)
        job = self.db.get_job(job_id)
        if job and shot:
            job.screenshot_path = shot
            self._emit_job(job)
        return {"ok": True, "current_url": page.url}

    async def signin_paused_browser(
        self,
        job_id: str,
        email: str,
        password: str,
        create_account: bool = False,
    ) -> dict[str, Any]:
        page = self._paused_pages.get(job_id)
        if not page or page.is_closed():
            raise RuntimeError("No active paused browser tab for this job.")
        clean_email = (email or "").strip()
        if not clean_email or not password:
            raise ValueError("Both email and password are required to sign in.")

        await dismiss_cookie_banners(page)

        # Handle multi-option Workday auth screen ('Sign in with Apple / Google / Sign in with email')
        email_chooser = await find_first_visible(
            page,
            'button:has-text("Sign in with email"), a:has-text("Sign in with email"), '
            'button:has-text("Continue with email"), a:has-text("Continue with email")',
        )
        if email_chooser is not None:
            try:
                await email_chooser.click()
                await page.wait_for_timeout(1200)
            except Exception:
                pass

        if create_account:
            ca_link = await find_first_visible(
                page,
                '[data-automation-id="createAccountLink"], button:has-text("Create Account"), a:has-text("Create Account"), '
                'a:has-text("Register"), button:has-text("Register"), a:has-text("Sign Up")',
            )
            if ca_link is not None:
                try:
                    await ca_link.click()
                    await page.wait_for_timeout(1000)
                except Exception:
                    pass

        detected_mode = await detect_auth_mode(page)
        effective_create = create_account or detected_mode == "register"

        # If portal shows registration fields alongside password (e.g. Avature /Register, Workday Create Account),
        # auto-populate First Name / Last Name / Phone from Master Profile cleanly before credentials.
        if effective_create:
            p = self.db.get_profile().personal
            profile_fill_map = [
                ('input[name*="first" i], input[id*="first" i]', p.first_name),
                ('input[name*="last" i], input[id*="last" i]', p.last_name),
                ('input[name*="phone" i], input[type="tel"]', p.phone),
            ]
            for sel, pval in profile_fill_map:
                if not pval:
                    continue
                ploc = await find_first_visible(page, sel)
                if ploc is not None:
                    try:
                        if not (await ploc.input_value()).strip():
                            await ploc.fill(pval)
                    except Exception:
                        pass

        email_selectors = [
            'input[data-automation-id="email"]:not([data-automation-id="beecatcher"])',
            'input[type="email"]:not([data-automation-id="beecatcher"])',
            'input#username:not([data-automation-id="beecatcher"])',
            'input[name*="email" i]:not([data-automation-id="beecatcher"])',
            'input[autocomplete="email"]:not([data-automation-id="beecatcher"])',
            'input[autocomplete="username"]:not([data-automation-id="beecatcher"])',
            'input[name*="user" i]:not([data-automation-id="beecatcher"])',
            'input[placeholder*="email" i]:not([data-automation-id="beecatcher"])',
            'input[placeholder*="username" i]:not([data-automation-id="beecatcher"])',
        ]
        email_loc = None
        for sel in email_selectors:
            email_loc = await find_first_visible(page, sel)
            if email_loc is not None:
                break
        if email_loc is None:
            shot = await save_screenshot(page, job_id, "signin_no_email", db=self.db)
            return {
                "ok": False,
                "signed_in": False,
                "verification_needed": False,
                "error_message": "Could not find an email or username input box on the current page. Check Live Browser below.",
                "current_url": page.url,
                "screenshot_path": shot,
            }

        await email_loc.click()
        await email_loc.fill(clean_email)
        await email_loc.dispatch_event("change")

        pw_locs = page.locator('input[data-automation-id="password"], input[type="password"]')
        pw_count = await pw_locs.count()
        filled_pw = 0
        for idx in range(pw_count):
            cand = pw_locs.nth(idx)
            try:
                if await cand.is_visible(timeout=200):
                    await cand.click()
                    await cand.fill(password)
                    await cand.dispatch_event("change")
                    filled_pw += 1
                    if not effective_create:
                        break
            except Exception:
                continue

        if filled_pw == 0:
            shot = await save_screenshot(page, job_id, "signin_no_pw", db=self.db)
            return {
                "ok": False,
                "signed_in": False,
                "verification_needed": False,
                "error_message": "Could not find a password input box on the current page. Check Live Browser below.",
                "current_url": page.url,
                "screenshot_path": shot,
            }

        if effective_create:
            verify_loc = await find_first_visible(
                page,
                'input[data-automation-id="verifyPassword"], input[name*="confirm" i][type="password"], input[id*="confirm" i][type="password"]',
            )
            if verify_loc is not None:
                try:
                    await verify_loc.click()
                    await verify_loc.fill(password)
                except Exception:
                    pass
            # Check Workday create-account / terms / privacy checkboxes cleanly
            cb_locs = page.locator('[data-automation-id="createAccountCheckbox"], input[type="checkbox"]')
            cb_count = await cb_locs.count()
            for idx in range(min(cb_count, 5)):
                cb_loc = cb_locs.nth(idx)
                try:
                    if await cb_loc.is_visible(timeout=200) and not await cb_loc.is_checked():
                        cb_txt = await cb_loc.evaluate(
                            "(el) => ((el.closest('label, div, form')?.innerText) || '').toLowerCase()"
                        )
                        if any(tok in cb_txt for tok in ("agree", "consent", "terms", "privacy", "create", "accept", "acknowledge")):
                            await cb_loc.check(force=True)
                except Exception:
                    continue

        submit_selectors = (
            [
                '[data-automation-id="createAccountSubmitButton"]',
                'button:has-text("Create Account"):not([data-automation-id="createAccountLink"]):not([data-automation-id="utilityButtonSignIn"])',
                'button:has-text("Register")',
                'button:has-text("Sign Up")',
                'button:has-text("Sign up")',
                'button:has-text("Create")',
                '[data-automation-id="signInContent"] button[type="submit"]',
                'form button[type="submit"]',
                'input[type="submit"]',
            ]
            if effective_create
            else [
                '[data-automation-id="signInSubmitButton"]',
                '[data-automation-id="signInContent"] button[type="submit"]',
                'button#login',
                'button:has-text("Log in")',
                'button:has-text("Log In")',
                'button:has-text("Sign In"):not([data-automation-id="utilityButtonSignIn"])',
                'button:has-text("Sign in"):not([data-automation-id="utilityButtonSignIn"])',
                'form button[type="submit"]',
                'input[type="submit"]',
            ]
        )
        submit_loc = None
        for sel in submit_selectors:
            submit_loc = await find_first_visible(page, sel)
            if submit_loc is not None:
                break

        if submit_loc is not None:
            try:
                await submit_loc.click(timeout=2500)
            except Exception:
                try:
                    await submit_loc.click(force=True, timeout=2500)
                except Exception:
                    await page.keyboard.press("Enter")
        else:
            await page.keyboard.press("Enter")

        # Wait for login/registration transition, error, CAPTCHA, or email verification screen
        for _ in range(6):
            await page.wait_for_timeout(700)
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=3000)
            except Exception:
                pass
            if not await detect_login_wall(page):
                break

        captcha_msg = await detect_captcha_or_block(page)
        login_still = await detect_login_wall(page)
        try:
            err_and_verify = await page.evaluate(
                """() => {
                    const isVis = (el) => {
                        const s = window.getComputedStyle(el);
                        return s.display !== 'none' && s.visibility !== 'hidden' && (el.offsetWidth > 0 || el.offsetHeight > 0);
                    };
                    const errNodes = Array.from(document.querySelectorAll('[data-automation-id="errorMessage"], [role="alert"], .error-message, [data-automation-id="formValidationError"], #liveLoginErrorsContainer'));
                    const errs = errNodes.filter(isVis).map(el => (el.innerText || '').trim()).filter(Boolean);
                    const txt = (document.body?.innerText || '').toLowerCase();
                    const verify = txt.includes('verification code') || txt.includes('verify your account') || txt.includes('check your email') || txt.includes('verify your email');
                    return { err: errs[0] || '', verify };
                }"""
            )
        except Exception:
            err_and_verify = {"err": "", "verify": False}
        shot = await save_screenshot(page, job_id, "signin_attempt", db=self.db)
        job = self.db.get_job(job_id)
        if job and shot:
            job.screenshot_path = shot
            job.logs.append(JobLogEntry(level="info", message="Submitted portal sign-in credentials."))
            self._emit_job(job)

        portal_err = str(err_and_verify.get("err") or "").strip()
        needs_verify = bool(err_and_verify.get("verify"))
        if captcha_msg:
            return {
                "ok": True,
                "signed_in": False,
                "verification_needed": False,
                "error_message": captcha_msg,
                "current_url": page.url,
            }
        if needs_verify:
            return {
                "ok": True,
                "signed_in": False,
                "verification_needed": True,
                "error_message": "Account created/verification required: check your email or enter verification in Live Browser below, then click Resume Automation.",
                "current_url": page.url,
            }
        if portal_err:
            return {
                "ok": True,
                "signed_in": False,
                "verification_needed": False,
                "error_message": portal_err,
                "current_url": page.url,
            }
        if login_still:
            return {
                "ok": True,
                "signed_in": False,
                "verification_needed": False,
                "error_message": "Still on Sign-In screen. Verify your email/password (or toggle Create Account), then try again or inspect Live Browser below.",
                "current_url": page.url,
            }
        return {
            "ok": True,
            "signed_in": True,
            "verification_needed": False,
            "error_message": "",
            "current_url": page.url,
        }
