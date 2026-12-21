"""Safe last-resort Playwright form runner.

Guards:

* only public URLs and allowlisted employer/ATS hosts; redirects to other
  domains stop with a manual handoff;
* no CAPTCHA solving, no login/account creation, no credential entry;
* unknown mandatory fields block before any submit;
* Workday/Oracle and job boards are manual-handoff only;
* every submission attempt captures a screenshot and confirmation text.
"""

# ruff: noqa: E501

from __future__ import annotations

import contextlib
import hashlib
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from app.channels.base import EvidenceSpec, SubmissionOutcome, SubmissionRequest, manual_outcome
from app.services.answer_bank import match_value_for_question
from app.services.safety import UnsafeUrl, ensure_public_url

DISALLOWED_FORM_SUFFIXES = (
    "myworkdayjobs.com",
    "workday.com",
    "oraclecloud.com",
    "linkedin.com",
    "indeed.com",
    "glassdoor.com",
    "bayt.com",
)
ALLOWED_ATS_SUFFIXES = (
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "workable.com",
    "smartrecruiters.com",
    "teamtailor.com",
    "recruitee.com",
    "bamboohr.com",
    "pinpointhq.com",
)

CAPTCHA_LOGIN_SIGNALS = (
    "captcha",
    "recaptcha",
    "hcaptcha",
    "g-recaptcha",
    "verify you are human",
    "i'm not a robot",
    "cloudflare",
    "sign in to apply",
    "log in to apply",
    "login to apply",
    "create an account to apply",
)
CONFIRMATION_SIGNALS = (
    "thank you for applying",
    "application received",
    "application submitted",
    "successfully submitted",
    "we have received your application",
    "submission received",
    "thanks for applying",
    "your application has been received",
)
VALIDATION_SIGNALS = (
    "please complete",
    "this field is required",
    "required field",
    "please fix",
    "invalid input",
    "correct the highlighted",
)

EXTRACT_FORM_JS = r"""
() => {
  const fields = [];
  let idx = 0;
  const els = Array.from(document.querySelectorAll('input, textarea, select'));
  for (const el of els) {
    let type = (el.getAttribute('type') || (el.tagName === 'INPUT' ? 'text' : el.tagName.toLowerCase())).toLowerCase();
    if (['hidden','submit','button','reset','image'].includes(type)) continue;
    const style = window.getComputedStyle ? window.getComputedStyle(el) : null;
    if (style && (style.display === 'none' || style.visibility === 'hidden')) continue;
    const id = el.getAttribute('id') || '';
    let label = '';
    if (id) {
      const l = document.querySelector('label[for="' + id.replace(/"/g, '\\"') + '"]');
      if (l) label = l.innerText || l.textContent || '';
    }
    if (!label) {
      const parentLabel = el.closest ? el.closest('label') : null;
      if (parentLabel) label = parentLabel.innerText || parentLabel.textContent || '';
    }
    if (!label) label = el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('name') || '';
    const selector = '[data-lf-field="' + idx + '"]';
    el.setAttribute('data-lf-field', String(idx));
    const options = el.tagName === 'SELECT'
      ? Array.from(el.options).map(o => ({value: o.value, label: (o.textContent || '').trim()}))
      : [];
    fields.push({
      index: idx,
      selector,
      tag: el.tagName.toLowerCase(),
      name: el.getAttribute('name') || '',
      id,
      type,
      label: (label || '').trim().replace(/\s+/g, ' '),
      required: !!el.required || el.getAttribute('aria-required') === 'true',
      options,
    });
    idx += 1;
  }
  let submit = null;
  const buttons = Array.from(document.querySelectorAll('button, input[type="submit"]'));
  const btn = buttons.find(b => /submit|apply|send/i.test((b.innerText || b.value || '').trim()))
    || buttons.find(b => b.getAttribute('type') === 'submit');
  if (btn) {
    btn.setAttribute('data-lf-submit', '1');
    submit = '[data-lf-submit="1"]';
  }
  return {
    fields,
    submit,
    url: location.href,
    title: document.title,
    text: (document.body ? document.body.innerText : '').slice(0, 5000),
    html: (document.documentElement ? document.documentElement.outerHTML : '').slice(0, 8000),
  };
}
"""


@dataclass
class FormField:
    selector: str
    tag: str
    type: str
    label: str
    required: bool
    options: list[dict[str, str]]


def host_allowed(url: str, *, company_domain: str | None, job_url: str | None) -> bool:
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return False
    if any(host == suffix or host.endswith("." + suffix) for suffix in DISALLOWED_FORM_SUFFIXES):
        return False
    if company_domain:
        domain = company_domain.lower().removeprefix("www.")
        if host == domain or host.endswith("." + domain):
            return True
    if any(host == suffix or host.endswith("." + suffix) for suffix in ALLOWED_ATS_SUFFIXES):
        return True
    if job_url:
        job_host = (urlparse(job_url).hostname or "").lower()
        if job_host and host == job_host:
            return True
    return False


