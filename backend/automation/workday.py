from __future__ import annotations

import re
from dataclasses import dataclass, field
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
from backend.automation.detector import detect_captcha_or_block, detect_login_wall, has_blocking_interstitial
from backend.database import normalize_question
from backend.models import JobStatus, MasterProfile, PendingQuestion


def build_fill_failure_question(
    field_meta: dict[str, Any],
    fid: str,
    suggested_value: str,
    confidence: float,
    resolver: FieldResolver,
) -> PendingQuestion:
    """Create a PendingQuestion with captured live portal options and anti-loop reset."""
    options = [str(o).strip() for o in (field_meta.get("_live_options") or field_meta.get("options") or []) if str(o).strip()]
    label = str(field_meta.get("label") or "")
    norm_lbl = normalize_question(label)
    user_tried = fid in resolver.user_answers or any(
        normalize_question(k) == norm_lbl and str(v).strip() for k, v in resolver.user_answers.items()
    )
    next_suggestion = suggested_value
    if user_tried and options and suggested_value not in options:
        next_suggestion = ""
    return PendingQuestion(
        field_id=fid,
        label=label,
        field_type=field_meta.get("field_type", "text"),
        required=True,
        options=options[:30],
        suggested_answer=next_suggestion,
        confidence=confidence,
    )


def _parse_month_year(raw: str) -> tuple[str, str]:
    """Parse common date strings like 'Dec 2024', '2024-12', '12/2024', or '2026' into (MM, YYYY)."""
    txt = (raw or "").strip()
    if not txt:
        return "", ""
    year_m = re.search(r"(19\d{2}|20\d{2})", txt)
    year = year_m.group(1) if year_m else ""
    num_m = re.search(r"\b(0?[1-9]|1[0-2])\s*[/\-]\s*(?:19|20)\d{2}\b|\b(?:19|20)\d{2}\s*[/\-]\s*(0?[1-9]|1[0-2])\b", txt)
    if num_m:
        mm = (num_m.group(1) or num_m.group(2) or "").zfill(2)
        return mm, year
    months = {
        "jan": "01", "feb": "02", "mar": "03", "apr": "04", "may": "05", "jun": "06",
        "jul": "07", "aug": "08", "sep": "09", "oct": "10", "nov": "11", "dec": "12",
    }
    low = txt.lower()
    for name, num in months.items():
        if re.search(rf"\b{name}[a-z]*\b", low):
            return num, year
    if year:
        return "06", year
    return "", ""


async def _normalize_stale_fields(page: Page, fields: list[dict[str, Any]], profile: MasterProfile) -> None:
    """Reset stale phone values in Phone Extension and wrong Country Phone Code pre-selections (e.g. Albania vs +91/India)."""
    expected_code_digits = re.sub(r"\D", "", profile.personal.phone_country_code or "")
    expected_country_low = (profile.personal.country or "").strip().lower()
    for f in fields:
        f_low = f["label"].lower()
        cur_val = str(f.get("current_value") or "").strip()
        if profile.personal.phone and "extension" in f_low and cur_val == profile.personal.phone.strip():
            try:
                ext_loc = page.locator(f'[data-autoapply-id="{f["field_id"]}"]').first
                await ext_loc.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest'})")
                await ext_loc.click(force=True, timeout=2000)
                await ext_loc.fill("")
                f["current_value"] = ""
            except Exception:
                pass
        elif any(tok in f_low for tok in ("country phone", "phone country", "dial code")) and cur_val:
            cur_low = cur_val.lower()
            matches_country = bool(expected_country_low and re.search(rf"\b{re.escape(expected_country_low)}\b", cur_low))
            matches_code = bool(expected_code_digits and expected_code_digits in cur_val)
            if (expected_country_low or expected_code_digits) and not (matches_country or matches_code):
                f["current_value"] = ""


async def prefill_non_credential_fields(
    page: Page,
    profile: MasterProfile,
    resolver: FieldResolver,
    log_fn: Callable[[str, str], None],
) -> dict[str, str]:
    """Fill visible non-credential fields (e.g. Country, State, Phone on Register pages) in 2 passes for cascading dropdowns."""
    filled: dict[str, str] = {}
    for pass_idx in range(2):
        fields = await _scan_form_fields(page)
        await _normalize_stale_fields(page, fields, profile)
        candidates = []
        for f in fields:
            cur_val = str(f.get("current_value") or "").strip()
            if cur_val:
                continue
            low = str(f.get("label") or "").lower()
            if any(cred in low for cred in ("email", "e-mail", "username", "password", "confirm", "verify")):
                continue
            candidates.append(f)
        if not candidates:
            break
        resolved_map, _ = await resolver.resolve_batch(candidates, confidence_threshold=0.78)
        changed = False
        for f in candidates:
            fid = f["field_id"]
            if fid in resolved_map and resolved_map[fid].confidence >= 0.78 and resolved_map[fid].value.strip():
                ok = await _fill_control(
                    page,
                    f,
                    resolved_map[fid].value,
                    log_fn,
                    country_hint=profile.personal.country,
                )
                if ok:
                    filled[f["label"]] = resolved_map[fid].value
                    changed = True
        if not changed or pass_idx == 1:
            break
        await page.wait_for_timeout(600)
    return filled


@dataclass
class AutomationOutcome:
    status: JobStatus
    pause_reason: str = ""
    pending_questions: list[PendingQuestion] = field(default_factory=list)
    filled_summary: dict[str, str] = field(default_factory=dict)
    pre_submit_screenshot_path: str = ""
    screenshot_path: str = ""
    submitted_url: str = ""
    error_message: str = ""


