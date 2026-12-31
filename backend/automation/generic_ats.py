from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable, Optional

from playwright.async_api import Page

from backend.automation.base import (
    FieldResolver,
    dismiss_cookie_banners,
    find_first_visible,
    save_screenshot,
    try_click_apply_button,
)
from backend.automation.detector import detect_auth_mode, detect_captcha_or_block, detect_login_wall, has_blocking_interstitial
from backend.automation.workday import (
    AutomationOutcome,
    _check_confirmation,
    _fill_control,
    _scan_form_fields,
    _upload_resume_if_present,
    build_fill_failure_question,
    prefill_non_credential_fields,
    verify_submission_outcome,
)
from backend.models import JobStatus, MasterProfile, PendingQuestion


async def _find_generic_action_button(page: Page) -> tuple[Optional[str], Optional[Any]]:
    submit_selectors = [
        'button[type="submit"]',
        'input[type="submit"]',
        'button:has-text("Submit Application")',
        'button:has-text("Submit application")',
        'button:has-text("Send Application")',
        'button:has-text("Submit")',
    ]
    next_selectors = [
        'button:has-text("Save and Continue")',
        'button:has-text("Continue")',
        'button:has-text("Next")',
        'a:has-text("Next")',
    ]

    for sel in next_selectors:
        loc = await find_first_visible(page, sel)
        if loc is not None:
            try:
                txt = (await loc.inner_text()).strip()
                if len(txt) <= 35 and not re.search(r"submit", txt, re.I):
                    return "next", loc
            except Exception:
                continue

    for sel in submit_selectors:
        loc = await find_first_visible(page, sel)
        if loc is not None:
            try:
                txt = (await loc.inner_text() if await loc.evaluate("el => el.tagName.toLowerCase()") != "input" else await loc.get_attribute("value") or "Submit").strip()
                if len(txt) <= 45:
                    return "submit", loc
            except Exception:
                continue

    return None, None


async def _try_trigger_resume_method_button(
    page: Page,
    resume_pdf_path: Optional[Path],
    log_fn: Callable[[str, str], None],
) -> bool:
    """Click resume-method launcher buttons (e.g., Avature 'With resume') and feed Playwright file chooser if opened."""
    selectors = [
        'a#methodButton--file',
        'button#methodButton--file',
        'a:has-text("With resume")',
        'button:has-text("With resume")',
        'button:has-text("Upload Resume")',
        'a:has-text("Upload Resume")',
    ]
    for sel in selectors:
        loc = await find_first_visible(page, sel)
        if loc is None:
            continue
        try:
            btn_txt = (await loc.inner_text()).strip() or "With resume"
            log_fn("info", f"Clicking '{btn_txt}' to upload resume and begin application...")
            try:
                async with page.expect_file_chooser(timeout=3000) as fc_info:
                    await loc.click()
                fc = await fc_info.value
                if resume_pdf_path and resume_pdf_path.exists():
                    await fc.set_files(str(resume_pdf_path))
                    log_fn("success", f"Uploaded resume via '{btn_txt}': {resume_pdf_path.name}")
                    await page.wait_for_timeout(1200)
                    # Avature reveals a 'Continue' button inside form#manualRegisterMethodsForm after choosing the file
                    cont_selectors = [
                        'form#manualRegisterMethodsForm button:has-text("Continue")',
                        'form#manualRegisterMethodsForm input[type="submit"]',
                        'form#manualRegisterMethodsForm button[type="submit"]',
                        'button:has-text("Continue")',
                    ]
                    for csel in cont_selectors:
                        cloc = await find_first_visible(page, csel)
                        if cloc is not None:
                            log_fn("info", "Clicking 'Continue' after uploading resume...")
                            await cloc.click()
                            break
                    await page.wait_for_timeout(2000)
                    try:
                        await page.wait_for_load_state("domcontentloaded", timeout=10000)
                    except Exception:
                        pass
                return True
            except Exception:
                # No file chooser dialog opened; click may still trigger modal or page navigation
                await page.wait_for_timeout(1600)
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=8000)
                except Exception:
                    pass
                return True
        except Exception:
            continue
    return False


async def _find_generic_action_with_retry(page: Page) -> tuple[Optional[str], Optional[Any]]:
    for attempt in range(2):
        try:
            return await _find_generic_action_button(page)
        except Exception as exc:
            if attempt == 0 and "execution context" in str(exc).lower():
                await page.wait_for_timeout(1000)
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=8000)
                except Exception:
                    pass
                continue
            raise
    return None, None


