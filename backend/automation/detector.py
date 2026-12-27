from __future__ import annotations

from typing import Optional
from playwright.async_api import Page


def detect_platform(url: str, html: str = "") -> str:
    u = url.lower()
    h = html.lower()
    if "myworkdayjobs.com" in u or "workday.com" in u or "data-automation-id=\"workday" in h or "wd-application" in h:
        return "Workday"
    if "greenhouse.io" in u or "grnhse_app" in h or "boards.greenhouse" in u:
        return "Greenhouse"
    if "lever.co" in u or "lever-jobs" in h:
        return "Lever"
    if "ashbyhq.com" in u or "ashby-job" in h:
        return "Ashby"
    if "smartrecruiters.com" in u:
        return "SmartRecruiters"
    if "icims.com" in u:
        return "iCIMS"
    return "Career Portal"


async def detect_captcha_or_block(page: Page) -> Optional[str]:
    """Detect CAPTCHA or anti-bot verification gates without attempting to bypass them."""
    try:
        finding = await page.evaluate(
            """() => {
                const selectors = [
                    'iframe[src*="recaptcha"]',
                    'iframe[src*="hcaptcha"]',
                    'iframe[src*="challenges.cloudflare.com"]',
                    '.g-recaptcha',
                    '.h-captcha',
                    '[data-sitekey]',
                    'input[name="cf-turnstile-response"]'
                ];
                for (const sel of selectors) {
                    const el = document.querySelector(sel);
                    if (el && (el.offsetWidth > 0 || el.offsetHeight > 0 || sel.includes('turnstile'))) {
                        return 'CAPTCHA / anti-bot verification widget detected.';
                    }
                }
                const bodyText = (document.body?.innerText || '').toLowerCase();
                const blockPhrases = [
                    'verify you are human',
                    'are you a robot',
                    'complete the security check',
                    'checking your browser before accessing',
                    'attention required! | cloudflare'
                ];
                for (const phrase of blockPhrases) {
                    if (bodyText.includes(phrase)) {
                        return `Human verification gate detected ("${phrase}").`;
                    }
                }
                return null;
            }"""
        )
        if finding:
            return f"{finding} Please complete verification in the browser window, then click Resume."
    except Exception:
        pass
    return None


async def detect_login_wall(page: Page) -> Optional[str]:
    """Detect sign-in / create-account walls so the user can authenticate manually."""
    try:
        finding = await page.evaluate(
            """() => {
                const isVisible = (el) => {
                    if (!el) return false;
                    const style = window.getComputedStyle(el);
                    return style.display !== 'none' && style.visibility !== 'hidden' && (el.offsetWidth > 0 || el.offsetHeight > 0);
                };
                const wdSignIn = document.querySelector('[data-automation-id="signInContent"], [data-automation-id="createAccountSubmitButton"], [data-automation-id="signInSubmitButton"]');
                if (isVisible(wdSignIn)) {
                    return 'Workday account sign-in / creation required.';
                }
                const pwInputs = Array.from(document.querySelectorAll('input[type="password"]')).filter(isVisible);
                const appInputs = Array.from(document.querySelectorAll('input[type="file"], input[name*="first" i], input[name*="resume" i], [data-automation-id="bottom-navigation-next-button"]')).filter(isVisible);
                if (pwInputs.length > 0 && appInputs.length === 0) {
                    return 'Account login required before accessing the application form.';
                }
                return null;
            }"""
        )
        if finding:
            return f"{finding} Please sign in inside the opened browser window (your session will be saved), then click Resume."
    except Exception:
        pass
    return None