async def _scan_form_fields(page: Page) -> list[dict[str, Any]]:
    """Inspect visible form inputs, textareas, selects, radios, checkboxes, and ARIA listboxes."""
    return await page.evaluate(
        """() => {
            document.querySelectorAll('[data-autoapply-id]').forEach(el => el.removeAttribute('data-autoapply-id'));
            document.querySelectorAll('[data-autoapply-group]').forEach(el => el.removeAttribute('data-autoapply-group'));

            const isVisible = (el) => {
                if (!el) return false;
                const s = window.getComputedStyle(el);
                if (s.display === 'none' || s.visibility === 'hidden') return false;
                const rect = el.getBoundingClientRect();
                if (rect.width <= 0 || rect.height <= 0) return false;
                if (s.opacity === '0') {
                    // Microsoft Forms & custom UI libraries hide native radios/checkboxes at opacity:0 behind styled wrappers
                    const tag = el.tagName.toLowerCase();
                    const type = (el.getAttribute('type') || '').toLowerCase();
                    if (tag === 'input' && (type === 'radio' || type === 'checkbox')) {
                        const wrap = el.closest('[data-automation-id="choiceItem"], label, [role="radiogroup"], [role="group"], [data-automation-id="questionItem"]');
                        if (!wrap) return false;
                        const ws = window.getComputedStyle(wrap);
                        return ws.display !== 'none' && ws.visibility !== 'hidden' && ws.opacity !== '0';
                    }
                    return false;
                }
                return true;
            };

            const isGenericLabel = (s) => {
                const clean = (s || '').replace(/\\s+/g, ' ').replace(/[.:*]+$/g, '').trim();
                return !clean || /^(single line text|multi line text|single choice|multiple choice|enter your answer|your answer|short answer|long answer|type your answer|select an option|text)$/i.test(clean);
            };

            const getLabelText = (el) => {
                if (el.id) {
                    const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
                    if (lbl && !isGenericLabel(lbl.innerText)) return lbl.innerText.trim();
                }
                const wrapLbl = el.closest('label');
                if (wrapLbl && !isGenericLabel(wrapLbl.innerText)) return wrapLbl.innerText.trim();

                const ariaLbl = el.getAttribute('aria-label');
                if (ariaLbl && !isGenericLabel(ariaLbl)) return ariaLbl.trim();

                const labelledBy = el.getAttribute('aria-labelledby');
                if (labelledBy) {
                    const parts = labelledBy.split(/\\s+/).map(id => document.getElementById(id)?.innerText?.trim()).filter(s => s && !isGenericLabel(s));
                    if (parts.length) return parts.join(' ');
                }

                const container = el.closest('[data-automation-id="questionItem"], [data-automation-id^="formField"], .field, .form-group, .application-question, fieldset, li, tr, div');
                if (container) {
                    const heading = container.querySelector('[data-automation-id="questionTitle"], [role="heading"], label, legend, .label, [data-automation-id="fieldLabel"], h3, h4, p');
                    if (heading && heading.innerText.trim() && heading !== el && !heading.contains(el) && !isGenericLabel(heading.innerText)) {
                        return heading.innerText.trim();
                    }
                    if (heading && heading.innerText.trim() && heading.contains(el)) {
                        const clone = heading.cloneNode(true);
                        clone.querySelectorAll('input, select, textarea, button').forEach(n => n.remove());
                        const txt = clone.innerText.trim();
                        if (!isGenericLabel(txt)) return txt;
                    }
                }
                const ph = el.getAttribute('placeholder');
                if (ph && !isGenericLabel(ph)) return ph.trim();
                return el.getAttribute('name') || el.id || '';
            };

            const isRequired = (el, label) => {
                if (el.required || el.getAttribute('aria-required') === 'true') return true;
                if (/^other answer$/i.test(label.trim())) return false;
                if (label.includes('*')) return true;
                const container = el.closest('[data-automation-id="questionItem"], [data-automation-id^="formField"], .field, .form-group, fieldset');
                if (!container) return false;
                if (container.querySelector('[data-automation-id="requiredStar"], [aria-label*="Required" i]')) return true;
                return container.innerText.includes('*');
            };

            const results = [];
            let idx = 0;
            const seenRadioGroups = new Set();

            const controls = document.querySelectorAll('input, textarea, select, [aria-haspopup="listbox"], [role="combobox"], [role="checkbox"], [role="radio"]');
            for (const el of controls) {
                const tag = el.tagName.toLowerCase();
                const type = (el.getAttribute('type') || '').toLowerCase();
                const role = (el.getAttribute('role') || '').toLowerCase();
                if (role === 'checkbox' && tag !== 'input') {
                    // Skip Radix [role="checkbox"] only if a visible native checkbox exists in the same container
                    const parent = el.closest('[data-automation-id^="formField"], .field, .form-group, div');
                    const nativeCb = parent ? parent.querySelector('input[type="checkbox"]') : null;
                    if (nativeCb && isVisible(nativeCb)) continue;
                }
                if (role === 'radio' && tag !== 'input') {
                    const parent = el.closest('[role="radiogroup"], [data-automation-id="questionItem"], fieldset, div');
                    const nativeRadio = parent ? parent.querySelector('input[type="radio"]') : null;
                    if (nativeRadio && isVisible(nativeRadio)) continue;
                }
                if (el.getAttribute('data-automation-id') === 'beecatcher' || el.getAttribute('aria-hidden') === 'true') continue;
                if (!isVisible(el)) continue;
                if (tag === 'input' && ['hidden', 'submit', 'button', 'reset', 'image', 'file', 'password', 'search'].includes(type)) {
                    continue;
                }
                if (el.disabled || el.readOnly || el.getAttribute('aria-disabled') === 'true') continue;

                const fieldBoxText = ((el.closest('[data-automation-id], .field, div')?.innerText || '')).toLowerCase();
                if (fieldBoxText.includes('for robots only') || fieldBoxText.includes('do not enter if you')) {
                    continue;
                }

                // Ignore optional right-hand 'Already registered?' login form when a guest/resume method exists (e.g. Avature)
                const hasGuestPath = Boolean(document.querySelector('#methodButton--file, [id^="methodButton--"], #manualRegisterMethodsForm'));
                if (hasGuestPath) {
                    const enclosingForm = el.closest('form');
                    if (
                        el.closest('#submitForm')
                        || (enclosingForm && enclosingForm.id !== 'manualRegisterMethodsForm' && enclosingForm.querySelector('input[type="password"]'))
                    ) {
                        continue;
                    }
                }

                // Skip navigation/action buttons that are not dropdowns, checkboxes, or radios
                if (tag === 'button' && el.getAttribute('aria-haspopup') !== 'listbox' && role !== 'combobox' && role !== 'checkbox' && role !== 'radio') {
                    continue;
                }

                if (type === 'radio' || role === 'radio') {
                    const rg = el.closest('[role="radiogroup"], [data-automation-id="questionItem"], fieldset, [data-automation-id^="formField"], .field, .form-group');
                    const groupName = el.getAttribute('name') || rg?.getAttribute('aria-labelledby') || rg?.getAttribute('aria-label') || rg?.innerText?.slice(0, 40) || `radio_${idx}`;
                    if (seenRadioGroups.has(groupName)) continue;
                    seenRadioGroups.add(groupName);
                    const radios = (type === 'radio' && el.getAttribute('name'))
                        ? Array.from(document.querySelectorAll(`input[type="radio"][name="${CSS.escape(el.getAttribute('name'))}"]`))
                        : Array.from((rg || el.parentElement).querySelectorAll('input[type="radio"], [role="radio"]'));
                    const container = el.closest('[data-automation-id="questionItem"], [data-automation-id^="formField"], fieldset, .field, .form-group') || rg || el.parentElement;
                    let qLabel = '';
                    if (container) {
                        const qNode = container.querySelector('[data-automation-id="questionTitle"], [role="heading"], legend, .label, p, h3, h4, label:not(:has(input))');
                        if (qNode && !isGenericLabel(qNode.innerText)) qLabel = qNode.innerText.trim();
                    }
                    if (!qLabel && rg) {
                        const labelledBy = rg.getAttribute('aria-labelledby');
                        if (labelledBy) {
                            const parts = labelledBy.split(/\\s+/).map(id => document.getElementById(id)?.innerText?.trim()).filter(s => s && !isGenericLabel(s));
                            if (parts.length) qLabel = parts.join(' ');
                        }
                    }
                    if (!qLabel) qLabel = groupName;
                    const options = [];
                    let checkedVal = '';
                    const fid = `aa_field_${idx++}`;
                    radios.forEach((r, rIdx) => {
                        r.setAttribute('data-autoapply-group', fid);
                        const choiceWrap = r.closest('[data-automation-id="choiceItem"]');
                        const rLbl = (
                            (choiceWrap && choiceWrap.innerText) ||
                            r.innerText ||
                            getLabelText(r) ||
                            r.getAttribute('aria-label') ||
                            r.value ||
                            `Option ${rIdx + 1}`
                        ).replace(/\\s+/g, ' ').trim();
                        options.push(rLbl.replace(/\\*$/, '').trim());
                        if (r.checked || r.getAttribute('aria-checked') === 'true') checkedVal = rLbl;
                    });
                    results.push({
                        field_id: fid,
                        label: qLabel.replace(/\\s+/g, ' ').replace(/\\*$/, '').trim(),
                        field_type: 'radio',
                        required: isRequired(el, qLabel),
                        options,
                        current_value: checkedVal,
                    });
                    continue;
                }

                const fid = `aa_field_${idx++}`;
                el.setAttribute('data-autoapply-id', fid);
                const rawLabel = getLabelText(el).replace(/\\s+/g, ' ').trim();
                if (!rawLabel) continue;

                let fieldType = 'text';
                let options = [];
                let currentVal = el.value || '';

                if (tag === 'textarea') {
                    fieldType = 'textarea';
                } else if (tag === 'select') {
                    fieldType = 'select';
                    options = Array.from(el.options)
                        .map(o => (o.text || '').trim())
                        .filter(t => t && !/^select|^choose|^--/i.test(t));
                    const selOpt = el.options[el.selectedIndex];
                    currentVal = selOpt && !/^select|^choose|^--/i.test(selOpt.text) ? selOpt.text.trim() : '';
                } else if (type === 'checkbox' || el.getAttribute('role') === 'checkbox') {
                    fieldType = 'checkbox';
                    currentVal = (el.checked || el.getAttribute('aria-checked') === 'true') ? 'true' : '';
                } else if (tag === 'button' || el.getAttribute('role') === 'combobox' || el.getAttribute('aria-haspopup') === 'listbox') {
                    fieldType = 'listbox';
                    currentVal = (el.innerText || el.value || '').trim();
                    if (/^(?:select(?:\\s+an?\\s+option|\\s+one)?|choose\\b|--)/i.test(currentVal)) currentVal = '';
                } else if (el.getAttribute('data-uxi-widget-type') === 'selectinput' || el.closest('[data-uxi-multiselect-id], [data-automation-id="multiselectInputContainer"]')) {
                    fieldType = 'selectinput';
                    const msBox = el.closest('[data-automation-id="multiselectInputContainer"]')
                        || (el.parentElement && el.parentElement.closest('[data-uxi-multiselect-id], [data-automation-id^="formField"]'))
                        || el.closest('[data-automation-id^="formField"]')
                        || el.parentElement;
                    const pills = msBox
                        ? Array.from(msBox.querySelectorAll('[data-uxi-widget-type="selectinputlistitem"], [data-automation-id="selectedItem"], li[data-automation-id="menuItem"]'))
                        : [];
                    const pillTexts = pills.map(p => {
                        const opt = p.querySelector('[data-automation-id="promptOption"]');
                        return ((opt ? opt.innerText : p.innerText) || '').replace(/\\s+/g, ' ').replace(/^[×✕]\\s*/, '').trim();
                    }).filter(Boolean);
                    currentVal = pillTexts.length ? pillTexts.join(', ') : (el.value || '').trim();
                } else if (type === 'number' || type === 'date' || type === 'email' || type === 'tel' || type === 'url') {
                    fieldType = type;
                }

                // A prefilled dial code like "+91" without subscriber digits is unfiltered ONLY for actual subscriber phone fields
                const isPhoneField = fieldType === 'tel' || (/phone|mobile|telephone/i.test(rawLabel) && !/country|code|device|ext/i.test(rawLabel));
                if (isPhoneField && currentVal) {
                    const digits = currentVal.replace(/\\D/g, '');
                    if (digits.length <= 4) {
                        currentVal = '';
                    }
                }

                results.push({
                    field_id: fid,
                    label: rawLabel.replace(/\\*$/, '').trim(),
                    field_type: fieldType,
                    required: isRequired(el, rawLabel),
                    options,
                    current_value: currentVal,
                });
            }
            return results;
        }"""
    )