async def run_generic_ats_flow(
    page: Page,
    job_id: str,
    profile: MasterProfile,
    resolver: FieldResolver,
    resume_pdf_path: Optional[Path],
    auto_submit: bool,
    confidence_threshold: float,
    log_fn: Callable[[str, str], None],
) -> AutomationOutcome:
    filled_summary: dict[str, str] = {}

    try:
        await try_click_apply_button(page, log_fn)
    except Exception as exc:
        if "execution context" in str(exc).lower():
            await page.wait_for_timeout(1200)
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=8000)
            except Exception:
                pass
            await try_click_apply_button(page, log_fn)
        else:
            raise
    resume_method_clicked = False

    for step in range(1, 9):
        await page.wait_for_timeout(900)
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:
            pass

        async def _scan_with_nav_retry() -> tuple[Optional[str], Optional[str], bool, list[dict[str, Any]]]:
            nonlocal resume_method_clicked
            for attempt in range(2):
                try:
                    await dismiss_cookie_banners(page)
                    if not resume_method_clicked:
                        clicked_method = await _try_trigger_resume_method_button(page, resume_pdf_path, log_fn)
                        if clicked_method:
                            resume_method_clicked = True
                    blocking = await has_blocking_interstitial(page)
                    if blocking:
                        return blocking, None, False, []
                    login = await detect_login_wall(page)
                    if login:
                        return None, login, False, []
                    if await _check_confirmation(page):
                        return None, None, True, []
                    await _upload_resume_if_present(page, resume_pdf_path, log_fn)
                    scanned = await _scan_form_fields(page)
                    return None, None, False, scanned
                except Exception as exc:
                    if attempt == 0 and "execution context was destroyed" in str(exc).lower():
                        await page.wait_for_timeout(1400)
                        try:
                            await page.wait_for_load_state("domcontentloaded", timeout=8000)
                        except Exception:
                            pass
                        continue
                    raise
            return None, None, False, []

        blocking_msg, login_msg, confirmed, fields = await _scan_with_nav_retry()
        if blocking_msg:
            shot = await save_screenshot(page, job_id, f"step{step}_captcha", db=resolver.db)
            log_fn("warning", blocking_msg)
            return AutomationOutcome(
                status=JobStatus.WAITING_USER,
                pause_reason=blocking_msg,
                filled_summary=filled_summary,
                screenshot_path=shot,
            )

        if login_msg:
            if await detect_auth_mode(page) == "register":
                pre_filled = await prefill_non_credential_fields(page, profile, resolver, log_fn)
                if pre_filled:
                    filled_summary.update(pre_filled)
            shot = await save_screenshot(page, job_id, f"step{step}_login", full_page=True, db=resolver.db)
            log_fn("warning", login_msg)
            return AutomationOutcome(
                status=JobStatus.WAITING_USER,
                pause_reason=login_msg,
                filled_summary=filled_summary,
                screenshot_path=shot,
            )

        if confirmed:
            shot = await save_screenshot(page, job_id, "submitted", full_page=True, db=resolver.db)
            log_fn("success", "Application confirmation detected.")
            return AutomationOutcome(
                status=JobStatus.SUBMITTED,
                filled_summary=filled_summary,
                screenshot_path=shot,
                submitted_url=page.url,
            )

        if not fields and step == 1:
            clicked_more = await try_click_apply_button(page, log_fn)
            if clicked_more:
                await page.wait_for_timeout(1200)
                await _upload_resume_if_present(page, resume_pdf_path, log_fn)
                fields = await _scan_form_fields(page)

        if not fields and step == 1:
            shot = await save_screenshot(page, job_id, "no_form_found", full_page=True, db=resolver.db)
            return AutomationOutcome(
                status=JobStatus.WAITING_USER,
                pause_reason="Could not detect fillable application inputs on this page. Open Live Browser below to navigate to the form, then tap Resume Automation.",
                filled_summary=filled_summary,
                screenshot_path=shot,
            )

        fields_to_resolve = [f for f in fields if not str(f.get("current_value") or "").strip()]
        if fields_to_resolve:
            resolved_map, pending = await resolver.resolve_batch(
                fields_to_resolve, confidence_threshold=confidence_threshold
            )
            fill_failures: list[PendingQuestion] = []
            for f in fields_to_resolve:
                fid = f["field_id"]
                if fid in resolved_map and resolved_map[fid].confidence >= confidence_threshold:
                    ok = await _fill_control(page, f, resolved_map[fid].value, log_fn, country_hint=profile.personal.country)
                    if ok:
                        filled_summary[f["label"]] = resolved_map[fid].value
                    elif f.get("required", True):
                        fill_failures.append(
                            build_fill_failure_question(
                                f, fid, resolved_map[fid].value, resolved_map[fid].confidence, resolver
                            )
                        )

            all_pending = pending + fill_failures
            if all_pending:
                shot = await save_screenshot(page, job_id, f"step{step}_questions", full_page=True, db=resolver.db)
                reason = f"{len(all_pending)} required question(s) need your input before continuing."
                if fill_failures and not pending:
                    reason = f"Could not auto-select '{fill_failures[0].label}'. Pick an option below or tap Live Browser."
                log_fn("warning", reason)
                return AutomationOutcome(
                    status=JobStatus.WAITING_USER,
                    pause_reason=reason,
                    pending_questions=all_pending,
                    filled_summary=filled_summary,
                    screenshot_path=shot,
                )

        btn_kind, btn_loc = await _find_generic_action_with_retry(page)
        if btn_loc is None:
            shot = await save_screenshot(page, job_id, f"step{step}_no_submit", db=resolver.db)
            return AutomationOutcome(
                status=JobStatus.WAITING_USER,
                pause_reason="Fields filled, but could not locate a Next or Submit button. Please complete or click Resume.",
                filled_summary=filled_summary,
                screenshot_path=shot,
            )

        if btn_kind == "submit":
            btn_text_low = ""
            try:
                btn_text_low = (await btn_loc.inner_text()).strip().lower()
            except Exception:
                pass
            if any(phrase in btn_text_low for phrase in ("send me the link", "email me a link", "send login link")):
                log_fn("info", f"Detected email-link gate button ('{btn_text_low}'). Submitting email to request direct link...")
            captcha_before_submit = await detect_captcha_or_block(page)
            if captcha_before_submit:
                shot_c = await save_screenshot(page, job_id, f"step{step}_captcha", db=resolver.db)
                log_fn("warning", captcha_before_submit)
                return AutomationOutcome(
                    status=JobStatus.WAITING_USER,
                    pause_reason=captcha_before_submit,
                    filled_summary=filled_summary,
                    screenshot_path=shot_c,
                )

            pre_shot = await save_screenshot(page, job_id, "before_submit", full_page=True, db=resolver.db)
            if not auto_submit:
                log_fn("info", "Form filled cleanly. Waiting for your approval to click Submit.")
                return AutomationOutcome(
                    status=JobStatus.READY_TO_SUBMIT,
                    pause_reason="All fields filled. Click Confirm & Submit to finish applying.",
                    filled_summary=filled_summary,
                    pre_submit_screenshot_path=pre_shot,
                    screenshot_path=pre_shot,
                )

            pre_url = page.url
            log_fn("info", "All required fields verified. Submitting application...")
            await btn_loc.click()
            await page.wait_for_timeout(2000)

            captcha_after = await detect_captcha_or_block(page)
            if captcha_after:
                shot_c = await save_screenshot(page, job_id, "submit_captcha", db=resolver.db)
                return AutomationOutcome(
                    status=JobStatus.WAITING_USER,
                    pause_reason=captcha_after,
                    filled_summary=filled_summary,
                    pre_submit_screenshot_path=pre_shot,
                    screenshot_path=shot_c,
                )

            verdict, msg = await verify_submission_outcome(page, pre_url)
            shot_done = await save_screenshot(page, job_id, "submitted", full_page=True, db=resolver.db)
            if verdict == "confirmed":
                log_fn("success", msg)
                return AutomationOutcome(
                    status=JobStatus.SUBMITTED,
                    filled_summary=filled_summary,
                    pre_submit_screenshot_path=pre_shot,
                    screenshot_path=shot_done,
                    submitted_url=page.url,
                )

            log_fn("warning", msg)
            return AutomationOutcome(
                status=JobStatus.WAITING_USER,
                pause_reason=msg,
                filled_summary=filled_summary,
                pre_submit_screenshot_path=pre_shot,
                screenshot_path=shot_done,
            )

        captcha_before_next = await detect_captcha_or_block(page)
        if captcha_before_next:
            shot_c = await save_screenshot(page, job_id, f"step{step}_captcha", db=resolver.db)
            log_fn("warning", captcha_before_next)
            return AutomationOutcome(
                status=JobStatus.WAITING_USER,
                pause_reason=captcha_before_next,
                filled_summary=filled_summary,
                screenshot_path=shot_c,
            )

        log_fn("info", f"Advancing to next form page (step {step + 1})...")
        await btn_loc.click()
        await page.wait_for_timeout(1500)

    shot = await save_screenshot(page, job_id, "max_steps", full_page=True, db=resolver.db)
    return AutomationOutcome(
        status=JobStatus.WAITING_USER,
        pause_reason="Reached maximum steps for multi-page portal. Please finish in browser or click Resume.",
        filled_summary=filled_summary,
        screenshot_path=shot,
    )