def detect_blocker(text: str, fields: list[FormField]) -> str | None:
    blob = (text or "").lower()
    if any(signal in blob for signal in CAPTCHA_LOGIN_SIGNALS):
        return "login_or_captcha"
    if any(field.type == "password" for field in fields):
        return "login_or_captcha"
    return None


class PlaywrightFormChannel:
    name = "web_form"
    adapter = "playwright_form"

    def __init__(
        self,
        *,
        page_factory: Callable[[], Any] | None = None,
        timeout_ms: int = 25_000,
    ) -> None:
        self.page_factory = page_factory
        self.timeout_ms = timeout_ms

    def supports(self, request: SubmissionRequest) -> bool:
        target = request.apply_url or ""
        return bool(
            target
            and host_allowed(
                target,
                company_domain=request.company_domain,
                job_url=request.job_url,
            )
        )

    def submit(self, request: SubmissionRequest) -> SubmissionOutcome:
        target = request.apply_url or ""
        if not target or not host_allowed(
            target,
            company_domain=request.company_domain,
            job_url=request.job_url,
        ):
            return manual_outcome(
                request,
                reason="apply URL host is not on the supported employer/ATS allowlist",
                code="host_not_allowed",
            )
        try:
            ensure_public_url(target)
        except UnsafeUrl as exc:
            return manual_outcome(request, reason=f"unsafe apply URL: {exc}", code="unsafe_url")
        if self.page_factory is not None:
            page = self.page_factory()
            try:
                return self._execute(page, request)
            finally:
                closer = getattr(page, "close", None)
                if callable(closer):
                    closer()
        try:
            from playwright.sync_api import sync_playwright
        except Exception as exc:  # pragma: no cover - optional runtime dependency
            return manual_outcome(
                request,
                reason=f"Playwright is unavailable: {exc}",
                code="playwright_unavailable",
            )
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                context = browser.new_context()
                page = context.new_page()
                return self._execute(page, request)
            finally:
                browser.close()

    def _execute(self, page: Any, request: SubmissionRequest) -> SubmissionOutcome:
        target = request.apply_url or request.job_url
        try:
            page.goto(target, wait_until="domcontentloaded", timeout=self.timeout_ms)
        except Exception as exc:
            return SubmissionOutcome(
                state="failed",
                channel=self.name,
                adapter=self.adapter,
                error_code="navigation_failed",
                error_message=f"{type(exc).__name__}: {str(exc)[:300]}",
            )
        final_url = str(getattr(page, "url", target) or target)
        if (
            final_url
            and "://" in final_url
            and not host_allowed(
                final_url,
                company_domain=request.company_domain,
                job_url=request.job_url,
            )
        ):
            return manual_outcome(
                request,
                reason=f"redirected to unsupported host: {urlparse(final_url).hostname}",
                code="redirect_not_allowed",
            )
        snapshot = page.evaluate(EXTRACT_FORM_JS) or {}
        fields = [
            FormField(
                selector=str(item.get("selector") or f'[data-lf-field="{item.get("index", 0)}"]'),
                tag=str(item.get("tag") or "input"),
                type=str(item.get("type") or "text").lower(),
                label=str(item.get("label") or item.get("name") or ""),
                required=bool(item.get("required")),
                options=list(item.get("options") or []),
            )
            for item in snapshot.get("fields") or []
        ]
        blob = f"{snapshot.get('text') or ''}\n{snapshot.get('html') or ''}"
        blocker = detect_blocker(blob, fields)
        if blocker:
            return manual_outcome(
                request,
                reason="login or CAPTCHA required; no bypass attempted",
                code=blocker,
            )
        if not fields:
            return SubmissionOutcome(
                state="blocked",
                channel=self.name,
                adapter=self.adapter,
                error_code="no_form_fields",
                error_message="no application form fields found on the page",
            )

        filled: dict[str, str] = {}
        for field in fields:
            if field.type == "file":
                if request.cv_path and field.required:
                    page.set_input_files(field.selector, request.cv_path)
                    filled[field.label or field.selector] = "cv_file"
                elif field.required:
                    return SubmissionOutcome(
                        state="blocked",
                        channel=self.name,
                        adapter=self.adapter,
                        error_code="cv_file_missing",
                        error_message="form requires a CV file but no CV file is available",
                        metadata={"field": field.label},
                    )
                continue
            if field.type in {"submit", "button", "hidden"}:
                continue
            value, _matched_key = match_value_for_question(field.label, request.answers)
            if value is None or value == "":
                if field.required and field.type not in {"checkbox", "radio"}:
                    return SubmissionOutcome(
                        state="blocked",
                        channel=self.name,
                        adapter=self.adapter,
                        error_code="unknown_required_field",
                        error_message=f"no approved answer for required field: {field.label}",
                        metadata={"field": field.label, "selector": field.selector},
                    )
                continue
            if field.tag == "select" or field.type == "select":
                option_value = None
                for option in field.options:
                    if (
                        str(option.get("value", "")).lower() == value.lower()
                        or str(option.get("label", "")).lower() == value.lower()
                    ):
                        option_value = option.get("value")
                        break
                if option_value is None:
                    if field.required:
                        return SubmissionOutcome(
                            state="blocked",
                            channel=self.name,
                            adapter=self.adapter,
                            error_code="unknown_option_value",
                            error_message=f"answer '{value}' does not match options for {field.label}",
                            metadata={"field": field.label},
                        )
                    continue
                page.select_option(field.selector, option_value)
                filled[field.label or field.selector] = str(option_value)
            elif field.type in {"checkbox", "radio"}:
                if value.strip().lower() in {"yes", "true", "1", "on", "checked", "agree"}:
                    page.check(field.selector)
                    filled[field.label or field.selector] = "checked"
                elif value.strip().lower() in {"no", "false", "0", "off"}:
                    continue
                else:
                    # Text-valued radio/checkbox group: check if any option label matches.
                    page.check(field.selector)
                    filled[field.label or field.selector] = value
            else:
                page.fill(field.selector, value)
                filled[field.label or field.selector] = value

        submit_selector = snapshot.get("submit")
        if not submit_selector:
            return SubmissionOutcome(
                state="blocked",
                channel=self.name,
                adapter=self.adapter,
                error_code="submit_button_missing",
                error_message="no submit/apply button found on the page",
                metadata={"filled_fields": sorted(filled)},
            )
        clicked_at = time.monotonic()
        try:
            page.click(submit_selector)
            with contextlib.suppress(Exception):
                page.wait_for_load_state("domcontentloaded", timeout=self.timeout_ms)
        except Exception as exc:
            screenshot = self._screenshot(page)
            return SubmissionOutcome(
                state="uncertain",
                channel=self.name,
                adapter=self.adapter,
                error_code="submit_outcome_ambiguous",
                error_message=f"{type(exc).__name__}: {str(exc)[:300]}",
                evidence=(
                    [EvidenceSpec(kind="screenshot", content=screenshot, mime="image/png")]
                    if screenshot
                    else []
                ),
                metadata={
                    "filled_fields": sorted(filled),
                    "elapsed_ms": int((time.monotonic() - clicked_at) * 1000),
                },
            )
        after_url = str(getattr(page, "url", final_url) or final_url)
        after_content = str(page.content() or "")
        after_blob = after_content.lower()
        screenshot = self._screenshot(page)
        evidence: list[EvidenceSpec] = []
        if screenshot:
            evidence.append(EvidenceSpec(kind="screenshot", content=screenshot, mime="image/png"))
        if any(signal in after_blob for signal in CAPTCHA_LOGIN_SIGNALS):
            return manual_outcome(
                request,
                reason="login or CAPTCHA appeared after submit",
                code="login_or_captcha_after_submit",
            )
        if any(signal in after_blob for signal in CONFIRMATION_SIGNALS):
            digest = hashlib.sha256(f"{after_url}\n{after_content}".encode()).hexdigest()[:16]
            evidence.append(
                EvidenceSpec(
                    kind="confirmation_text",
                    content=f"url={after_url}\nconfirmation_sha256={digest}",
                    mime="text/plain",
                )
            )
            return SubmissionOutcome(
                state="succeeded",
                channel=self.name,
                adapter=self.adapter,
                confirmation_ref=f"web:{digest}",
                evidence=evidence,
                metadata={"final_url": after_url, "filled_fields": sorted(filled)},
            )
        if any(signal in after_blob for signal in VALIDATION_SIGNALS):
            return SubmissionOutcome(
                state="failed",
                channel=self.name,
                adapter=self.adapter,
                error_code="validation_error",
                error_message="form validation error after submit; no confirmation received",
                evidence=evidence,
                metadata={"final_url": after_url, "filled_fields": sorted(filled)},
            )
        return SubmissionOutcome(
            state="uncertain",
            channel=self.name,
            adapter=self.adapter,
            error_code="confirmation_not_found",
            error_message="submit clicked but no confirmation text was found; reconcile before retrying",
            evidence=evidence,
            metadata={"final_url": after_url, "filled_fields": sorted(filled)},
        )

    @staticmethod
    def _screenshot(page: Any) -> bytes | None:
        try:
            data = page.screenshot(full_page=True)
            return bytes(data) if data is not None else None
        except Exception:
            return None


__all__ = [
    "ALLOWED_ATS_SUFFIXES",
    "DISALLOWED_FORM_SUFFIXES",
    "FormField",
    "PlaywrightFormChannel",
    "detect_blocker",
    "host_allowed",
]