async def _upload_resume_if_present(
    page: Page,
    resume_path: Optional[Path],
    log_fn: Callable[[str, str], None],
) -> bool:
    if not resume_path or not resume_path.exists():
        return False

    file_inputs = page.locator('input[type="file"]')
    count = await file_inputs.count()
    if count == 0:
        return False

    for i in range(count):
        inp = file_inputs.nth(i)
        meta = await inp.evaluate(
            """(el) => {
                const container = el.closest('[data-automation-id], .field, .form-group, div');
                const rect = container ? container.getBoundingClientRect() : null;
                const containerVisible = rect ? (rect.width > 0 && rect.height > 0) : true;
                const txt = ((el.name || '') + ' ' + (el.id || '') + ' ' + (el.getAttribute('aria-label') || '') + ' ' + (container?.innerText || '')).toLowerCase();
                const alreadyUploaded = container && /\\.pdf|\\.docx|uploaded|remove/i.test(container.innerText);
                return { txt, alreadyUploaded, containerVisible };
            }"""
        )
        if not meta.get("containerVisible", True):
            continue
        txt = meta.get("txt", "")
        if "cover" in txt and "resume" not in txt and count > 1:
            continue
        if meta.get("alreadyUploaded"):
            return True
        try:
            await inp.set_input_files(str(resume_path))
            await page.wait_for_timeout(1200)
            log_fn("success", f"Uploaded tailored resume: {resume_path.name}")
            return True
        except Exception as exc:
            log_fn("warning", f"Could not attach resume to file input #{i + 1}: {exc}")
    return False


