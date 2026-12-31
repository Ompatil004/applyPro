from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterator

import pytest
from fastapi.testclient import TestClient
from playwright.async_api import async_playwright

from backend.automation.base import FieldResolver, extract_job_details
from backend.automation.detector import detect_captcha_or_block, detect_platform
from backend.automation.generic_ats import run_generic_ats_flow
from backend.automation.workday import run_workday_flow
from backend.database import Database
from backend.models import (
    ApplicationDefaults,
    EducationEntry,
    ExperienceEntry,
    JobStatus,
    MasterProfile,
    PersonalInfo,
    SkillCategory,
)
from backend.resume_engine import generate_resume_pdf, render_resume_html, tailor_resume


WORKDAY_MOCK_HTML = """<!DOCTYPE html>
<html>
<head><title>Software Engineer - Acme Workday</title></head>
<body>
  <div data-automation-id="workdayApplication">
    <h1 data-automation-id="jobPostingHeader">Backend Software Engineer</h1>
    <div data-automation-id="locations">Austin, TX</div>
    <div data-automation-id="jobPostingDescription">
      Build Python and FastAPI microservices using Docker and SQL databases.
    </div>

    <div id="landing-panel">
      <button data-automation-id="adventureButton" onclick="showModal()">Apply</button>
    </div>

    <div id="apply-modal" style="display:none;">
      <button data-automation-id="applyManually" onclick="startStep1()">Apply Manually</button>
    </div>

    <div id="step-1" style="display:none;">
      <h2 data-automation-id="pageHeaderTitle">My Information</h2>
      <div data-automation-id="formField-firstName">
        <label for="wd-fname">First Name *</label>
        <input id="wd-fname" type="text" required />
      </div>
      <div data-automation-id="formField-lastName">
        <label for="wd-lname">Last Name *</label>
        <input id="wd-lname" type="text" required />
      </div>
      <div data-automation-id="formField-email">
        <label for="wd-email">Email Address *</label>
        <input id="wd-email" type="email" required />
      </div>
      <div data-automation-id="formField-phone">
        <label for="wd-phone">Phone Number *</label>
        <input id="wd-phone" type="tel" required />
      </div>
      <div data-automation-id="formField-source">
        <label id="lbl-source">How Did You Hear About Us? *</label>
        <button type="button" aria-haspopup="listbox" aria-labelledby="lbl-source" onclick="toggleSourceList()">Select One</button>
        <div id="source-listbox" role="listbox" style="display:none;">
          <div role="option" onclick="pickSource(this)">LinkedIn</div>
          <div role="option" onclick="pickSource(this)">Company Website</div>
        </div>
      </div>
      <button type="button" data-automation-id="bottom-navigation-next-button" onclick="goStep2()">Save and Continue</button>
    </div>

    <div id="step-2" style="display:none;">
      <h2 data-automation-id="pageHeaderTitle">Application Questions</h2>
      <div data-automation-id="formField-resume">
        <label for="wd-resume">Resume / CV *</label>
        <input id="wd-resume" data-automation-id="file-upload-input-ref" type="file" onchange="markUploaded()" />
        <span id="upload-status"></span>
      </div>
      <div data-automation-id="formField-auth">
        <fieldset>
          <legend>Are you legally authorized to work in the United States? *</legend>
          <label><input type="radio" name="work_auth" value="Yes" required /> Yes</label>
          <label><input type="radio" name="work_auth" value="No" required /> No</label>
        </fieldset>
      </div>
      <div data-automation-id="formField-custom">
        <label for="wd-custom-badge">What is your preferred engineering track? *</label>
        <input id="wd-custom-badge" type="text" required />
      </div>
      <button type="button" data-automation-id="bottom-navigation-next-button" onclick="goStep3()">Save and Continue</button>
    </div>

    <div id="step-3" style="display:none;">
      <h2 data-automation-id="pageHeaderTitle">Review</h2>
      <p id="review-summary">Ready to submit application.</p>
      <button type="button" data-automation-id="bottom-navigation-next-button" onclick="finishSubmit()">Submit</button>
    </div>

    <div id="done-panel" style="display:none;">
      <h2>Thank you for applying!</h2>
      <p>Your application has been submitted.</p>
    </div>
  </div>

  <script>
    function showModal() { document.getElementById('apply-modal').style.display = 'block'; }
    function startStep1() {
      document.getElementById('landing-panel').style.display = 'none';
      document.getElementById('apply-modal').style.display = 'none';
      document.getElementById('step-1').style.display = 'block';
    }
    function toggleSourceList() {
      const lb = document.getElementById('source-listbox');
      lb.style.display = lb.style.display === 'none' ? 'block' : 'none';
    }
    function pickSource(el) {
      const btn = document.querySelector('[aria-labelledby="lbl-source"]');
      btn.innerText = el.innerText;
      document.getElementById('source-listbox').style.display = 'none';
    }
    function markUploaded() {
      document.getElementById('upload-status').innerText = 'uploaded.pdf';
    }
    function goStep2() {
      document.getElementById('step-1').style.display = 'none';
      document.getElementById('step-2').style.display = 'block';
    }
    function goStep3() {
      document.getElementById('step-2').style.display = 'none';
      document.getElementById('step-3').style.display = 'block';
    }
    function finishSubmit() {
      document.getElementById('step-3').style.display = 'none';
      document.getElementById('done-panel').style.display = 'block';
    }
  </script>
</body>
</html>
"""

CAPTCHA_MOCK_HTML = """<!DOCTYPE html>
<html>
<head><title>Portal With Captcha</title></head>
<body>
  <h1>Apply for Role</h1>
  <p>Please complete the security check below to verify you are human.</p>
  <div class="g-recaptcha" data-sitekey="mock-key" style="width:300px;height:80px;">reCAPTCHA</div>
</body>
</html>
"""

GENERIC_PORTAL_HTML = """<!DOCTYPE html>
<html>
<head><title>Frontend Engineer - Greenhouse Mock</title></head>
<body>
  <div id="grnhse_app">
    <h1>Frontend Engineer</h1>
    <div id="content">We need React and TypeScript skills to build fast web UIs.</div>
    <form id="app-form" onsubmit="event.preventDefault(); document.getElementById('app-form').style.display='none'; document.getElementById('thanks').style.display='block';">
      <label for="f-name">First Name *</label>
      <input id="f-name" name="first_name" type="text" required />
      <label for="l-name">Last Name *</label>
      <input id="l-name" name="last_name" type="text" required />
      <label for="email">Email *</label>
      <input id="email" name="email" type="email" required />
      <label for="resume">Resume *</label>
      <input id="resume" name="resume" type="file" />
      <label for="linkedin">LinkedIn Profile</label>
      <input id="linkedin" name="linkedin" type="url" />
      <button type="submit">Submit Application</button>
    </form>
    <div id="thanks" style="display:none;">Thank you for applying! Application received.</div>
  </div>
</body>
</html>
"""


class _MockHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path.startswith("/workday"):
            body = WORKDAY_MOCK_HTML.encode("utf-8")
        elif self.path.startswith("/captcha"):
            body = CAPTCHA_MOCK_HTML.encode("utf-8")
        else:
            body = GENERIC_PORTAL_HTML.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture(scope="module")
def mock_server_url() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


def _build_profile() -> MasterProfile:
    return MasterProfile(
        personal=PersonalInfo(
            first_name="Maya",
            last_name="Lin",
            email="maya.lin@example.com",
            phone="555-777-8899",
            city="Seattle",
            state="WA",
            postal_code="98101",
            country="United States",
            linkedin_url="https://linkedin.com/in/mayalin",
        ),
        defaults=ApplicationDefaults(
            work_authorized=True,
            requires_sponsorship=False,
            how_did_you_hear="Company Website",
        ),
        skills=[SkillCategory(category="Tech", items=["Python", "FastAPI", "React", "TypeScript", "Docker", "SQL"])],
        experience=[
            ExperienceEntry(
                company="Orbit Tech",
                title="Software Developer",
                start_date="2024",
                end_date="2025",
                bullets=["Built FastAPI and React applications."],
            )
        ],
        education=[EducationEntry(school="UW", degree="B.S.", field_of_study="CS", end_date="2025")],
    )


