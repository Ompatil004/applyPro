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
    if "recruitee.com" in u or "recruitee" in h:
        return "Recruitee"
    if "smartrecruiters.com" in u:
        return "SmartRecruiters"
    if "icims.com" in u:
        return "iCIMS"
    if "avature.net" in u or "avature" in h:
        return "Avature"
    return "Career Portal"


async def detect_captcha_or_block(page: Page) -> Optional[str]:
    """Detect active interactive CAPTCHA or anti-bot verification gates (ignoring passive invisible badges)."""
    try:
        finding = await page.evaluate(
            """() => {
                const isBoxVisible = (el) => {
                    if (!el) return false;
                    const s = window.getComputedStyle(el);
                    if (s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0') return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 12 && r.height > 12;
                };

                const titleLow = (document.title || '').toLowerCase();
                const bodyText = (document.body?.innerText || '').toLowerCase();
                const blockPhrases = [
                    'verify you are human',
                    'are you a robot',
                    'complete the security check',
                    'checking your browser before accessing',
                    'attention required! | cloudflare',
                    'enable javascript and cookies to continue'
                ];
                for (const phrase of blockPhrases) {
                    if (bodyText.includes(phrase)) {
                        return `Human verification gate detected ("${phrase}").`;
                    }
                }
                if (
                    (bodyText.includes('security check') && (bodyText.includes('support id') || titleLow.includes('just a moment'))) ||
                    (titleLow.includes('just a moment') && bodyText.length < 400)
                ) {
                    return 'Security / bot verification check detected ("Security Check").';
                }

                // Active visual challenge popups (e.g. reCAPTCHA image grid)
                const challengeFrames = document.querySelectorAll('iframe[src*="recaptcha"][src*="bframe"], iframe[src*="hcaptcha"][src*="challenge"]');
                for (const frame of challengeFrames) {
                    if (isBoxVisible(frame)) {
                        return 'Active CAPTCHA challenge popup detected.';
                    }
                }

                const selectors = [
                    'iframe[src*="recaptcha"]',
                    'iframe[src*="hcaptcha"]',
                    'iframe[src*="challenges.cloudflare.com"]',
                    '.g-recaptcha',
                    '.h-captcha',
                    '[data-sitekey]',
                    '.cf-turnstile'
                ];
                for (const sel of selectors) {
                    const nodes = document.querySelectorAll(sel);
                    for (const el of nodes) {
                        if (el.closest('.grecaptcha-badge')) continue;
                        if (el.getAttribute('data-size') === 'invisible') continue;
                        const src = (el.getAttribute('src') || '').toLowerCase();
                        if (src.includes('size=invisible')) continue;
                        if (isBoxVisible(el)) {
                            return 'CAPTCHA / anti-bot verification widget detected.';
                        }
                    }
                }
                return null;
            }"""
        )
        if finding:
            if "security check" in finding.lower():
                return (
                    f"{finding} If the employer blocks cloud datacenter IPs, inspect Live Browser below "
                    "or run AutoApply locally from your laptop."
                )
            return f"{finding} Complete verification in Live Browser below, then tap Resume Automation."
    except Exception:
        pass
    return None


async def has_blocking_interstitial(page: Page) -> Optional[str]:
    """Detect full-page anti-bot block when no fillable form inputs are present."""
    msg = await detect_captcha_or_block(page)
    if not msg:
        return None
    try:
        has_inputs = await page.evaluate(
            """() => {
                const inputs = document.querySelectorAll('input:not([type="hidden"]):not([type="submit"]), textarea, select');
                return Array.from(inputs).some(el => {
                    const r = el.getBoundingClientRect();
                    return r.width > 20 && r.height > 14 && window.getComputedStyle(el).display !== 'none';
                });
            }"""
        )
    except Exception:
        return None
    if not has_inputs or "Human verification gate" in msg or "Active CAPTCHA challenge popup" in msg:
        return msg
    return None


async def detect_login_wall(page: Page) -> Optional[str]:
    """Detect sign-in / create-account walls so the user can authenticate cleanly in-app."""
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
                const guestMethodBtn = Array.from(document.querySelectorAll('a, button')).filter(isVisible).some(el => {
                    const id = (el.id || '').toLowerCase();
                    const t = (el.innerText || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                    return (
                        id === 'methodbutton--file'
                        || id.startsWith('methodbutton--')
                        || Boolean(el.closest('#manualRegisterMethodsForm'))
                        || t === 'with resume'
                        || t === 'upload resume'
                        || t === 'upload from computer'
                        || t === 'apply manually'
                        || t === 'fill manually'
                        || t.includes('continue without')
                    );
                });
                if (pwInputs.length > 0 && !guestMethodBtn && (appInputs.length === 0 || pwInputs.length >= 2)) {
                    return 'Account sign-in / registration required before continuing.';
                }
                const authChooser = Array.from(document.querySelectorAll('button, a')).filter(isVisible).some(el => {
                    const t = (el.innerText || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                    return t === 'sign in with email' || t === 'continue with email' || t === 'sign in with google';
                });
                if (authChooser && appInputs.length === 0 && !guestMethodBtn) {
                    return 'Account sign-in required before accessing the application form.';
                }
                return null;
            }"""
        )
        if finding:
            return f"{finding} Enter your credentials in Quick Portal Sign-In / Create Account below (or use Live Browser), then tap Continue."
    except Exception:
        pass
    return None


async def detect_auth_mode(page: Page) -> str:
    """Return 'register' | 'email_verify' | 'login' | 'none' for the currently visible screen."""
    try:
        mode = await page.evaluate(
            """() => {
                const isVisible = (el) => {
                    if (!el) return false;
                    const style = window.getComputedStyle(el);
                    return style.display !== 'none' && style.visibility !== 'hidden' && (el.offsetWidth > 0 || el.offsetHeight > 0);
                };
                const txt = (document.body?.innerText || '').toLowerCase();
                if (
                    txt.includes('verification code') ||
                    txt.includes('verify your account') ||
                    txt.includes('verify your email')
                ) {
                    return 'email_verify';
                }
                const createBtn = document.querySelector('[data-automation-id="createAccountSubmitButton"], [data-automation-id="verifyPassword"]');
                if (isVisible(createBtn)) return 'register';
                const pwInputs = Array.from(document.querySelectorAll('input[type="password"]')).filter(isVisible);
                if (pwInputs.length >= 2) return 'register';
                if (pwInputs.length === 1) {
                    const regBtn = Array.from(document.querySelectorAll('button, input[type="submit"], h1, h2')).filter(isVisible).some(el => {
                        const t = (el.innerText || el.value || '').trim().toLowerCase();
                        return /^(register|create account|sign up|create your account)$/.test(t) || t.includes('create account') || t.includes('register to apply');
                    });
                    if (regBtn) return 'register';
                    return 'login';
                }
                const wdSignIn = document.querySelector('[data-automation-id="signInContent"], [data-automation-id="signInSubmitButton"]');
                if (isVisible(wdSignIn)) return 'login';
                return 'none';
            }"""
        )
        if mode and mode != "none":
            return str(mode)
    except Exception:
        pass
    return "login" if await detect_login_wall(page) else "none"