async def _fill_control(
    page: Page,
    field_meta: dict[str, Any],
    value: str,
    log_fn: Callable[[str, str], None],
    country_hint: str = "",
) -> bool:
    fid = field_meta["field_id"]
    ftype = field_meta["field_type"]
    label = field_meta["label"]

    if value == "":
        return False

    try:
        if ftype == "radio":
            radios = page.locator(f'[data-autoapply-group="{fid}"]')
            r_count = await radios.count()
            target_low = value.strip().lower()
            candidates: list[tuple[int, str]] = []
            for i in range(r_count):
                r = radios.nth(i)
                r_text = await r.evaluate(
                    """(el) => {
                        const choiceWrap = el.closest('[data-automation-id="choiceItem"]');
                        if (choiceWrap && choiceWrap.innerText && choiceWrap.innerText.trim()) return choiceWrap.innerText.trim();
                        if (el.innerText && el.innerText.trim()) return el.innerText.trim();
                        const labelledBy = el.getAttribute('aria-labelledby');
                        if (labelledBy) {
                            const parts = labelledBy.split(/\\s+/).map(id => document.getElementById(id)?.innerText?.trim()).filter(Boolean);
                            if (parts.length) return parts.join(' ');
                        }
                        if (el.id) {
                            const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
                            if (l) return l.innerText.trim();
                        }
                        const wrap = el.closest('label');
                        return (wrap ? wrap.innerText : el.getAttribute('aria-label') || el.value || '').trim();
                    }"""
                )
                candidates.append((i, r_text.strip()))

            matched_idx: Optional[int] = None
            candidate_texts = [txt for _, txt in candidates if txt]
            fuzzy_target = FieldResolver._match_option(value, candidate_texts) if candidate_texts else value
            for target_cand in (value.strip().lower(), fuzzy_target.strip().lower()):
                for i, txt in candidates:
                    if txt.lower() == target_cand:
                        matched_idx = i
                        break
                if matched_idx is not None:
                    break
            if matched_idx is None:
                for i, txt in candidates:
                    t_low = txt.lower()
                    if t_low and (target_low in t_low or t_low in target_low):
                        matched_idx = i
                        break
            if matched_idx is not None:
                r = radios.nth(matched_idx)
                tag_name = await r.evaluate("el => el.tagName.toLowerCase()")
                if tag_name == "input":
                    await r.check(force=True)
                    if not await r.is_checked():
                        await r.evaluate('(el) => (el.closest(\'[data-automation-id="choiceItem"], label\') || el).click()')
                else:
                    await r.click()
                return True
            if candidate_texts:
                field_meta["_live_options"] = candidate_texts[:25]
            return False

        loc = await find_first_visible(page, f'[data-autoapply-id="{fid}"]')
        if loc is None:
            loc = page.locator(f'[data-autoapply-id="{fid}"]').first
        if ftype == "checkbox":
            should_check = value.strip().lower() in {"true", "yes", "1", "checked"}
            is_checked_js = "(el) => Boolean(el.checked || el.getAttribute('aria-checked') === 'true')"
            currently_checked = bool(await loc.evaluate(is_checked_js))
            if currently_checked == should_check:
                return True

            # Strategy 1: Standard Playwright check/uncheck (for native checkboxes)
            try:
                tag_name = await loc.evaluate("el => el.tagName.toLowerCase()")
                if tag_name == "input":
                    if should_check:
                        await loc.check(timeout=1500)
                    else:
                        await loc.uncheck(timeout=1500)
                    if bool(await loc.evaluate(is_checked_js)) == should_check:
                        return True
            except Exception:
                pass

            # Strategy 2: Click associated label, aria-labelledby element, or sibling Radix [role="checkbox"]
            clicked_proxy = await loc.evaluate(
                """(el) => {
                    const tryClick = (node) => {
                        if (!node) return false;
                        const r = node.getBoundingClientRect();
                        if (r.width > 0 && r.height > 0) {
                            node.click();
                            return true;
                        }
                        return false;
                    };
                    const container = el.closest('[data-automation-id^="formField"], .field, .form-group, label, div');
                    const radixBtn = container ? container.querySelector('[role="checkbox"]') : null;
                    if (radixBtn && radixBtn !== el && tryClick(radixBtn)) return true;

                    const labelledBy = el.getAttribute('aria-labelledby');
                    if (labelledBy) {
                        for (const id of labelledBy.split(/\\s+/)) {
                            if (tryClick(document.getElementById(id))) return true;
                        }
                    }
                    if (el.id) {
                        const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
                        if (tryClick(lbl)) return true;
                    }
                    const wrapLbl = el.closest('label');
                    if (tryClick(wrapLbl)) return true;
                    return false;
                }"""
            )
            if clicked_proxy:
                await page.wait_for_timeout(200)
                if bool(await loc.evaluate(is_checked_js)) == should_check:
                    return True

            # Strategy 3: Direct element click / Space key fallback
            for method in ("click", "space"):
                try:
                    await loc.scroll_into_view_if_needed()
                    if method == "click":
                        await loc.click(force=True, timeout=1500)
                    else:
                        await loc.focus()
                        await page.keyboard.press("Space")
                    await page.wait_for_timeout(200)
                    if bool(await loc.evaluate(is_checked_js)) == should_check:
                        return True
                except Exception:
                    continue

            log_fn("warning", f"Could not toggle checkbox '{label}' cleanly.")
            return False

        if ftype == "select":
            try:
                await loc.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest'})")
            except Exception:
                pass
            options = await loc.evaluate(
                "(el) => Array.from(el.options).map(o => ({ value: o.value, text: (o.text || '').trim() }))"
            )
            valid_texts = [
                opt["text"] for opt in options
                if opt["text"] and not re.match(r"^(?:select|choose|--)", opt["text"], re.I)
            ]
            matched_text = FieldResolver._match_option(value, valid_texts) if valid_texts else value
            target_low = value.strip().lower()
            matched_low = matched_text.strip().lower()
            best_val = None
            for opt in options:
                if opt["text"].lower() in (matched_low, target_low) or opt["value"].lower() == target_low:
                    best_val = opt["value"]
                    break
            if best_val is None:
                for opt in options:
                    if opt["text"] and (target_low in opt["text"].lower() or opt["text"].lower() in target_low):
                        best_val = opt["value"]
                        break
            if best_val is not None:
                await loc.select_option(best_val)
                return True
            if valid_texts:
                field_meta["_live_options"] = valid_texts[:25]
            return False

        if ftype == "selectinput":
            async def _get_pill_texts() -> list[str]:
                return await loc.evaluate(
                    """(el) => {
                        const box = el.closest('[data-automation-id="multiselectInputContainer"]')
                            || (el.parentElement && el.parentElement.closest('[data-uxi-multiselect-id], [data-automation-id^="formField"]'))
                            || el.closest('[data-automation-id^="formField"]')
                            || el.parentElement;
                        if (!box) return [];
                        const pills = Array.from(box.querySelectorAll('[data-uxi-widget-type="selectinputlistitem"], [data-automation-id="selectedItem"], li[data-automation-id="menuItem"]'));
                        return pills.map(p => {
                            const opt = p.querySelector('[data-automation-id="promptOption"]');
                            return ((opt ? opt.innerText : p.innerText) || '').replace(/\\s+/g, ' ').replace(/^[×✕]\\s*/, '').trim();
                        }).filter(Boolean);
                    }"""
                )

            def _pills_match(pills: list[str], queries: list[str]) -> bool:
                if not pills:
                    return False
                if not queries:
                    return True
                for q in queries:
                    q_low = q.strip().lower()
                    q_digits = re.sub(r"\D", "", q)
                    if not q_low:
                        continue
                    for txt in pills:
                        t_low = txt.lower()
                        if t_low == q_low or q_low in t_low or (q_digits and len(q_digits) >= 2 and q_digits in txt):
                            return True
                return False

            label_low = label.lower()
            is_hear_about = any(tok in label_low for tok in ("hear about", "referral source", "source"))
            if is_hear_about:
                match_queries = [
                    value,
                    "career site",
                    "careers site",
                    "career website",
                    "careers website",
                    "company website",
                    "corporate website",
                    "career",
                    "careers",
                    "website",
                    "blackrock",
                    "job board",
                    "linkedin",
                    "social media",
                    "online",
                    "internet",
                ]
                search_terms = [value, "Career", "Website", "LinkedIn", "Job Board", "BlackRock"]
            elif any(tok in label_low for tok in ("country phone", "phone country", "dial code")):
                hint = (country_hint or ("India" if "+91" in value else "")).strip()
                match_queries = [x for x in [value, hint] if x]
                search_terms = [x for x in [hint, value] if x]
            else:
                match_queries = [value]
                search_terms = [value]

            async def _wait_for_pills(attempts: int = 6, delay_ms: int = 250) -> list[str]:
                for idx in range(attempts):
                    if idx > 0:
                        await page.wait_for_timeout(delay_ms)
                    pills_now = await _get_pill_texts()
                    if pills_now:
                        return pills_now
                return []

            existing_pills = await _get_pill_texts()
            if _pills_match(existing_pills, match_queries):
                return True

            # Remove any mismatched stale pill (e.g., Albania (+355)) before opening search
            for _ in range(3):
                if not await _get_pill_texts():
                    break
                removed = await loc.evaluate(
                    """(el) => {
                        const box = el.closest('[data-automation-id="multiselectInputContainer"]')
                            || (el.parentElement && el.parentElement.closest('[data-uxi-multiselect-id], [data-automation-id^="formField"]'))
                            || el.closest('[data-automation-id^="formField"]')
                            || el.parentElement;
                        if (!box) return false;
                        const btn = box.querySelector('[data-automation-id="DELETE_charm"], [data-automation-id="selectedItem"] button, li[data-automation-id="menuItem"] button');
                        if (btn) { btn.click(); return true; }
                        return false;
                    }"""
                )
                if not removed:
                    break
                await page.wait_for_timeout(300)

            try:
                await loc.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest'})")
                await page.wait_for_timeout(150)
            except Exception:
                pass

            last_preview: list[str] = []

            async def _pick_active_popup_option(allow_first_leaf: bool = False) -> bool:
                nonlocal last_preview
                res = await page.evaluate(
                    """(args) => {
                        document.querySelectorAll('[data-aa-pick-opt]').forEach(n => n.removeAttribute('data-aa-pick-opt'));
                        const { queries, allowFirst } = args;
                        const isVis = (el) => {
                            if (!el) return false;
                            const s = window.getComputedStyle(el);
                            return s.display !== 'none' && s.visibility !== 'hidden' && el.offsetWidth > 0 && el.offsetHeight > 0;
                        };
                        const candidateBoxes = [
                            ...Array.from(document.querySelectorAll('[role="listbox"]')),
                            ...Array.from(document.querySelectorAll('[data-automation-id="promptMenu"], [data-automation-id="responsiveMonikerPopup"], [role="menu"]')),
                        ].filter(b => isVis(b) && !b.closest('[data-automation-id="multiselectInputContainer"]') && !b.closest('[data-uxi-widget-type="selectinputlistitem"]'));
                        const activeBox = candidateBoxes.find(b => b.getAttribute('role') === 'listbox')
                            ? candidateBoxes.filter(b => b.getAttribute('role') === 'listbox').slice(-1)[0]
                            : candidateBoxes.slice(-1)[0];
                        if (!activeBox) return { picked: false, preview: [], hasBox: false };

                        const rawOpts = Array.from(
                            activeBox.querySelectorAll('[role="option"], [role="menuitem"], [data-automation-id="promptOption"], [data-automation-id="promptLeafNode"], [data-automation-id="menuItem"]')
                        ).filter(el =>
                            isVis(el)
                            && !el.closest('[data-automation-id="selectedItem"]')
                            && !el.closest('[data-automation-id="multiselectInputContainer"]')
                            && !el.closest('[data-uxi-widget-type="selectinputlistitem"]')
                            && !el.closest('[data-automation-id="backButton"]')
                        );

                        const items = [];
                        const seen = new Set();
                        for (const el of rawOpts) {
                            const txt = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
                            const tLow = txt.toLowerCase();
                            const ariaLow = (el.getAttribute('aria-label') || '').toLowerCase();
                            if (
                                !txt
                                || seen.has(tLow)
                                || tLow === 'back'
                                || ariaLow.includes('back')
                                || tLow.includes('selected items')
                                || tLow.includes('searching')
                                || tLow.includes('loading')
                                || tLow.includes('no items')
                                || tLow.includes('no matches')
                            ) {
                                continue;
                            }
                            seen.add(tLow);
                            items.push({ el, txt, tLow });
                        }
                        const preview = items.slice(0, 8).map(it => it.txt);
                        if (!items.length) return { picked: false, preview, hasBox: true };

                        let chosen = null;
                        for (const q of queries) {
                            const qLow = (q || '').trim().toLowerCase();
                            const qDigits = (q || '').replace(/\\D/g, '');
                            if (!qLow) continue;
                            chosen = items.find(it => it.tLow === qLow) || null;
                            if (!chosen) {
                                chosen = items.find(it => it.tLow.includes(qLow) || (qDigits.length >= 2 && it.txt.includes(qDigits))) || null;
                            }
                            if (chosen) break;
                        }
                        if (!chosen && allowFirst) {
                            chosen = items[0];
                        }
                        if (!chosen) return { picked: false, preview, hasBox: true };
                        const clickTarget = chosen.el.querySelector('[data-automation-id="promptOption"], [data-automation-id="promptLeafNode"]') || chosen.el;
                        clickTarget.setAttribute('data-aa-pick-opt', '1');
                        return { picked: true, preview, hasBox: true };
                    }""",
                    {"queries": match_queries, "allowFirst": allow_first_leaf},
                )
                if res.get("preview"):
                    last_preview = res["preview"]
                if not res.get("picked"):
                    return False
                opt_loc = page.locator('[data-aa-pick-opt="1"]').first
                await opt_loc.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest'})")
                await opt_loc.click(force=True)
                await page.wait_for_timeout(350)
                return True

            await page.keyboard.press("Escape")
            await page.wait_for_timeout(120)
            await loc.click(force=True, timeout=3000)

            # Wait up to ~1.5s for initial popup options to hydrate, then attempt selection / submenu drill-down
            for _ in range(5):
                await page.wait_for_timeout(300)
                if await _pick_active_popup_option(allow_first_leaf=False):
                    pills_now = await _wait_for_pills(attempts=5, delay_ms=250)
                    if _pills_match(pills_now, match_queries) or pills_now:
                        return True
                    # Category submenu likely opened asynchronously; wait briefly and pick nested match or first leaf
                    for _ in range(5):
                        await page.wait_for_timeout(300)
                        pills_now = await _get_pill_texts()
                        if pills_now:
                            return True
                        if await _pick_active_popup_option(allow_first_leaf=True):
                            pills_after = await _wait_for_pills(attempts=5, delay_ms=250)
                            if pills_after:
                                return True
                    break

            for term in search_terms:
                pills_before_term = await _get_pill_texts()
                if _pills_match(pills_before_term, match_queries):
                    return True
                try:
                    await page.keyboard.press("Escape")
                    await page.wait_for_timeout(100)
                    await loc.click(force=True, timeout=2000)
                    await loc.fill("")
                    await loc.type(term.strip(), delay=25)
                    await page.keyboard.press("Enter")
                except Exception:
                    continue

                for poll_idx in range(7):
                    await page.wait_for_timeout(350)
                    allow_search_fallback = is_hear_about and poll_idx >= 2
                    if await _pick_active_popup_option(allow_first_leaf=allow_search_fallback):
                        pills_now = await _wait_for_pills(attempts=6, delay_ms=250)
                        if _pills_match(pills_now, match_queries) or pills_now:
                            return True
                        for _ in range(4):
                            await page.wait_for_timeout(300)
                            if await _get_pill_texts():
                                return True
                            if await _pick_active_popup_option(allow_first_leaf=True):
                                if await _wait_for_pills(attempts=5, delay_ms=250):
                                    return True
                        break

            if _pills_match(await _get_pill_texts(), match_queries):
                return True
            if last_preview:
                field_meta["_live_options"] = last_preview[:25]
                log_fn("warning", f"Could not auto-select '{label}' ('{value}'); visible options seen: {', '.join(last_preview[:6])}")
            await page.keyboard.press("Escape")
            return False

        if ftype == "listbox":
            try:
                await loc.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest'})")
                await page.wait_for_timeout(120)
            except Exception:
                pass
            await page.keyboard.press("Escape")
            await page.wait_for_timeout(100)
            await loc.click(force=True, timeout=3000)

            search_hint = (country_hint or value).strip() if any(tok in label.lower() for tok in ("country phone", "phone country", "dial code")) else value.strip()

            async def _read_listbox_options() -> list[dict[str, Any]]:
                for _ in range(4):
                    await page.wait_for_timeout(250)
                    cnt_found = await page.evaluate(
                        """() => document.querySelectorAll('[role="listbox"] [role="option"], [role="listbox"] li, [role="listbox"] a, [data-automation-id="promptOption"], .select2-results__option').length"""
                    )
                    if cnt_found > 0:
                        break
                return await page.evaluate(
                    """() => {
                        const isVis = (el) => {
                            const s = window.getComputedStyle(el);
                            return s.display !== 'none' && s.visibility !== 'hidden' && (el.offsetWidth > 0 || el.offsetHeight > 0);
                        };
                        const nodes = Array.from(document.querySelectorAll(
                            '[role="listbox"] [role="option"], [role="listbox"] li, [role="listbox"] a, [data-automation-id="promptOption"], .select2-results__option'
                        )).filter(isVis);
                        return nodes.map((el, idx) => ({
                            idx,
                            txt: (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim(),
                        })).filter(it => it.txt && !/^(?:select(?:\\s+an?\\s+option|\\s+one)?|searching\\.\\.\\.|loading)$/i.test(it.txt));
                    }"""
                )

            popup_search = await find_first_visible(
                page,
                '[role="listbox"] input, [role="dialog"] input[type="text"], [role="dialog"] input[type="search"], .select2-search__field, .choices__input--cloned',
            )
            if popup_search is not None and search_hint:
                try:
                    await popup_search.fill(search_hint)
                    await page.wait_for_timeout(350)
                except Exception:
                    pass

            raw_opts = await _read_listbox_options()
            opt_texts = [item["txt"] for item in raw_opts]

            def _resolve_listbox_idx(items_list: list[dict[str, Any]], texts_list: list[str]) -> tuple[Optional[int], str]:
                matched = FieldResolver._match_option(value, texts_list) if texts_list else value
                if matched == value and country_hint and any(tok in label.lower() for tok in ("country phone", "phone country", "dial code")):
                    matched = FieldResolver._match_option(country_hint, texts_list)
                t_target = value.strip().lower()
                m_target = matched.strip().lower()
                if not texts_list or (m_target == t_target and t_target not in [t.lower() for t in texts_list]):
                    # Check word/substring strictly only if texts_list actually contains target
                    for item in items_list:
                        il = item["txt"].lower()
                        if il == t_target or (t_target in il and (not t_target.isalpha() or re.search(rf"\b{re.escape(t_target)}\b", il))):
                            return item["idx"], item["txt"]
                    return None, matched
                for item in items_list:
                    if item["txt"].lower() == m_target:
                        return item["idx"], item["txt"]
                return None, matched

            chosen_idx, _ = _resolve_listbox_idx(raw_opts, opt_texts)

            # Virtualized or searchable ARIA listboxes (like Avature 240-country dropdown) load target only after typing hint
            if chosen_idx is None and search_hint:
                try:
                    await page.keyboard.type(search_hint[:10], delay=35)
                    await page.wait_for_timeout(400)
                    raw_opts2 = await _read_listbox_options()
                    if raw_opts2:
                        raw_opts = raw_opts2
                        opt_texts = [item["txt"] for item in raw_opts]
                        chosen_idx, _ = _resolve_listbox_idx(raw_opts, opt_texts)
                except Exception:
                    pass

            if chosen_idx is not None:
                marked = await page.evaluate(
                    """(targetIdx) => {
                        document.querySelectorAll('[data-aa-pick-opt]').forEach(n => n.removeAttribute('data-aa-pick-opt'));
                        const isVis = (el) => {
                            const s = window.getComputedStyle(el);
                            return s.display !== 'none' && s.visibility !== 'hidden' && (el.offsetWidth > 0 || el.offsetHeight > 0);
                        };
                        const nodes = Array.from(document.querySelectorAll(
                            '[role="listbox"] [role="option"], [role="listbox"] li, [role="listbox"] a, [data-automation-id="promptOption"], .select2-results__option'
                        )).filter(isVis);
                        const node = nodes[targetIdx];
                        if (!node) return false;
                        node.setAttribute('data-aa-pick-opt', '1');
                        return true;
                    }""",
                    chosen_idx,
                )
                if marked:
                    opt_loc = page.locator('[data-aa-pick-opt="1"]').first
                    await opt_loc.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest'})")
                    await opt_loc.click(force=True)
                    await page.wait_for_timeout(250)
                    return True

            if opt_texts:
                field_meta["_live_options"] = opt_texts[:25]
            await page.keyboard.press("Escape")
            return False

        # Standard text / textarea / email / tel / url / number / date
        try:
            await loc.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest'})")
        except Exception:
            pass
        is_phone = (ftype == "tel" or any(w in label.lower() for w in ("phone", "mobile", "telephone"))) and not any(
            w in label.lower() for w in ("country", "code", "device", "ext")
        )
        final_value = value
        if is_phone:
            try:
                existing_val = (await loc.input_value()).strip()
            except Exception:
                existing_val = ""
            digits_only_existing = re.sub(r"\D", "", existing_val)
            if existing_val.startswith("+") and 1 <= len(digits_only_existing) <= 4 and not value.strip().startswith("+"):
                final_value = f"{existing_val} {value.strip()}"

        await loc.click(force=True, timeout=3000)
        await loc.fill(final_value)
        if is_phone:
            try:
                after_val = await loc.input_value()
                digits_target = re.sub(r"\D", "", value)
                if digits_target and digits_target[-6:] not in re.sub(r"\D", "", after_val):
                    await loc.click()
                    await loc.press("End")
                    await loc.type(value.strip(), delay=20)
            except Exception:
                pass
        await loc.dispatch_event("change")
        await loc.dispatch_event("blur")
        return True
    except Exception as exc:
        log_fn("warning", f"Failed filling '{label}': {exc}")
        return False