@pytest.mark.asyncio
async def test_workday_pause_for_unknown_question_then_resume_and_submit(
    tmp_path: Path, mock_server_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.automation.base as base_mod

    monkeypatch.setattr(base_mod, "SCREENSHOTS_DIR", tmp_path / "screenshots")
    db = Database(db_path=tmp_path / "wd.db")
    profile = _build_profile()
    db.save_profile(profile)

    tailored = await tailor_resume(profile, "Backend Software Engineer", "Acme", "Python FastAPI Docker SQL")
    pdf_path = tmp_path / "maya_tailored.pdf"
    await generate_resume_pdf(render_resume_html(profile, tailored), pdf_path, use_system_chrome=False)

    logs: list[str] = []

    def log_fn(level: str, msg: str) -> None:
        logs.append(f"{level}:{msg}")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.goto(f"{mock_server_url}/workday", wait_until="load")

        html = await page.content()
        assert detect_platform(page.url, html) == "Workday"
        title, _, loc, jd = await extract_job_details(page, page.url)
        assert title == "Backend Software Engineer"
        assert loc == "Austin, TX"
        assert "FastAPI" in jd

        # First pass: should fill Step 1, advance to Step 2, upload resume, fill radio, and PAUSE on unknown custom field
        resolver1 = FieldResolver(profile=profile, db=db, job_title=title, job_description=jd)
        outcome1 = await run_workday_flow(
            page=page,
            job_id="job1",
            profile=profile,
            resolver=resolver1,
            resume_pdf_path=pdf_path,
            auto_submit=True,
            confidence_threshold=0.78,
            log_fn=log_fn,
        )
        assert outcome1.status == JobStatus.WAITING_USER
        assert len(outcome1.pending_questions) == 1
        assert "preferred engineering track" in outcome1.pending_questions[0].label.lower()

        # Verify uploaded file status updated on page
        upload_text = await page.locator("#upload-status").inner_text()
        assert upload_text == "uploaded.pdf"

        # Second pass: provide answer and resume on the exact open page -> advances to Review & auto-submits
        pq = outcome1.pending_questions[0]
        resolver2 = FieldResolver(
            profile=profile,
            db=db,
            user_answers={pq.field_id: "Backend Systems"},
            job_title=title,
            job_description=jd,
        )
        outcome2 = await run_workday_flow(
            page=page,
            job_id="job1",
            profile=profile,
            resolver=resolver2,
            resume_pdf_path=pdf_path,
            auto_submit=True,
            confidence_threshold=0.78,
            log_fn=log_fn,
        )
        assert outcome2.status == JobStatus.SUBMITTED
        assert outcome2.filled_summary.get("What is your preferred engineering track?") == "Backend Systems"
        assert await page.locator("#wd-custom-badge").input_value() == "Backend Systems"
        assert await page.locator("#done-panel").is_visible()
        await browser.close()


@pytest.mark.asyncio
async def test_generic_portal_autosubmit_and_captcha_pause(
    tmp_path: Path, mock_server_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.automation.base as base_mod

    monkeypatch.setattr(base_mod, "SCREENSHOTS_DIR", tmp_path / "screenshots")
    db = Database(db_path=tmp_path / "gen.db")
    profile = _build_profile()
    db.save_profile(profile)

    tailored = await tailor_resume(profile, "Frontend Engineer", "Greenhouse", "React TypeScript")
    pdf_path = tmp_path / "maya_frontend.pdf"
    await generate_resume_pdf(render_resume_html(profile, tailored), pdf_path, use_system_chrome=False)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)

        # 1. Generic Greenhouse-style form auto-submit
        page = await browser.new_page()
        await page.goto(f"{mock_server_url}/greenhouse", wait_until="load")
        assert detect_platform(page.url, await page.content()) == "Greenhouse"

        resolver = FieldResolver(profile=profile, db=db)
        outcome = await run_generic_ats_flow(
            page=page,
            job_id="gen1",
            profile=profile,
            resolver=resolver,
            resume_pdf_path=pdf_path,
            auto_submit=True,
            confidence_threshold=0.78,
            log_fn=lambda _lvl, _m: None,
        )
        assert outcome.status == JobStatus.SUBMITTED
        assert await page.locator("#thanks").is_visible()

        # 2. CAPTCHA detection pauses cleanly without bypassing
        page2 = await browser.new_page()
        await page2.goto(f"{mock_server_url}/captcha", wait_until="load")
        captcha_reason = await detect_captcha_or_block(page2)
        assert captcha_reason is not None and "Resume" in captcha_reason
        outcome_cap = await run_generic_ats_flow(
            page=page2,
            job_id="cap1",
            profile=profile,
            resolver=resolver,
            resume_pdf_path=pdf_path,
            auto_submit=True,
            confidence_threshold=0.78,
            log_fn=lambda _lvl, _m: None,
        )
        assert outcome_cap.status == JobStatus.WAITING_USER
        assert "CAPTCHA" in outcome_cap.pause_reason or "verification" in outcome_cap.pause_reason.lower()

        # 3. Passive invisible reCAPTCHA v3 badge does NOT falsely block form filling
        page3 = await browser.new_page()
        await page3.set_content(
            """<!DOCTYPE html><html><body>
              <div class="grecaptcha-badge" style="width:256px;height:60px;">
                <iframe src="https://www.google.com/recaptcha/api2/anchor?k=abc&size=invisible" width="256" height="60"></iframe>
              </div>
              <form onsubmit="event.preventDefault(); document.body.innerHTML='<p>Thank you for applying!</p>';">
                <label for="fn">Full name *</label><input id="fn" type="text" required />
                <label for="em">Email address *</label><input id="em" type="email" required />
                <button type="submit">Submit</button>
              </form>
            </body></html>"""
        )
        assert await detect_captcha_or_block(page3) is None
        outcome_inv = await run_generic_ats_flow(
            page=page3,
            job_id="inv1",
            profile=profile,
            resolver=resolver,
            resume_pdf_path=pdf_path,
            auto_submit=True,
            confidence_threshold=0.78,
            log_fn=lambda _lvl, _m: None,
        )
        assert outcome_inv.status == JobStatus.SUBMITTED
        assert outcome_inv.filled_summary.get("Full name") == "Maya Lin"

        # 4. Cookie banner dismissal + Radix-style checkbox toggling
        page4 = await browser.new_page()
        await page4.set_content(
            """<!DOCTYPE html><html><body>
              <div role="dialog" style="position:fixed;right:10px;bottom:10px;background:#fff;border:1px solid #ccc;padding:12px;">
                <p>Cookies agreement</p>
                <button type="button" onclick="this.parentElement.remove()">Agree to necessary</button>
              </div>
              <form onsubmit="event.preventDefault(); if (!document.getElementById('agree').checked) return; document.body.innerHTML='<p>Thank you for applying!</p>';">
                <label for="fn2">Full name *</label><input id="fn2" type="text" required />
                <label for="em2">Email *</label><input id="em2" type="email" required />
                <div>
                  <button type="button" role="checkbox" aria-checked="false" onclick="const cb=document.getElementById('agree'); cb.checked=!cb.checked; this.setAttribute('aria-checked', String(cb.checked));">Toggle</button>
                  <label id="lbl-agree">I agree to the Privacy Policy *</label>
                  <input id="agree" type="checkbox" aria-labelledby="lbl-agree" style="opacity:0;width:14px;height:14px;" onclick="event.preventDefault();" required />
                </div>
                <button type="submit">Submit</button>
              </form>
            </body></html>"""
        )
        outcome_radix = await run_generic_ats_flow(
            page=page4,
            job_id="rad1",
            profile=profile,
            resolver=resolver,
            resume_pdf_path=pdf_path,
            auto_submit=True,
            confidence_threshold=0.78,
            log_fn=lambda _lvl, _m: None,
        )
        assert outcome_radix.status == JobStatus.SUBMITTED
        assert outcome_radix.filled_summary.get("I agree to the Privacy Policy") == "true"
        assert outcome_radix.pre_submit_screenshot_path.endswith("_before_submit.png")

        # 5. Pre-filled dial code (+91) on tel input gets completed cleanly + non-HTML5 validation error blocks false SUBMITTED
        page5 = await browser.new_page()
        await page5.set_content(
            """<!DOCTYPE html><html><body>
              <form novalidate onsubmit="event.preventDefault(); const ph=document.getElementById('ph').value; if (ph.replace(/\\D/g,'').length < 10) { document.getElementById('err').style.display='block'; return; } document.body.innerHTML='<p>Thank you for applying!</p>';">
                <label for="fn3">Full name *</label><input id="fn3" type="text" required />
                <label for="em3">Email *</label><input id="em3" type="email" required />
                <label for="ph">Phone number *</label><input id="ph" type="tel" value="+91" required />
                <div id="err" style="display:none;color:red;">This field is required and can not be left empty.</div>
                <button type="submit">Submit</button>
              </form>
            </body></html>"""
        )
        outcome_phone = await run_generic_ats_flow(
            page=page5,
            job_id="ph1",
            profile=profile,
            resolver=resolver,
            resume_pdf_path=pdf_path,
            auto_submit=True,
            confidence_threshold=0.78,
            log_fn=lambda _lvl, _m: None,
        )
        assert outcome_phone.status == JobStatus.SUBMITTED
        assert "555" in outcome_phone.filled_summary.get("Phone number", "")
        assert outcome_phone.pre_submit_screenshot_path.endswith("_before_submit.png")

        # 6. Validation error after Submit must pause in WAITING_USER instead of falsely marking SUBMITTED
        page6 = await browser.new_page()
        await page6.set_content(
            """<!DOCTYPE html><html><body>
              <form novalidate onsubmit="event.preventDefault(); document.getElementById('err6').style.display='block';">
                <label for="fn6">Full name *</label><input id="fn6" type="text" required />
                <div id="err6" style="display:none;color:red;">This field is required and can not be left empty.</div>
                <button type="submit">Submit</button>
              </form>
            </body></html>"""
        )
        outcome_val_err = await run_generic_ats_flow(
            page=page6,
            job_id="val1",
            profile=profile,
            resolver=resolver,
            resume_pdf_path=pdf_path,
            auto_submit=True,
            confidence_threshold=0.78,
            log_fn=lambda _lvl, _m: None,
        )
        assert outcome_val_err.status == JobStatus.WAITING_USER
        assert "validation error" in outcome_val_err.pause_reason.lower()

        # 7. Delayed hCaptcha popup after clicking 'Send' pauses in WAITING_USER
        page7 = await browser.new_page()
        await page7.set_content(
            """<!DOCTYPE html><html><body>
              <form onsubmit="event.preventDefault(); setTimeout(() => { const f = document.createElement('iframe'); f.src='https://newassets.hcaptcha.com/captcha/v1/abc/static/hcaptcha.html#frame=challenge'; f.style.width='320px'; f.style.height='400px'; document.body.appendChild(f); }, 400);">
                <label for="fn7">Full name *</label><input id="fn7" type="text" required />
                <button type="submit">Send</button>
              </form>
            </body></html>"""
        )
        outcome_hcap = await run_generic_ats_flow(
            page=page7,
            job_id="hcap1",
            profile=profile,
            resolver=resolver,
            resume_pdf_path=pdf_path,
            auto_submit=True,
            confidence_threshold=0.78,
            log_fn=lambda _lvl, _m: None,
        )
        assert outcome_hcap.status == JobStatus.WAITING_USER
        assert "captcha" in outcome_hcap.pause_reason.lower()

        # 8. Magic email link gate ('Check your inbox') does NOT falsely mark SUBMITTED
        page8 = await browser.new_page()
        await page8.set_content(
            """<!DOCTYPE html><html><body>
              <form onsubmit="event.preventDefault(); document.body.innerHTML='<h2>Check your inbox</h2><p>Your application link is on its way. It expires in 24 hours.</p>';">
                <label for="em8">Your email address *</label><input id="em8" type="email" required />
                <button type="submit">Send me the link</button>
              </form>
            </body></html>"""
        )
        outcome_mail = await run_generic_ats_flow(
            page=page8,
            job_id="mail1",
            profile=profile,
            resolver=resolver,
            resume_pdf_path=pdf_path,
            auto_submit=True,
            confidence_threshold=0.78,
            log_fn=lambda _lvl, _m: None,
        )
        assert outcome_mail.status == JobStatus.WAITING_USER
        assert "inbox" in outcome_mail.pause_reason.lower()

        # 9. MS Forms realistic DOM: aria-labelledby + QuestionInfo ('Single line text.'), opacity:0 radios in choiceItem, optional 'Other answer', and 'Your response was submitted.'
        page9 = await browser.new_page()
        await page9.set_content(
            """<!DOCTYPE html><html><head><title>Back-end Engineer</title></head><body>
              <div data-automation-id="formTitle">Back-end Engineer</div>
              <form onsubmit="event.preventDefault(); document.body.innerHTML='<p>Your response was submitted.</p>';">
                <div data-automation-id="questionItem">
                  <span id="q1" data-automation-id="questionTitle">1. First and Last Name</span>
                  <span id="qi1" style="display:none">Single line text.</span>
                  <span data-automation-id="requiredStar" aria-label="Required to answer"></span>
                  <input type="text" aria-label="Single line text" aria-labelledby="q1 qi1" required />
                </div>
                <div data-automation-id="questionItem">
                  <span id="q2" data-automation-id="questionTitle">2. Mobile Number</span>
                  <span id="qi2" style="display:none">Single line text.</span>
                  <input type="text" aria-label="Single line text" aria-labelledby="q2 qi2" required />
                </div>
                <div data-automation-id="questionItem">
                  <span id="q3" data-automation-id="questionTitle">3. Email ID</span>
                  <span id="qi3" style="display:none">Multi Line Text.</span>
                  <textarea aria-label="Multi Line Text" aria-labelledby="q3 qi3" required></textarea>
                </div>
                <div data-automation-id="questionItem">
                  <span id="q4" data-automation-id="questionTitle">4. What is the highest level of education you’ve completed?</span>
                  <span data-automation-id="requiredStar" aria-label="Required to answer"></span>
                  <div role="radiogroup">
                    <div data-automation-id="choiceItem" style="display:block;width:200px;height:28px;">
                      <span id="opt1">Diploma</span>
                      <input type="radio" name="rg4" role="radio" aria-labelledby="opt1" style="opacity:0;width:24px;height:24px;" />
                    </div>
                    <div data-automation-id="choiceItem" style="display:block;width:200px;height:28px;">
                      <span id="opt2">B Tech/BE</span>
                      <input type="radio" name="rg4" role="radio" aria-labelledby="opt2" style="opacity:0;width:24px;height:24px;" />
                    </div>
                    <div data-automation-id="choiceItem" style="display:block;width:200px;height:28px;">
                      <span id="opt3">M Tech</span>
                      <input type="radio" name="rg4" role="radio" aria-labelledby="opt3" style="opacity:0;width:24px;height:24px;" />
                    </div>
                    <input type="radio" name="rg4" role="radio" aria-label="Other answer" style="opacity:0;width:24px;height:24px;" />
                    <input type="text" aria-label="Other answer" />
                  </div>
                </div>
                <button data-automation-id="submitButton" type="submit">Submit</button>
              </form>
            </body></html>"""
        )
        ms_title, _, _, _ = await extract_job_details(page9, page9.url)
        assert ms_title == "Back-end Engineer"
        outcome_ms = await run_generic_ats_flow(
            page=page9,
            job_id="ms1",
            profile=profile,
            resolver=resolver,
            resume_pdf_path=pdf_path,
            auto_submit=True,
            confidence_threshold=0.78,
            log_fn=lambda _lvl, _m: None,
        )
        assert outcome_ms.status == JobStatus.SUBMITTED
        assert outcome_ms.filled_summary.get("1. First and Last Name") == "Maya Lin"
        assert outcome_ms.filled_summary.get("3. Email ID") == "maya.lin@example.com"
        assert outcome_ms.filled_summary.get("4. What is the highest level of education you’ve completed?") == "B Tech/BE"

        await browser.close()


@pytest.mark.asyncio
async def test_remote_browser_interaction_on_paused_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.automation.base as base_mod
    from backend.automation.runner import AutomationManager

    monkeypatch.setattr(base_mod, "SCREENSHOTS_DIR", tmp_path / "screenshots")
    db = Database(db_path=tmp_path / "remote.db")
    mgr = AutomationManager(db)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page(viewport={"width": 1000, "height": 600})
        await page.set_content(
            """
            <div style="padding:40px">
              <input id="remote-inp" style="position:absolute;left:100px;top:100px;width:200px;height:40px;" />
            </div>
            """
        )
        mgr._paused_pages["paused_demo"] = page

        status = await mgr.get_paused_browser_status("paused_demo")
        assert status["has_live_session"] is True

        png = await mgr.capture_paused_screenshot("paused_demo")
        assert png is not None and png.startswith(b"\x89PNG")

        await mgr.interact_paused_browser("paused_demo", action="click", x=0.15, y=0.20)
        await mgr.interact_paused_browser("paused_demo", action="type", text="hello-cloud")
        assert await page.locator("#remote-inp").input_value() == "hello-cloud"

        # Workday-style 'Sign in with email' + Email + Password + beecatcher honeypot protection
        login_page = await browser.new_page()
        await login_page.set_content(
            """<!DOCTYPE html><html><body>
              <div id="chooser">
                <button type="button" onclick="document.getElementById('chooser').style.display='none'; document.getElementById('email-form').style.display='block';">Sign in with email</button>
              </div>
              <div id="email-form" data-automation-id="signInContent" style="display:none;">
                <input type="text" data-automation-id="email" />
                <input type="password" data-automation-id="password" />
                <input type="text" name="website" data-automation-id="beecatcher" value="" />
                <button type="button" data-automation-id="signInSubmitButton" onclick="
                  if (document.querySelector('[data-automation-id=beecatcher]').value) { window._honeypot = true; return; }
                  window._loggedEmail = document.querySelector('[data-automation-id=email]').value;
                  window._loggedPwLen = document.querySelector('[data-automation-id=password]').value.length;
                  document.getElementById('email-form').style.display='none';
                  document.getElementById('my-info').style.display='block';
                ">Sign In</button>
              </div>
              <div id="my-info" style="display:none;">
                <h2>My Information</h2>
                <label for="fn">First Name *</label><input id="fn" type="text" required />
              </div>
            </body></html>"""
        )
        mgr._paused_pages["paused_login"] = login_page
        st_login = await mgr.get_paused_browser_status("paused_login")
        assert st_login["is_login_wall"] is True

        sign_res = await mgr.signin_paused_browser(
            "paused_login", email="om@example.com", password="SecretPassword1!", create_account=False
        )
        assert sign_res["signed_in"] is True
        assert await login_page.evaluate("() => !window._honeypot && window._loggedEmail === 'om@example.com' && window._loggedPwLen === 16") is True
        assert await login_page.locator("#my-info").is_visible() is True

        # Phone Extension must never get phone number, and Workday selectinput pill + sticky footer must resolve cleanly
        ext_res = FieldResolver(profile=_build_profile(), db=db).resolve_rule_based("ext1", "Phone Extension", "text", [])
        assert ext_res.value == ""

        wd_phone_page = await browser.new_page(viewport={"width": 1000, "height": 500})
        await wd_phone_page.set_content(
            """<!DOCTYPE html><html><body style="margin:0;height:1400px;">
              <form onsubmit="event.preventDefault(); window._submitted=true;">
                <div style="margin-top:460px;" data-automation-id="formField-countryPhoneCode">
                  <label for="phoneNumber--countryPhoneCode">Country Phone Code *</label>
                  <div data-uxi-multiselect-id="m1" data-automation-id="multiselectInputContainer" style="position:relative;height:36px;">
                    <li data-automation-id="menuItem" data-uxi-widget-type="selectinputlistitem">India (+91)</li>
                    <input id="phoneNumber--countryPhoneCode" data-uxi-widget-type="selectinput" value="" style="width:200px;height:32px;" />
                  </div>
                </div>
                <div style="margin-top:20px;">
                  <label for="ext">Phone Extension</label>
                  <input id="ext" type="text" value="555-777-8899" />
                </div>
                <div data-automation-id="pageFooter" style="position:fixed;bottom:0;left:0;right:0;height:70px;background:#fff;z-index:99;">
                  <button data-automation-id="bottom-navigation-next-button" type="submit">Submit</button>
                </div>
              </form>
            </body></html>"""
        )
        from backend.automation.workday import run_workday_flow

        out_ph = await run_workday_flow(
            page=wd_phone_page,
            job_id="wd_ph",
            profile=_build_profile(),
            resolver=FieldResolver(profile=_build_profile(), db=db),
            resume_pdf_path=None,
            auto_submit=True,
            confidence_threshold=0.78,
            log_fn=lambda _l, _m: None,
        )
        assert await wd_phone_page.locator("#ext").input_value() == ""
        assert "Country Phone Code" not in [pq.label for pq in out_ph.pending_questions]

        # Wrong stale pill (Albania) + unrelated field's selectedItem pill (India) must NOT fool selectinput
        wd_bad_pill_page = await browser.new_page()
        await wd_bad_pill_page.set_content(
            """<!DOCTYPE html><html><body>
              <form onsubmit="event.preventDefault(); document.body.innerHTML='<p>Thank you for applying!</p>';">
                <div data-uxi-multiselect-id="country-box">
                  <div data-automation-id="selectedItem" role="option"><p data-automation-id="promptOption">India (+91)</p></div>
                </div>
                <label for="phoneNumber--countryPhoneCode">Country Phone Code *</label>
                <div id="code-box" data-uxi-multiselect-id="code-box" data-automation-id="multiselectInputContainer">
                  <div id="code-pills"><div data-automation-id="selectedItem"><li data-automation-id="menuItem" data-uxi-widget-type="selectinputlistitem">Albania (+355)</li><button id="del-alb" type="button" data-automation-id="DELETE_charm" onclick="document.getElementById('code-pills').innerHTML=''">x</button></div></div>
                  <input id="phoneNumber--countryPhoneCode" data-uxi-widget-type="selectinput" value="" />
                </div>
                <div id="code-popup"></div>
                <button data-automation-id="bottom-navigation-next-button" type="submit">Submit</button>
              </form>
              <script>
                const inp = document.getElementById('phoneNumber--countryPhoneCode');
                inp.addEventListener('keydown', (e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    setTimeout(() => {
                      document.getElementById('code-popup').innerHTML = '<div role="listbox"><div id="opt-in" role="option" data-automation-id="promptOption">India (+91)</div></div>';
                      document.getElementById('opt-in').addEventListener('click', () => {
                        document.getElementById('code-pills').innerHTML = '<li data-automation-id="menuItem" data-uxi-widget-type="selectinputlistitem">India (+91)</li>';
                        document.getElementById('code-popup').innerHTML = '';
                      });
                    }, 120);
                  }
                });
              </script>
            </body></html>"""
        )
        p_in = _build_profile()
        p_in.personal.country = "India"
        p_in.personal.phone_country_code = "+91"
        out_bp = await run_workday_flow(
            page=wd_bad_pill_page,
            job_id="wd_bp",
            profile=p_in,
            resolver=FieldResolver(profile=p_in, db=db),
            resume_pdf_path=None,
            auto_submit=True,
            confidence_threshold=0.78,
            log_fn=lambda _l, _m: None,
        )
        assert out_bp.status == JobStatus.SUBMITTED
        assert "Thank you for applying" in await wd_bad_pill_page.content()

        # Workday categorized/async selectinput for 'How Did You Hear About Us?' (submenu + fallback term)
        wd_hear_page = await browser.new_page()
        await wd_hear_page.set_content(
            """<!DOCTYPE html><html><body>
              <form onsubmit="event.preventDefault(); document.body.innerHTML='<p>Thank you for applying!</p>';">
                <label for="hear-inp">How Did You Hear About Us? *</label>
                <div id="hear-box" data-uxi-multiselect-id="m2" data-automation-id="multiselectInputContainer">
                  <div id="hear-pills"></div>
                  <input id="hear-inp" data-uxi-widget-type="selectinput" value="" />
                </div>
                <div id="hear-menu"></div>
                <button data-automation-id="bottom-navigation-next-button" type="submit">Submit</button>
              </form>
              <script>
                document.getElementById('hear-inp').addEventListener('click', () => {
                  document.getElementById('hear-menu').innerHTML = '<div role="listbox"><div id="opt-jb" role="option" data-automation-id="promptOption">Job Board</div></div>';
                  document.getElementById('opt-jb').addEventListener('click', () => {
                    document.getElementById('hear-menu').innerHTML = '<div role="listbox"><div id="opt-li" role="option" data-automation-id="promptOption">LinkedIn</div></div>';
                    document.getElementById('opt-li').addEventListener('click', () => {
                      document.getElementById('hear-pills').innerHTML = '<li data-automation-id="menuItem" data-uxi-widget-type="selectinputlistitem">LinkedIn</li>';
                      document.getElementById('hear-menu').innerHTML = '';
                    });
                  });
                });
              </script>
            </body></html>"""
        )
        out_hear = await run_workday_flow(
            page=wd_hear_page,
            job_id="wd_hear",
            profile=_build_profile(),
            resolver=FieldResolver(profile=_build_profile(), db=db),
            resume_pdf_path=None,
            auto_submit=True,
            confidence_threshold=0.78,
            log_fn=lambda _l, _m: None,
        )
        assert out_hear.status == JobStatus.SUBMITTED
        assert "Thank you for applying" in await wd_hear_page.content()

        await browser.close()


def test_fastapi_api_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Point API database to isolated temp dir
    import backend.main as main_mod

    test_db = Database(db_path=tmp_path / "api.db")
    monkeypatch.setattr(main_mod, "db", test_db)
    monkeypatch.setattr(main_mod.manager, "db", test_db)

    with TestClient(main_mod.app) as client:
        assert client.get("/api/health").json() == {"status": "ok"}
        spa = client.get("/")
        assert spa.status_code == 200
        assert '<div id="root"></div>' in spa.text

        prof = _build_profile()
        put_prof = client.put("/api/profile", json=prof.model_dump())
        assert put_prof.status_code == 200
        assert put_prof.json()["personal"]["email"] == "maya.lin@example.com"

        # Settings mask API key cleanly
        save_set = client.put(
            "/api/settings",
            json={
                "provider": "gemini",
                "model": "gemini-2.5-flash",
                "api_key": "AIzaSyTestSecretKey1234",
                "headless": True,
                "use_system_chrome": False,
                "slow_mo_ms": 0,
                "default_auto_submit": True,
                "default_tailor_resume": True,
                "confidence_threshold": 0.78,
            },
        )
        assert save_set.status_code == 200
        body = save_set.json()
        assert body["has_api_key"] is True
        assert "TestSecretKey" not in body["api_key_masked"]

        # Preview resume tailoring endpoint
        prev = client.post(
            "/api/resumes/preview-tailor",
            json={
                "job_title": "Backend Engineer",
                "company": "Acme",
                "job_description": "Need Python, FastAPI, Docker, and SQL.",
            },
        )
        assert prev.status_code == 200
        assert prev.json()["tailored"]["match_score"] > 0
        assert "Maya Lin" in prev.json()["html"]

        # Network QR info endpoint (local and behind HTTPS proxy)
        net = client.get("/api/network-info")
        assert net.status_code == 200
        assert net.json()["port"] == 8000
        for ep in net.json()["endpoints"]:
            assert "<svg" in ep["qr_svg"]

        net_pub = client.get(
            "/api/network-info",
            headers={"x-forwarded-proto": "https", "x-forwarded-host": "autoapply.example.com"},
        )
        assert net_pub.status_code == 200
        assert net_pub.json()["public_origin"] == "https://autoapply.example.com"
        assert net_pub.json()["endpoints"][0]["url"] == "https://autoapply.example.com"
        assert "<svg" in net_pub.json()["endpoints"][0]["qr_svg"]

        # Enable PIN protection and verify remote (forwarded) requests are locked until unlocked
        pin_set = client.put(
            "/api/settings",
            json={
                "provider": "none",
                "model": "",
                "api_key": "",
                "headless": True,
                "use_system_chrome": False,
                "slow_mo_ms": 0,
                "default_auto_submit": True,
                "default_tailor_resume": True,
                "confidence_threshold": 0.78,
                "pin_enabled": True,
                "new_pin": "2468",
                "require_pin_on_localhost": False,
            },
        )
        assert pin_set.status_code == 200
        assert pin_set.json()["pin_enabled"] is True
        assert pin_set.json()["has_pin"] is True

        # Localhost stays unlocked when require_pin_on_localhost is False
        assert client.get("/api/auth/status").json()["locked"] is False

        # Remote phone/tunnel client (simulated with x-forwarded-for and isolated cookie jar)
        remote_client = TestClient(main_mod.app)
        r_status = remote_client.get("/api/auth/status", headers={"x-forwarded-for": "192.168.1.55"})
        assert r_status.status_code == 200
        assert r_status.json()["locked"] is True

        assert remote_client.get("/api/jobs", headers={"x-forwarded-for": "192.168.1.55"}).status_code == 401
        assert remote_client.post(
            "/api/auth/unlock",
            json={"pin": "0000"},
            headers={"x-forwarded-for": "192.168.1.55"},
        ).status_code == 401

        ok_unlock = remote_client.post(
            "/api/auth/unlock",
            json={"pin": "2468"},
            headers={"x-forwarded-for": "192.168.1.55"},
        )
        assert ok_unlock.status_code == 200
        assert remote_client.get("/api/jobs", headers={"x-forwarded-for": "192.168.1.55"}).status_code == 200

        remote_client.post("/api/auth/logout")
        assert remote_client.get("/api/jobs", headers={"x-forwarded-for": "192.168.1.55"}).status_code == 401

        # Cloud mode + env PIN bootstrap check
        from backend.auth import bootstrap_env_pin
        from backend.config import is_cloud_mode

        cloud_db = Database(db_path=tmp_path / "cloud.db")
        monkeypatch.setenv("AUTOAPPLY_CLOUD_MODE", "true")
        monkeypatch.setenv("AUTOAPPLY_ACCESS_PIN", "9988")
        assert is_cloud_mode() is True
        bootstrap_env_pin(cloud_db)
        cloud_settings = cloud_db.get_settings()
        assert cloud_settings.pin_enabled is True
        assert cloud_settings.require_pin_on_localhost is True
        assert cloud_settings.pin_hash != "9988"

        # Remote browser status returns False when no paused page exists
        b_status = client.get("/api/jobs/nonexistent/browser/status")
        assert b_status.status_code == 200
        assert b_status.json()["has_live_session"] is False

        # Backup export & restore
        client.post(
            "/api/qa",
            json={"question_pattern": "Notice period?", "answer": "2 weeks", "category": "custom"},
        )
        bak = client.get("/api/backup")
        assert bak.status_code == 200
        bak_data = bak.json()
        assert bak_data["profile"]["personal"]["email"] == "maya.lin@example.com"
        assert len(bak_data["qa_bank"]) >= 1

        restored = client.post("/api/backup", json=bak_data)
        assert restored.status_code == 200
        assert restored.json()["restored"] is True

        # Storage status + tailored resume DB fallback recovery
        st = client.get("/api/storage-status")
        assert st.status_code == 200
        assert st.json()["backend"] == "sqlite"

        from backend.models import JobRecord, TailoredResumeData

        job_rec = JobRecord(
            url="https://example.com/job/1",
            title="Full-Stack Engineer",
            tailored_resume_json_path=str(tmp_path / "missing_file.json"),
        )
        test_db.save_job(job_rec)
        t_data = TailoredResumeData(headline="Full-Stack Engineer", summary="React and Node.js developer.")
        test_db.save_tailored_artifact(job_rec.id, t_data.model_dump_json())
        html_resp = client.get(f"/api/jobs/{job_rec.id}/resume-html")
        assert html_resp.status_code == 200
        assert "Full-Stack Engineer" in html_resp.text

        # Master PDF + LaTeX upload, test-compile endpoint, and preview-tailor LaTeX mode
        import io
        from pypdf import PdfWriter

        buf = io.BytesIO()
        pw = PdfWriter()
        pw.add_blank_page(width=200, height=200)
        pw.write(buf)
        pdf_bytes = buf.getvalue()

        up_pdf = client.post(
            "/api/profile/upload-resume",
            files={"file": ("master_resume.pdf", pdf_bytes, "application/pdf")},
        )
        assert up_pdf.status_code == 200
        assert up_pdf.json()["has_master_pdf"] is True
        got_master_pdf = client.get("/api/profile/master-pdf")
        assert got_master_pdf.status_code == 200
        assert got_master_pdf.content == pdf_bytes

        sample_tex = r"""\documentclass[10.5pt,a4paper]{article}
\begin{document}
\section{SUMMARY}
Developer using Python and React, seeking a software engineering role.
\section{TECHNICAL SKILLS}
\textbf{Languages:} Java, Python, SQL
\end{document}"""
        up_tex = client.post(
            "/api/profile/upload-latex",
            files={"file": ("resume.tex", sample_tex.encode("utf-8"), "application/x-tex")},
        )
        assert up_tex.status_code == 200
        assert "\\documentclass" in up_tex.json()["base_resume_latex"]

        prev_tex = client.post(
            "/api/resumes/preview-tailor",
            json={
                "job_title": "Python Backend Developer",
                "company": "BetaCo",
                "job_description": "Need Python and SQL experience.",
            },
        )
        assert prev_tex.status_code == 200
        prev_body = prev_tex.json()
        assert prev_body["latex_mode"] is True
        assert "Python Backend Developer" in prev_body["tailored_latex"]
        assert "Python, SQL, Java" in prev_body["tailored_latex"]

        # Exact Master PDF mode vs LaTeX tailored mode in database/job download endpoints
        job_master = JobRecord(url="https://example.com/job/master", title="SWE", tailor_resume=False, resume_source_mode="master_pdf")
        test_db.save_job(job_master)
        test_db.save_job_resume_pdf(job_master.id, pdf_bytes)
        dl_master = client.get(f"/api/jobs/{job_master.id}/resume-pdf")
        assert dl_master.status_code == 200
        assert dl_master.content == pdf_bytes
        assert dl_master.headers["content-disposition"].startswith("inline;")

        # Disk-backed PDF still returns inline by default and attachment with ?download=1
        disk_pdf = tmp_path / "disk_resume.pdf"
        disk_pdf.write_bytes(pdf_bytes)
        job_disk = JobRecord(url="https://example.com/job/disk", title="SWE", tailored_resume_pdf_path=str(disk_pdf))
        test_db.save_job(job_disk)
        disk_inline = client.get(f"/api/jobs/{job_disk.id}/resume-pdf")
        assert disk_inline.status_code == 200
        assert disk_inline.headers["content-disposition"].startswith("inline;")
        disk_dl = client.get(f"/api/jobs/{job_disk.id}/resume-pdf?download=1")
        assert disk_dl.status_code == 200
        assert disk_dl.headers["content-disposition"].startswith("attachment;")

        job_latex = JobRecord(url="https://example.com/job/latex", title="Python Dev", tailor_resume=True, resume_source_mode="latex_tailored")
        test_db.save_job(job_latex)
        test_db.save_job_resume_tex(job_latex.id, prev_body["tailored_latex"])
        dl_tex = client.get(f"/api/jobs/{job_latex.id}/resume-tex?download=1")
        assert dl_tex.status_code == 200
        assert dl_tex.headers["content-disposition"].startswith("attachment;")
        assert "Python Backend Developer" in dl_tex.text


@pytest.mark.asyncio
async def test_runner_master_pdf_vs_latex_tailor_modes(
    tmp_path: Path, mock_server_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.config as cfg_mod
    import backend.automation.base as base_mod
    import backend.automation.runner as runner_mod
    import backend.latex_engine as latex_mod
    from backend.models import JobRecord

    monkeypatch.setattr(base_mod, "SCREENSHOTS_DIR", tmp_path / "screenshots")
    monkeypatch.setattr(runner_mod, "RESUMES_DIR", tmp_path / "resumes")
    monkeypatch.setattr(runner_mod, "TAILORED_DIR", tmp_path / "tailored")
    monkeypatch.setattr(cfg_mod, "BROWSER_PROFILE_DIR", tmp_path / "browser")
    monkeypatch.setattr(runner_mod, "BROWSER_PROFILE_DIR", tmp_path / "browser")

    db = Database(db_path=tmp_path / "modes.db")
    profile = _build_profile()
    profile.base_resume_filename = "Om_Master.pdf"
    profile.base_resume_latex = r"""\documentclass[10.5pt,a4paper]{article}
\begin{document}
\section{SUMMARY}
Engineer building web applications, seeking a software engineering role.
\section{TECHNICAL SKILLS}
\textbf{Languages:} Java, Python, SQL
\end{document}"""
    db.save_profile(profile)

    exact_master_pdf = b"%PDF-1.4\n%EXACT_MASTER_BYTES\n" + b"M" * 200 + b"\n%%EOF"
    db.save_master_resume_pdf(exact_master_pdf, "Om_Master.pdf")

    # 1. tailor_resume=False uses exact Master PDF bytes untouched
    mgr = runner_mod.AutomationManager(db)
    job_exact = JobRecord(url=f"{mock_server_url}/greenhouse", auto_submit=True, tailor_resume=False)
    db.save_job(job_exact)
    await mgr._execute_job(job_exact.id, {}, None)
    loaded_exact = db.get_job(job_exact.id)
    assert loaded_exact is not None
    assert loaded_exact.resume_source_mode == "master_pdf"
    assert db.get_job_resume_pdf(job_exact.id) == exact_master_pdf
    assert loaded_exact.status == JobStatus.SUBMITTED

    # 2. tailor_resume=True compiles tailored LaTeX into PDF
    compiled_latex_pdf = b"%PDF-1.4\n%COMPILED_LATEX_TAILORED\n" + b"L" * 200 + b"\n%%EOF"

    def _fake_compile(tex_source: str, output_pdf_path: Path, timeout_s: int = 45):
        output_pdf_path.parent.mkdir(parents=True, exist_ok=True)
        output_pdf_path.write_bytes(compiled_latex_pdf)
        return True, "", "pdflatex"

    monkeypatch.setattr(runner_mod, "compile_latex_to_pdf", _fake_compile)
    monkeypatch.setattr(latex_mod, "compile_latex_to_pdf", _fake_compile)

    job_tex = JobRecord(url=f"{mock_server_url}/greenhouse", auto_submit=True, tailor_resume=True)
    db.save_job(job_tex)
    await mgr._execute_job(job_tex.id, {}, None)

    loaded_tex = db.get_job(job_tex.id)
    assert loaded_tex is not None
    assert loaded_tex.resume_source_mode == "latex_tailored"
    assert db.get_job_resume_pdf(job_tex.id) == compiled_latex_pdf
    saved_tex = db.get_job_resume_tex(job_tex.id) or ""
    assert "\\textbf{Languages:}" in saved_tex
    assert loaded_tex.status == JobStatus.SUBMITTED

    # 2b. Simulate user closing the external Playwright Chrome window between runs; manager must recover seamlessly
    assert mgr._context is not None
    await mgr._context.close()
    job_recover = JobRecord(url=f"{mock_server_url}/greenhouse", auto_submit=True, tailor_resume=False)
    db.save_job(job_recover)
    await mgr._execute_job(job_recover.id, {}, None)
    await mgr.shutdown()
    loaded_rec = db.get_job(job_recover.id)
    assert loaded_rec is not None
    assert loaded_rec.status == JobStatus.SUBMITTED

    # 3. External career portal redirecting to Workday Sign-In & Security Check detection
    from playwright.async_api import async_playwright as _ap

    async with _ap() as p:
        b = await p.chromium.launch(headless=True)
        pg = await b.new_page()
        await pg.set_content("<html><head><title>Just a moment...</title></head><body><p>Security Check</p><p>Support ID: abc123</p></body></html>")
        sec_msg = await detect_captcha_or_block(pg)
        assert sec_msg is not None and "Security Check" in sec_msg

        # Mock Career Portal Apply -> Workday chooser ('Apply Manually') -> Workday signInContent
        pg2 = await b.new_page()
        await pg2.set_content(
            """<!DOCTYPE html><html><head><title>Associate, Front-end Developer</title></head><body>
              <div id="portal-landing">
                <a href="#wd" onclick="event.preventDefault(); document.getElementById('portal-landing').style.display='none'; setTimeout(() => { document.getElementById('wd-start').style.display='block'; }, 300);">Apply Now</a>
              </div>
              <div id="wd-start" data-automation-id="workdayApplication" style="display:none;">
                <h2>Start Your Application</h2>
                <button type="button" onclick="document.getElementById('wd-start').style.display='none'; document.getElementById('wd-signin').style.display='block';">Apply Manually</button>
              </div>
              <div id="wd-signin" data-automation-id="signInContent" style="display:none;">
                <input type="email" /><input type="password" />
                <button data-automation-id="signInSubmitButton">Sign In</button>
              </div>
            </body></html>"""
        )
        from backend.automation.workday import run_workday_flow

        out_wd = await run_workday_flow(
            page=pg2,
            job_id="wd_redir",
            profile=profile,
            resolver=FieldResolver(profile=profile, db=db),
            resume_pdf_path=None,
            auto_submit=False,
            confidence_threshold=0.78,
            log_fn=lambda _l, _m: None,
        )
        assert out_wd.status == JobStatus.WAITING_USER
        assert "sign-in" in out_wd.pause_reason.lower()

        # 4. Workday selectinput cascading submenu + delayed pill rendering + stale pill cleanup
        profile.personal.country = "India"
        profile.personal.phone_country_code = "+91"
        pg3 = await b.new_page()
        await pg3.set_content(
            """<!DOCTYPE html><html><body>
              <div id="wd-form">
                <h2 data-automation-id="pageHeaderTitle">My Information</h2>
                <div data-automation-id="formField-source">
                  <label for="srcInp">How Did You Hear About Us? *</label>
                  <div data-automation-id="multiselectInputContainer">
                    <ul id="src-pills"></ul>
                    <input id="srcInp" type="text" data-uxi-widget-type="selectinput" data-uxi-multiselect-id="inp_src" />
                  </div>
                </div>
                <div data-automation-id="formField-countryCode">
                  <label for="ccInp">Country Phone Code *</label>
                  <div data-automation-id="multiselectInputContainer">
                    <ul id="cc-pills">
                      <li data-automation-id="selectedItem" data-uxi-widget-type="selectinputlistitem">
                        <span>Albania (+355)</span>
                        <button type="button" data-automation-id="DELETE_charm" onclick="this.parentElement.remove()">x</button>
                      </li>
                    </ul>
                    <input id="ccInp" type="text" data-uxi-widget-type="selectinput" data-uxi-multiselect-id="inp_cc" />
                  </div>
                </div>
                <button type="button" data-automation-id="bottom-navigation-next-button" onclick="
                  const s = document.querySelectorAll('#src-pills li').length;
                  const c = document.getElementById('cc-pills').innerText;
                  if (s && c.includes('India (+91)')) {
                    document.body.innerHTML = '<h2>Thank you for applying!</h2>';
                  }
                ">Save and Continue</button>
              </div>
              <div id="popup" role="listbox" style="display:none;"></div>
              <script>
                const popup = document.getElementById('popup');
                const srcInp = document.getElementById('srcInp');
                const ccInp = document.getElementById('ccInp');
                function showSrcCategories() {
                  popup.style.display = 'block';
                  popup.innerHTML = `
                    <div role="option" data-automation-id="promptOption" onclick="openCareerSub()">Career Site</div>
                    <div role="option" data-automation-id="promptOption">Event</div>`;
                }
                window.openCareerSub = function() {
                  popup.innerHTML = '<div>Searching...</div>';
                  setTimeout(() => {
                    popup.innerHTML = `
                      <div role="option" data-automation-id="backButton">Back</div>
                      <div role="option"><div data-automation-id="promptOption" onclick="pickSrc('blackrock.com Career Website')">blackrock.com Career Website</div></div>`;
                  }, 400);
                };
                window.pickSrc = function(txt) {
                  popup.style.display = 'none';
                  setTimeout(() => {
                    document.getElementById('src-pills').innerHTML = `<li data-uxi-widget-type="selectinputlistitem">${txt}</li>`;
                  }, 350);
                };
                window.pickCountry = function(txt) {
                  popup.style.display = 'none';
                  setTimeout(() => {
                    document.getElementById('cc-pills').innerHTML = `<li data-automation-id="selectedItem" data-uxi-widget-type="selectinputlistitem">${txt}</li>`;
                  }, 600);
                };
                srcInp.addEventListener('click', showSrcCategories);
                ccInp.addEventListener('click', () => {
                  popup.style.display = 'block';
                  popup.innerHTML = `<div role="option" data-automation-id="promptOption">United States of America (+1)</div>`;
                });
                ccInp.addEventListener('keydown', (e) => {
                  if (e.key === 'Enter' && ccInp.value.toLowerCase().includes('india')) {
                    popup.style.display = 'block';
                    popup.innerHTML = `<div role="option" data-automation-id="promptOption" onclick="pickCountry('India (+91)')">India (+91)</div>`;
                  }
                });
              </script>
            </body></html>"""
        )
        out_wd3 = await run_workday_flow(
            page=pg3,
            job_id="wd_sel",
            profile=profile,
            resolver=FieldResolver(profile=profile, db=db),
            resume_pdf_path=None,
            auto_submit=True,
            confidence_threshold=0.78,
            log_fn=lambda _l, _m: None,
        )
        assert out_wd3.status == JobStatus.SUBMITTED
        assert "India (+91)" in (await pg3.content()) or out_wd3.filled_summary.get("Country Phone Code")
        await b.close()


@pytest.mark.asyncio
async def test_avature_cookie_reload_and_with_resume_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from backend.automation.base import dismiss_cookie_banners, extract_job_details
    from backend.automation.detector import detect_platform, detect_login_wall
    from backend.automation.generic_ats import run_generic_ats_flow
    import backend.automation.base as base_mod

    monkeypatch.setattr(base_mod, "SCREENSHOTS_DIR", tmp_path / "screenshots")

    class _AvatureHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            if self.path.startswith("/ApplicationMethods"):
                body = b"""<!DOCTYPE html><html><head><title>Technical Support Specialist</title></head><body>
                  <div class="CookieBannerWidget" id="cookies-wrapper" role="dialog" style="position:fixed;inset:0;background:#fff;z-index:99;">
                    <p>This portal uses essential cookies.</p>
                    <button id="cookies-reject-all-button" type="button" onclick="
                      document.cookie = 'cookie_ok=1';
                      document.getElementById('cookies-wrapper').style.display='none';
                      setTimeout(() => { window.location.reload(); }, 950);
                    ">Reject all</button>
                  </div>
                  <script>
                    if (document.cookie.includes('cookie_ok=1')) {
                      document.getElementById('cookies-wrapper').style.display = 'none';
                    }
                  </script>
                  <h1>Technical Support Specialist</h1>
                  <h2>First time here?</h2>
                  <a id="methodButton--file" href="#upload" onclick="event.preventDefault(); document.getElementById('hiddenRes').click();">With resume</a>
                  <form id="manualRegisterMethodsForm" style="display:none;" onsubmit="event.preventDefault(); window.location.href='/PersonalInfo?uploaded=1';">
                    <input id="hiddenRes" type="file" onchange="if (this.files.length) { document.getElementById('manualRegisterMethodsForm').style.display='block'; }" />
                    <button id="manualContinueBtn" type="submit">Continue</button>
                  </form>
                  <h2>Already registered?</h2>
                  <form id="submitForm">
                    <label for="username">Username</label><input id="username" type="text" required />
                    <label for="password">Password</label><input id="password" type="password" required />
                    <button id="login" type="button">Log in</button>
                  </form>
                </body></html>"""
            elif self.path.startswith("/PersonalInfo"):
                body = b"""<!DOCTYPE html><html><head><title>Personal Information</title></head><body>
                  <h1>Personal information</h1>
                  <form onsubmit="event.preventDefault(); document.body.innerHTML='<h2>Thank you for applying! Your application has been submitted.</h2>';">
                    <label for="fn">First Name *</label><input id="fn" name="firstName" required />
                    <label for="em">Email *</label><input id="em" type="email" name="email" required />
                    <button type="submit">Submit Application</button>
                  </form>
                </body></html>"""
            else:
                body = b"<html><body>OK</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _AvatureHandler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    try:
        db = Database(db_path=tmp_path / "avature.db")
        profile = _build_profile()
        db.save_profile(profile)
        dummy_pdf = tmp_path / "master.pdf"
        dummy_pdf.write_bytes(b"%PDF-1.4\n%AVATURE\n%%EOF")

        assert detect_platform("https://kyndryl.avature.net/en_US/careersmarketplace/ApplicationMethods?jobId=13320", "") == "Avature"

        from playwright.async_api import async_playwright as _ap

        async with _ap() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.goto(f"http://127.0.0.1:{port}/ApplicationMethods?jobId=13320", wait_until="domcontentloaded")

            _, company, _, _ = await extract_job_details(
                page, "https://kyndryl.avature.net/en_US/careersmarketplace/ApplicationMethods?jobId=13320"
            )
            assert company == "Kyndryl"

            await dismiss_cookie_banners(page)
            # Login wall must NOT false-positive when 'With resume' guest method is visible alongside 'Already registered?'
            assert await detect_login_wall(page) is None

            out = await run_generic_ats_flow(
                page=page,
                job_id="avature_test",
                profile=profile,
                resolver=FieldResolver(profile=profile, db=db),
                resume_pdf_path=dummy_pdf,
                auto_submit=True,
                confidence_threshold=0.78,
                log_fn=lambda _l, _m: None,
            )
            assert out.status == JobStatus.SUBMITTED
            assert out.filled_summary.get("First Name") == profile.personal.first_name
            await browser.close()
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.asyncio
async def test_universal_register_signin_and_workday_step2_and_loop_breaker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.automation.base as base_mod
    import backend.automation.runner as runner_mod
    from backend.automation.detector import detect_auth_mode
    from backend.automation.workday import run_workday_flow
    from backend.models import JobRecord

    monkeypatch.setattr(base_mod, "SCREENSHOTS_DIR", tmp_path / "screenshots")
    db = Database(db_path=tmp_path / "reg.db")
    profile = _build_profile()
    profile.personal.country = "India"
    profile.personal.state = "Maharashtra"
    profile.personal.phone_country_code = "+91"
    profile.experience[0].start_date = "Dec 2024"
    profile.experience[0].end_date = "Jan 2025"
    profile.experience[0].current = False
    profile.education[0].degree = "B.E."
    profile.education[0].start_date = "2022"
    profile.education[0].end_date = "2026"
    db.save_profile(profile)

    mgr = runner_mod.AutomationManager(db)
    job_reg = JobRecord(url="https://example.com/apply")
    db.save_job(job_reg)

    from playwright.async_api import async_playwright as _ap

    async with _ap() as p:
        browser = await p.chromium.launch(headless=True)
        pg_reg = await browser.new_page()
        await pg_reg.set_content(
            """<!DOCTYPE html><html><head><title>Register</title></head><body>
              <h2>Create Account</h2>
              <form id="regForm">
                <label for="fn">First Name</label><input id="fn" name="firstName" type="text" />
                <label for="ln">Last Name</label><input id="ln" name="lastName" type="text" />
                <label for="cc">Country phone code *</label>
                <a id="cc" role="button" aria-haspopup="listbox" onclick="openRegMenu('cc', ['Select an option', 'Albania (+355)', 'British Indian Ocean Territory (+246)', 'India (+91)'])">Select an option</a>
                <label for="ph">Phone number *</label><input id="ph" type="tel" required />
                <label for="cty">Country *</label>
                <a id="cty" role="button" aria-haspopup="listbox" onclick="openRegMenu('cty', ['Select an option', 'British Indian Ocean Territory', 'India'])">Select an option</a>
                <label for="st">State/Province *</label>
                <select id="st" required><option value="">Select</option></select>
                <label for="em">Username / Email</label><input id="em" name="username" type="text" />
                <label for="p1">Password</label><input id="p1" type="password" />
                <label for="p2">Confirm Password</label><input id="p2" name="confirmPassword" type="password" />
                <label><input id="agree" type="checkbox" /> I agree to the privacy policy</label>
                <button type="submit">Register</button>
              </form>
              <div id="regMenu" role="listbox" style="display:none;"></div>
              <script>
                window.openRegMenu = function(targetId, opts) {
                  const m = document.getElementById('regMenu');
                  m.style.display = 'block';
                  m.innerHTML = opts.map(o => `<li onclick="pickRegOpt('${targetId}', this.innerText)">${o}</li>`).join('');
                };
                window.pickRegOpt = function(targetId, val) {
                  document.getElementById(targetId).innerText = val;
                  document.getElementById('regMenu').style.display = 'none';
                  if (targetId === 'cty' && val === 'India') {
                    document.getElementById('st').innerHTML = '<option value="MH">Maharashtra</option>';
                  }
                };
                document.getElementById('regForm').addEventListener('submit', function(e) {
                  e.preventDefault();
                  const fn = document.getElementById('fn').value;
                  const cc = document.getElementById('cc').innerText.trim();
                  const ph = document.getElementById('ph').value;
                  const cty = document.getElementById('cty').innerText.trim();
                  const st = document.getElementById('st').value;
                  const em = document.getElementById('em').value;
                  const p1 = document.getElementById('p1').value;
                  const p2 = document.getElementById('p2').value;
                  const ok = document.getElementById('agree').checked;
                  if (fn && cc.includes('+91') && ph && cty === 'India' && st === 'MH' && em && p1 && p1 === p2 && ok) {
                    document.body.innerHTML = '<h2>Personal Information</h2><input name="city" />';
                  }
                });
              </script>
            </body></html>"""
        )
        assert await detect_auth_mode(pg_reg) == "register"
        mgr._paused_pages[job_reg.id] = pg_reg
        st = await mgr.get_paused_browser_status(job_reg.id)
        assert st["auth_mode"] == "register" and st["is_login_wall"] is True

        res = await mgr.signin_paused_browser(job_reg.id, "user@example.com", "TestPass#123", create_account=False)
        assert res["signed_in"] is True
        assert "Personal Information" in (await pg_reg.content())

        # Workday Step 2 (My Experience): Degree fuzzy match + MM/YYYY + loop-breaker capturing _live_options
        pg_wd2 = await browser.new_page()
        await pg_wd2.set_content(
            """<!DOCTYPE html><html><body>
              <h2 data-automation-id="pageHeaderTitle">My Experience</h2>
              <div data-automation-id="workExperienceSection">
                <input data-automation-id="jobTitle" />
                <input data-automation-id="company" />
                <input data-automation-id="dateSectionMonth-input" />
                <input data-automation-id="dateSectionYear-input" />
                <input data-automation-id="dateSectionMonth-input" />
                <input data-automation-id="dateSectionYear-input" />
              </div>
              <div data-automation-id="educationSection">
                <input data-automation-id="school" />
                <button id="degBtn" type="button" aria-haspopup="listbox" onclick="openDegMenu()">Select One</button>
                <input data-automation-id="dateSectionMonth-input" />
                <input data-automation-id="dateSectionYear-input" />
                <input data-automation-id="dateSectionMonth-input" />
                <input data-automation-id="dateSectionYear-input" />
              </div>
              <div>
                <label for="secBtn">Security Clearance *</label>
                <button id="secBtn" type="button" aria-haspopup="listbox" required onclick="openClearance()">Select One</button>
              </div>
              <div id="menu" role="listbox" style="display:none;"></div>
              <script>
                window.openDegMenu = function() {
                  const m = document.getElementById('menu');
                  m.style.display = 'block';
                  m.innerHTML = `<div role="option">Bachelor Degree (Poland)</div><div role="option" onclick="pickDeg(this.innerText)">Bachelor's Degree</div><div role="option">Master's Degree</div>`;
                };
                window.pickDeg = function(v) {
                  document.getElementById('degBtn').innerText = v;
                  document.getElementById('menu').style.display = 'none';
                };
                window.openClearance = function() {
                  const m = document.getElementById('menu');
                  m.style.display = 'block';
                  m.innerHTML = `<div role="option">Secret</div><div role="option">Top Secret</div>`;
                };
              </script>
            </body></html>"""
        )
        resolver = FieldResolver(
            profile=profile,
            db=db,
            user_answers={"Security Clearance": "InvalidOption"},
        )
        out_wd2 = await run_workday_flow(
            page=pg_wd2,
            job_id="wd_step2",
            profile=profile,
            resolver=resolver,
            resume_pdf_path=None,
            auto_submit=False,
            confidence_threshold=0.78,
            log_fn=lambda _l, _m: None,
        )
        assert (await pg_wd2.locator('[data-automation-id="educationSection"] #degBtn').inner_text()).strip() == "Bachelor's Degree"
        assert (await pg_wd2.locator('[data-automation-id="workExperienceSection"] [data-automation-id="dateSectionMonth-input"]').first.input_value()) == "12"
        assert (await pg_wd2.locator('[data-automation-id="workExperienceSection"] [data-automation-id="dateSectionYear-input"]').first.input_value()) == "2024"
        assert out_wd2.status == JobStatus.WAITING_USER
        assert len(out_wd2.pending_questions) == 1
        pq = out_wd2.pending_questions[0]
        assert pq.label == "Security Clearance"
        assert set(pq.options) >= {"Secret", "Top Secret"}
        assert pq.suggested_answer == ""  # anti-loop reset since user's invalid option wasn't in live options
        await browser.close()