async def _fill_workday_experience_and_education(
    page: Page,
    profile: MasterProfile,
    log_fn: Callable[[str, str], None],
) -> None:
    """Populate Workday's My Experience repeater blocks if empty Add buttons are visible."""
    try:
        title_loc = await find_first_visible(page, '[data-automation-id="pageHeaderTitle"], h2')
        heading = (await title_loc.inner_text()).lower() if title_loc is not None else ""
    except Exception:
        heading = ""

    if "experience" not in heading:
        return

    async def _fill_section_dates(section_sel: str, start_raw: str, end_raw: str, current: bool = False) -> None:
        sec = page.locator(section_sel).first
        if not await sec.is_visible(timeout=300):
            return
        if current:
            cur_cb = sec.locator('[data-automation-id="currentlyWorkHere"], input[type="checkbox"]').first
            try:
                if await cur_cb.is_visible(timeout=200) and not await cur_cb.is_checked():
                    await cur_cb.check(force=True)
            except Exception:
                pass
        s_mm, s_yy = _parse_month_year(start_raw)
        e_mm, e_yy = ("", "") if current else _parse_month_year(end_raw)
        months = sec.locator('[data-automation-id="dateSectionMonth-input"]')
        years = sec.locator('[data-automation-id="dateSectionYear-input"]')
        for idx, (mm, yy) in enumerate([(s_mm, s_yy), (e_mm, e_yy)]):
            if mm and await months.count() > idx:
                m_loc = months.nth(idx)
                try:
                    if await m_loc.is_visible(timeout=200) and not (await m_loc.input_value()).strip():
                        await m_loc.click(force=True)
                        await m_loc.fill(mm)
                except Exception:
                    pass
            if yy and await years.count() > idx:
                y_loc = years.nth(idx)
                try:
                    if await y_loc.is_visible(timeout=200) and not (await y_loc.input_value()).strip():
                        await y_loc.click(force=True)
                        await y_loc.fill(yy)
                except Exception:
                    pass

    # If Work Experience section has an Add button and no jobTitle input yet, click Add once
    if profile.experience:
        exp = profile.experience[0]
        job_title_inp = page.locator('[data-automation-id="jobTitle"]').first
        if not await job_title_inp.is_visible(timeout=400):
            add_exp = page.locator('[data-automation-id="workExperienceSection"] button[data-automation-id="Add"], [aria-label*="Add Work Experience" i]').first
            if await add_exp.is_visible(timeout=500):
                await add_exp.click()
                await page.wait_for_timeout(600)

        for sel, val in [
            ('[data-automation-id="jobTitle"]', exp.title),
            ('[data-automation-id="company"]', exp.company),
            ('[data-automation-id="location"]', exp.location),
            ('[data-automation-id="description"]', "\n".join(f"- {b}" for b in exp.bullets)),
        ]:
            if val:
                field_loc = page.locator(sel).first
                try:
                    if await field_loc.is_visible(timeout=300) and not (await field_loc.input_value()):
                        await field_loc.fill(val)
                except Exception:
                    pass
        await _fill_section_dates('[data-automation-id="workExperienceSection"]', exp.start_date, exp.end_date, exp.current)

    if profile.education:
        edu = profile.education[0]
        school_inp = page.locator('[data-automation-id="school"]').first
        if not await school_inp.is_visible(timeout=400):
            add_edu = page.locator('[data-automation-id="educationSection"] button[data-automation-id="Add"], [aria-label*="Add Education" i]').first
            if await add_edu.is_visible(timeout=500):
                await add_edu.click()
                await page.wait_for_timeout(600)

        for sel, val in [
            ('[data-automation-id="school"]', edu.school),
            ('[data-automation-id="fieldOfStudy"]', edu.field_of_study),
            ('[data-automation-id="gpa"]', edu.gpa),
        ]:
            if val:
                field_loc = page.locator(sel).first
                try:
                    if await field_loc.is_visible(timeout=300) and not (await field_loc.input_value()):
                        await field_loc.fill(val)
                except Exception:
                    pass
        # Populate Education Degree dropdown if visible and empty
        if edu.degree:
            deg_btn = page.locator('[data-automation-id="educationSection"] [data-automation-id="degree"], [data-automation-id="educationSection"] button[aria-haspopup="listbox"]').first
            try:
                if await deg_btn.is_visible(timeout=300):
                    cur_deg = (await deg_btn.inner_text()).strip().lower()
                    if not cur_deg or cur_deg == "select one":
                        await deg_btn.click(force=True)
                        await page.wait_for_timeout(450)
                        opts_loc = page.locator('[role="listbox"] [role="option"], [data-automation-id="promptOption"]')
                        cnt = await opts_loc.count()
                        opt_texts = [(await opts_loc.nth(i).inner_text()).strip() for i in range(cnt)]
                        best_deg = FieldResolver._match_option(edu.degree, opt_texts)
                        for i, t in enumerate(opt_texts):
                            if t.lower() == best_deg.lower():
                                await opts_loc.nth(i).click(force=True)
                                await page.wait_for_timeout(250)
                                break
                        else:
                            await page.keyboard.press("Escape")
            except Exception:
                pass
        await _fill_section_dates('[data-automation-id="educationSection"]', edu.start_date, edu.end_date, False)
    log_fn("info", "Checked Workday Experience & Education sections.")


async def _find_workday_next_or_submit(page: Page) -> tuple[Optional[str], Optional[Any]]:
    candidates = [
        'button[data-automation-id="bottom-navigation-next-button"]',
        'button[data-automation-id="submitButton"]',
        'button:has-text("Submit")',
        'button:has-text("Save and Continue")',
        'button:has-text("Continue")',
        'button:has-text("Next")',
    ]
    for sel in candidates:
        loc = await find_first_visible(page, sel)
        if loc is not None:
            try:
                txt = (await loc.inner_text()).strip()
                kind = "submit" if re.search(r"\bsubmit\b", txt, re.I) else "next"
                return kind, loc
            except Exception:
                continue
    return None, None


async def _check_confirmation(page: Page) -> bool:
    text = (await page.evaluate("() => (document.body?.innerText || '').toLowerCase()")) or ""
    markers = [
        "thank you for applying",
        "application submitted",
        "application has been submitted",
        "we have received your application",
        "your application was submitted",
        "your response was submitted",
        "your response has been recorded",
        "response was submitted",
        "thanks! your response",
        "successfully submitted",
        "thank you for your interest",
        "application received",
    ]
    return any(m in text for m in markers)


async def _collect_validation_errors(page: Page) -> str:
    return (
        await page.evaluate(
            """() => {
                const isVis = (el) => {
                    const s = window.getComputedStyle(el);
                    const r = el.getBoundingClientRect();
                    return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0;
                };
                const msgs = [];
                const pushMsg = (txt) => {
                    const clean = (txt || '').replace(/\\s+/g, ' ').trim();
                    if (clean && clean.length < 220 && !msgs.includes(clean)) msgs.push(clean);
                };

                const errSelectors = [
                    '[data-automation-id="errorMessage"]',
                    '[role="alert"]',
                    '.error-message',
                    '.field-error',
                    '.invalid-feedback'
                ];
                for (const sel of errSelectors) {
                    for (const el of document.querySelectorAll(sel)) {
                        if (isVis(el)) pushMsg(el.innerText);
                    }
                }

                // Catch styled-component / React error spans or aria-invalid fields
                const phraseRe = /(this field is required|can ?not be left empty|please enter a valid|is required|must not be empty|invalid phone)/i;
                for (const el of document.querySelectorAll('p, span, div, small')) {
                    if (!isVis(el) || el.children.length > 2) continue;
                    const txt = (el.innerText || '').trim();
                    if (txt && txt.length < 180 && phraseRe.test(txt)) {
                        pushMsg(txt);
                    }
                }

                const invalids = Array.from(document.querySelectorAll('input:invalid, select:invalid, textarea:invalid, [aria-invalid="true"]')).filter(isVis);
                if (msgs.length === 0 && invalids.length > 0) {
                    pushMsg(`${invalids.length} field(s) marked invalid.`);
                }
                return msgs.slice(0, 3).join(' | ');
            }"""
        )
    ) or ""


async def _check_email_link_gate(page: Page) -> bool:
    text = (await page.evaluate("() => (document.body?.innerText || '').toLowerCase()")) or ""
    markers = [
        "check your inbox",
        "your application link is on its way",
        "check your email",
        "magic link",
        "sent you an email",
        "expires in 24 hours",
        "verify your email to continue",
    ]
    return any(m in text for m in markers)


async def verify_submission_outcome(
    page: Page,
    pre_submit_url: str,
) -> tuple[str, str]:
    """Return ('confirmed', msg), ('email_link_sent', msg), ('captcha', msg), ('validation_error', msg), or ('still_on_form', msg)."""
    for _ in range(5):
        if await _check_email_link_gate(page):
            return (
                "email_link_sent",
                "This portal emailed an application link ('Check your inbox'). Open the link in your email and paste that direct URL into AutoApply.",
            )
        if await _check_confirmation(page):
            return "confirmed", "Application submission confirmed."
        captcha_msg = await detect_captcha_or_block(page)
        if captcha_msg:
            return "captcha", captcha_msg
        await page.wait_for_timeout(850)

    captcha_final = await detect_captcha_or_block(page)
    if captcha_final:
        return "captcha", captcha_final

    err_msg = await _collect_validation_errors(page)
    if err_msg:
        return "validation_error", f"Submission blocked by validation error: {err_msg}"

    still_has_form = await page.evaluate(
        """() => {
            const isVis = (el) => {
                const s = window.getComputedStyle(el);
                const r = el.getBoundingClientRect();
                return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0;
            };
            const btns = Array.from(document.querySelectorAll('button[type="submit"], input[type="submit"], button[data-automation-id="bottom-navigation-next-button"]'));
            const submitVisible = btns.some(el => {
                if (!isVis(el)) return false;
                const txt = (el.innerText || el.value || '').toLowerCase();
                return /submit|send|apply|finish|confirm/.test(txt);
            });
            const inputsVisible = Array.from(document.querySelectorAll('input[type="email"], input[type="file"], input[name*="email" i], input[name*="name" i]')).some(isVis);
            return submitVisible || inputsVisible;
        }"""
    )
    if page.url == pre_submit_url and still_has_form:
        return (
            "still_on_form",
            "Clicked Submit, but the application form remained open without confirmation. Check the snapshot or Remote Browser View.",
        )

    return "confirmed", "Form submitted and transitioned away cleanly."


async def _wait_for_workday_ready(page: Page, timeout_ms: int = 8000) -> None:
    """Wait briefly for Workday's React SPA to hydrate before inspecting controls."""
    checks = max(1, timeout_ms // 600)
    for _ in range(checks):
        ready = await page.evaluate(
            """() => {
                const txt = (document.body?.innerText || '').toLowerCase();
                if (txt.includes('security check') || txt.includes('verify you are human') || txt.includes('apply manually')) return true;
                const sels = [
                    '[data-automation-id="adventureButton"]',
                    '[data-automation-id="applyManually"]',
                    '[data-automation-id="signInContent"]',
                    '[data-automation-id="createAccountSubmitButton"]',
                    '[data-automation-id="bottom-navigation-next-button"]',
                    'input[type="email"]',
                    'input[type="password"]',
                    'input[type="file"]',
                    'input[type="text"]'
                ];
                return sels.some(s => {
                    const el = document.querySelector(s);
                    if (!el) return false;
                    const st = window.getComputedStyle(el);
                    return st.display !== 'none' && st.visibility !== 'hidden' && (el.offsetWidth > 0 || el.offsetHeight > 0);
                });
            }"""
        )
        if ready:
            return
        await page.wait_for_timeout(600)


async def run_workday_flow(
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

    await _wait_for_workday_ready(page)
    await dismiss_cookie_banners(page)
    clicked_apply = await try_click_apply_button(page, log_fn)
    if clicked_apply:
        await _wait_for_workday_ready(page)

    for step in range(1, 11):
        await page.wait_for_timeout(1000)

        blocking_msg = await has_blocking_interstitial(page)
        if blocking_msg:
            shot = await save_screenshot(page, job_id, f"wd_step{step}_captcha", db=resolver.db)
            log_fn("warning", blocking_msg)
            return AutomationOutcome(
                status=JobStatus.WAITING_USER,
                pause_reason=blocking_msg,
                filled_summary=filled_summary,
                screenshot_path=shot,
            )

        login_msg = await detect_login_wall(page)
        if login_msg:
            shot = await save_screenshot(page, job_id, f"wd_step{step}_login", db=resolver.db)
            log_fn("warning", login_msg)
            return AutomationOutcome(
                status=JobStatus.WAITING_USER,
                pause_reason=login_msg,
                filled_summary=filled_summary,
                screenshot_path=shot,
            )

        if await _check_confirmation(page):
            shot = await save_screenshot(page, job_id, "submitted", full_page=True, db=resolver.db)
            log_fn("success", "Application submission confirmed by Workday.")
            return AutomationOutcome(
                status=JobStatus.SUBMITTED,
                filled_summary=filled_summary,
                screenshot_path=shot,
                submitted_url=page.url,
            )

        try:
            hdr_loc = await find_first_visible(page, '[data-automation-id="pageHeaderTitle"], h2')
            step_hdr = await hdr_loc.inner_text() if hdr_loc is not None else f"Step {step}"
        except Exception:
            step_hdr = f"Step {step}"
        log_fn("info", f"Processing Workday section: {step_hdr.strip()}")

        await dismiss_cookie_banners(page)
        await _upload_resume_if_present(page, resume_pdf_path, log_fn)
        await _fill_workday_experience_and_education(page, profile, log_fn)

        fields = await _scan_form_fields(page)
        await _normalize_stale_fields(page, fields, profile)
        fields_to_resolve = [f for f in fields if not str(f.get("current_value") or "").strip()]

        if fields_to_resolve:
            resolved_map, pending = await resolver.resolve_batch(
                fields_to_resolve, confidence_threshold=confidence_threshold
            )
            fill_failures: list[PendingQuestion] = []
            for f in fields_to_resolve:
                fid = f["field_id"]
                if fid in resolved_map and resolved_map[fid].confidence >= confidence_threshold:
                    ok = await _fill_control(
                        page,
                        f,
                        resolved_map[fid].value,
                        log_fn,
                        country_hint=profile.personal.country,
                    )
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
                shot = await save_screenshot(page, job_id, f"wd_step{step}_questions", full_page=True, db=resolver.db)
                reason = f"{len(all_pending)} required field(s) need your input on '{step_hdr.strip()}'."
                if fill_failures and not pending:
                    reason = f"Could not auto-select '{fill_failures[0].label}' on '{step_hdr.strip()}'. Pick an option below or tap Live Browser."
                log_fn("warning", reason)
                return AutomationOutcome(
                    status=JobStatus.WAITING_USER,
                    pause_reason=reason,
                    pending_questions=all_pending,
                    filled_summary=filled_summary,
                    screenshot_path=shot,
                )

        btn_kind, btn_loc = await _find_workday_next_or_submit(page)
        if btn_loc is None:
            shot = await save_screenshot(page, job_id, f"wd_step{step}_paused", full_page=True, db=resolver.db)
            is_empty_wd_shell = await page.evaluate(
                """() => {
                    const txt = (document.body?.innerText || '').toLowerCase();
                    const hasFormStuff = document.querySelectorAll('input:not([type="hidden"]), textarea, select, [data-automation-id="applyManually"], [data-automation-id="jobPostingHeader"]').length > 0;
                    return !hasFormStuff && txt.includes('workday') && !txt.includes('start your application');
                }"""
            )
            pause_msg = (
                "Workday application content did not load inside this cloud browser (often blocked by employer Cloudflare / datacenter IP checks). Tap Live Browser below or run from your laptop."
                if is_empty_wd_shell and not fields
                else "Could not locate Workday Next/Submit button automatically. Check Live Browser below and tap Resume Automation."
            )
            return AutomationOutcome(
                status=JobStatus.WAITING_USER,
                pause_reason=pause_msg,
                filled_summary=filled_summary,
                screenshot_path=shot,
            )

        captcha_before_btn = await detect_captcha_or_block(page)
        if captcha_before_btn:
            shot_c = await save_screenshot(page, job_id, f"wd_step{step}_captcha", db=resolver.db)
            log_fn("warning", captcha_before_btn)
            return AutomationOutcome(
                status=JobStatus.WAITING_USER,
                pause_reason=captcha_before_btn,
                filled_summary=filled_summary,
                screenshot_path=shot_c,
            )

        if btn_kind == "submit":
            pre_shot = await save_screenshot(page, job_id, "before_submit", full_page=True, db=resolver.db)
            if not auto_submit:
                log_fn("info", "Reached final Submit step (auto-submit disabled). Waiting for your confirmation.")
                return AutomationOutcome(
                    status=JobStatus.READY_TO_SUBMIT,
                    pause_reason="All fields filled. Ready for final confirmation to click Submit.",
                    filled_summary=filled_summary,
                    pre_submit_screenshot_path=pre_shot,
                    screenshot_path=pre_shot,
                )

            pre_url = page.url
            log_fn("info", "All confidence checks passed. Clicking Submit...")
            await btn_loc.click()
            await page.wait_for_timeout(2000)

            captcha_after = await detect_captcha_or_block(page)
            if captcha_after:
                shot = await save_screenshot(page, job_id, "wd_submit_captcha", db=resolver.db)
                return AutomationOutcome(
                    status=JobStatus.WAITING_USER,
                    pause_reason=captcha_after,
                    filled_summary=filled_summary,
                    pre_submit_screenshot_path=pre_shot,
                    screenshot_path=shot,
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

        # Intermediate step: Save and Continue
        log_fn("info", f"Advancing from '{step_hdr.strip()}'...")
        await btn_loc.click()
        await page.wait_for_timeout(1600)

        # Check for inline validation errors
        err_text = await page.evaluate(
            """() => {
                const errs = Array.from(document.querySelectorAll('[data-automation-id="errorMessage"], [role="alert"]'))
                    .filter(e => e.offsetWidth > 0 && e.innerText.trim());
                return errs.map(e => e.innerText.trim()).slice(0, 3).join(' | ');
            }"""
        )
        if err_text:
            shot = await save_screenshot(page, job_id, f"wd_step{step}_validation", full_page=True, db=resolver.db)
            reason = f"Validation message on '{step_hdr.strip()}': {err_text}"
            log_fn("warning", reason)
            return AutomationOutcome(
                status=JobStatus.WAITING_USER,
                pause_reason=reason,
                filled_summary=filled_summary,
                screenshot_path=shot,
            )

    shot = await save_screenshot(page, job_id, "wd_max_steps", db=resolver.db)
    return AutomationOutcome(
        status=JobStatus.WAITING_USER,
        pause_reason="Reached maximum automated Workday steps without final Submit. Please review in browser and click Resume.",
        filled_summary=filled_summary,
        screenshot_path=shot,
    )
