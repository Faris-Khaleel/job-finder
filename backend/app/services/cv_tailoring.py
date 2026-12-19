"""Per-job tailored CVs generated from a candidate's base CV.

Design invariants (matching the wider LeadForge evidence rules):

* The base CV is the only source of facts. Tailoring reorders existing
  bullets/skills and appends a fact-derived role focus line; it never invents
  skills, numbers, companies, titles or dates.
* Job-description terms that the base CV does not support are recorded in
  ``missing_keywords`` and are never inserted into the document.
* Every result must pass a deterministic fact gate before a PDF is written.
* The optional local LLM (Ollama) may only rephrase the summary; its output
  is rejected unless it passes the same fact gate, falling back to the
  deterministic result.
"""

from __future__ import annotations

import hashlib
import html
import re
import threading
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models import (
    CampaignCompany,
    CandidateCV,
    CandidateProfile,
    Company,
    JobCV,
    JobMatch,
    JobOpening,
    utcnow,
)
from app.services.job_matching import canonical_skill, extract_skills, skill_key

TITLE_ONLY_DESCRIPTION_CHARS = 150

_NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?\+?")
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9+#./-]*")
_BOLD_SPLIT_RE = re.compile(r"(\*\*.*?\*\*)")
_FOCUS_SENTENCE_RE = re.compile(r"\s*Directly relevant to [^\n]*\.")
_BULLET_PREFIX = "- "
_RENDER_LOCK = threading.Lock()

# Small English stopword set used only for the strict LLM vocabulary check.
_STOPWORDS = frozenset(
    [
        "a",
        "about",
        "above",
        "across",
        "after",
        "again",
        "against",
        "all",
        "also",
        "am",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "because",
        "been",
        "before",
        "being",
        "below",
        "between",
        "both",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "doing",
        "down",
        "during",
        "each",
        "few",
        "for",
        "from",
        "further",
        "had",
        "has",
        "have",
        "having",
        "he",
        "her",
        "here",
        "hers",
        "herself",
        "him",
        "himself",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "itself",
        "just",
        "me",
        "more",
        "most",
        "my",
        "myself",
        "no",
        "nor",
        "not",
        "now",
        "of",
        "off",
        "on",
        "once",
        "only",
        "or",
        "other",
        "our",
        "ours",
        "ourselves",
        "out",
        "over",
        "own",
        "same",
        "she",
        "should",
        "so",
        "some",
        "such",
        "than",
        "that",
        "the",
        "their",
        "theirs",
        "them",
        "themselves",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "to",
        "too",
        "under",
        "until",
        "up",
        "very",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "whom",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
        "yours",
        "yourself",
        "yourselves",
    ]
)


# ---------------------------------------------------------------------------
# Paths and base CV
# ---------------------------------------------------------------------------


def project_root() -> Path:
    return Path(__file__).resolve().parents[3]


def resolve_cv_output_dir(settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    directory = Path(settings.cv_output_dir)
    if not directory.is_absolute():
        directory = project_root() / directory
    directory.mkdir(parents=True, exist_ok=True)
    return directory.resolve()


def resolve_base_cv(db: Session, profile: CandidateProfile) -> CandidateCV | None:
    """Return the active CV carrying Markdown content (default first)."""
    cvs = list(
        db.scalars(
            select(CandidateCV).where(
                CandidateCV.profile_id == profile.id, CandidateCV.is_active.is_(True)
            )
        ).all()
    )
    with_content = [cv for cv in cvs if (cv.content_md or "").strip()]
    if not with_content:
        return None
    for cv in with_content:
        if cv.is_default:
            return cv
    return with_content[0]


def import_base_cv(
    db: Session,
    profile: CandidateProfile,
    path: str | Path,
    *,
    name: str | None = None,
) -> CandidateCV:
    """Load a Markdown CV file into the profile's CV record (idempotent)."""
    source = Path(path).expanduser().resolve()
    content = source.read_text(encoding="utf-8")
    if not content.strip():
        raise ValueError(f"CV file is empty: {source}")
    cv = resolve_base_cv(db, profile)
    if cv is None:
        cv = db.scalar(
            select(CandidateCV).where(
                CandidateCV.profile_id == profile.id,
                CandidateCV.is_default.is_(True),
            )
        )
    if cv is None:
        cv = CandidateCV(
            profile_id=profile.id,
            name=name or source.stem,
            is_default=True,
            is_active=True,
        )
        db.add(cv)
    elif name:
        cv.name = name
    cv.content_md = content
    cv.source_path = str(source)
    summary = _extract_summary(content)
    if summary:
        cv.summary = summary
    db.flush()
    return cv


def _extract_summary(content: str) -> str | None:
    lines = content.splitlines()
    bounds = _find_section(lines, "Professional Summary")
    if bounds is None:
        return None
    _, end = bounds
    start = bounds[0] + 1
    text = " ".join(line.strip() for line in lines[start:end] if line.strip())
    return text[:2000] or None


# ---------------------------------------------------------------------------
# Section helpers
# ---------------------------------------------------------------------------


def _find_section(lines: list[str], name: str) -> tuple[int, int] | None:
    target = f"## {name}".strip().lower()
    for index, line in enumerate(lines):
        if line.strip().lower() == target:
            end = index + 1
            while end < len(lines) and not lines[end].startswith("## "):
                end += 1
            return index, end
    return None


def _base_skill_universe(
    base_md: str, profile: CandidateProfile, base_cv: CandidateCV | None
) -> set[str]:
    keys: set[str] = set()
    for skill in extract_skills(base_md):
        keys.add(skill_key(skill))
    for raw in [
        *(profile.skills or []),
        *((base_cv.skills if base_cv else None) or []),
        *((base_cv.keywords if base_cv else None) or []),
    ]:
        display = canonical_skill(str(raw))
        if display:
            keys.add(skill_key(display))
    return keys


# ---------------------------------------------------------------------------
# Job term extraction
# ---------------------------------------------------------------------------


def job_skills(job: JobOpening) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    raw_values: list[str] = [str(value) for value in (job.skills or []) if value]
    raw_values.extend(extract_skills(job.description))
    raw_values.extend(extract_skills(job.title))
    for raw in raw_values:
        display = canonical_skill(raw)
        if not display:
            continue
        key = skill_key(display)
        if key in seen:
            continue
        seen.add(key)
        out.append(display)
    return out


def split_job_terms(
    job: JobOpening, base_md: str, profile: CandidateProfile, base_cv: CandidateCV | None
) -> tuple[list[str], list[str]]:
    """Return ``(supported, missing)`` job terms against the base CV."""
    base_keys = _base_skill_universe(base_md, profile, base_cv)
    matched: list[str] = []
    missing: list[str] = []
    for skill in job_skills(job):
        key = skill_key(skill)
        # Known skills must exist in the base skill universe: a bare substring
        # like "Azure" inside the base's "Azure DevOps" is a different skill
        # and would be rejected by the fact gate anyway. Only unknown/freeform
        # terms fall back to a literal mention in the base CV.
        known_skill = bool(extract_skills(skill))
        if key in base_keys or (not known_skill and _term_pattern(skill).search(base_md)):
            matched.append(skill)
        else:
            missing.append(skill)
    return matched, missing


def _title_terms(job: JobOpening) -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()
    for token in _WORD_RE.findall(job.title or ""):
        low = token.lower().strip(".-/")
        if len(low) < 3 or low in _STOPWORDS or low in seen:
            continue
        seen.add(low)
        terms.append(low)
    return terms


# ---------------------------------------------------------------------------
# Deterministic tailoring
# ---------------------------------------------------------------------------


def _term_pattern(term: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", re.IGNORECASE)


def _bullet_score(bullet: str, matched: list[str], title_terms: list[str]) -> float:
    low = bullet.lower()
    score = 0.0
    for skill in matched:
        if _term_pattern(skill).search(bullet):
            score += 2.0
    for token in title_terms:
        if token in low:
            score += 1.0
    return score


def _sort_bullet_blocks(
    lines: list[str], start: int, end: int, matched: list[str], title_terms: list[str]
) -> None:
    index = start
    while index < end:
        if not lines[index].startswith(_BULLET_PREFIX):
            index += 1
            continue
        block_start = index
        while index < end and lines[index].startswith(_BULLET_PREFIX):
            index += 1
        block = lines[block_start:index]
        if len(block) > 1:
            ranked = sorted(
                enumerate(block),
                key=lambda item: (-_bullet_score(item[1], matched, title_terms), item[0]),
            )
            lines[block_start:index] = [line for _, line in ranked]


def _bold_matched_terms(line: str, matched: list[str]) -> str:
    if not matched:
        return line
    patterns = sorted(
        ((skill, _term_pattern(skill)) for skill in matched if len(skill) >= 2),
        key=lambda item: (-len(item[0]), item[0]),
    )
    parts = _BOLD_SPLIT_RE.split(line)
    for position in range(0, len(parts), 2):
        segment = parts[position]
        if not segment:
            continue
        taken: list[tuple[int, int]] = []
        edits: list[tuple[int, int, str]] = []
        for _skill, pattern in patterns:
            for match in pattern.finditer(segment):
                span = match.span()
                if any(
                    span[0] < existing_end and span[1] > existing_start
                    for existing_start, existing_end in taken
                ):
                    continue
                taken.append(span)
                edits.append((span[0], span[1], f"**{match.group(0)}**"))
        for begin, finish, replacement in sorted(edits, key=lambda item: item[0], reverse=True):
            segment = segment[:begin] + replacement + segment[finish:]
        parts[position] = segment
    return "".join(parts)


def _apply_llm_summary(lines: list[str], summary: str) -> list[str]:
    bounds = _find_section(lines, "Professional Summary")
    if bounds is None:
        return [lines[0], "", "## Professional Summary", "", summary, "", *lines[1:]]
    start, end = bounds
    return [*lines[: start + 1], "", summary, "", *lines[end:]]


def _append_focus_sentence(
    lines: list[str], job: JobOpening, company_name: str | None, matched: list[str]
) -> list[str]:
    bounds = _find_section(lines, "Professional Summary")
    if bounds is None:
        return lines
    start, end = bounds
    sentence = f"Directly relevant to {job.title.strip()}"
    if company_name:
        sentence += f" at {company_name.strip()}"
    if matched:
        sentence += f": {', '.join(matched)}"
    sentence += "."
    last_content = None
    for index in range(start + 1, end):
        if lines[index].strip():
            last_content = index
    if last_content is None:
        return lines
    existing = lines[last_content].rstrip()
    if not existing.endswith((".", "!", "?")):
        existing += "."
    lines[last_content] = f"{existing} {sentence}"
    return lines


def tailor_markdown(
    base_md: str,
    job: JobOpening,
    *,
    company_name: str | None,
    matched: list[str],
    llm_summary: str | None = None,
) -> str:
    """Return the tailored Markdown (deterministic transform of ``base_md``)."""
    lines = base_md.splitlines()
    title_terms = _title_terms(job)

    if llm_summary:
        lines = _apply_llm_summary(lines, llm_summary)
    else:
        lines = _append_focus_sentence(lines, job, company_name, matched)

    bounds = _find_section(lines, "Skills")
    if bounds is not None and matched:
        start, end = bounds
        insert_at = start + 1
        while insert_at < end and not lines[insert_at].strip():
            insert_at += 1
        focus_line = f"- **Most relevant for this role:** {' · '.join(matched)}"
        lines.insert(insert_at, focus_line)
        end += 1
        for index in range(start + 1, end):
            if lines[index].startswith(_BULLET_PREFIX):
                lines[index] = _bold_matched_terms(lines[index], matched)

    for section in ("Work Experience", "Projects"):
        bounds = _find_section(lines, section)
        if bounds is None:
            continue
        _sort_bullet_blocks(lines, bounds[0] + 1, bounds[1], matched, title_terms)

    lines = [line.rstrip() for line in lines]
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# Fact gate
# ---------------------------------------------------------------------------


def _numbers(text: str) -> set[str]:
    return {match.group(0).replace(",", "") for match in _NUMBER_RE.finditer(text)}


def _allowed_numbers(*texts: str | None) -> set[str]:
    allowed: set[str] = set()
    for text in texts:
        if text:
            allowed |= _numbers(text)
    return allowed


def _section_bullets(markdown_text: str, section_names: tuple[str, ...]) -> list[str]:
    lines = markdown_text.splitlines()
    bullets: list[str] = []
    for name in section_names:
        bounds = _find_section(lines, name)
        if bounds is None:
            continue
        for line in lines[bounds[0] + 1 : bounds[1]]:
            if line.startswith(_BULLET_PREFIX):
                bullets.append(line[len(_BULLET_PREFIX) :].strip())
    return bullets


def _capitalized_tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for sentence in re.split(r"[.!?]\s+|\n", text):
        words = _WORD_RE.findall(sentence)
        for index, word in enumerate(words):
            if index == 0:
                continue
            if word[:1].isupper():
                tokens.add(word.lower())
    return tokens


def llm_summary_rejection(
    summary: str,
    base_md: str,
    profile: CandidateProfile,
    base_cv: CandidateCV | None,
    job: JobOpening,
    company_name: str | None,
) -> str | None:
    """Return a rejection reason if an LLM summary adds unsupported content."""
    text = re.sub(r"\s+", " ", summary or "").strip()
    if not text:
        return "empty summary"
    if len(text) > 1200:
        return "summary too long"
    allowed_numbers = _allowed_numbers(job.title, company_name)
    if _numbers(text) - _numbers(base_md) - allowed_numbers:
        return "introduces numbers absent from the base CV"
    base_keys = _base_skill_universe(base_md, profile, base_cv)
    new_skills = [skill for skill in extract_skills(text) if skill_key(skill) not in base_keys]
    if new_skills:
        return f"introduces unsupported skills: {', '.join(new_skills[:5])}"

    base_words = {token.lower() for token in _WORD_RE.findall(base_md)}
    allowed_extra = {token.lower() for token in _WORD_RE.findall(job.title or "")}
    allowed_extra |= {token.lower() for token in _WORD_RE.findall(company_name or "")}
    content_words = [
        token.lower()
        for token in _WORD_RE.findall(text)
        if token.lower() not in _STOPWORDS and len(token) >= 2
    ]
    unknown = sorted(
        {word for word in content_words if word not in base_words and word not in allowed_extra}
    )
    if unknown:
        return f"introduces unsupported wording: {', '.join(unknown[:6])}"

    # Capitalized names not present in the base CV (brands/titles) are claims.
    base_lower = base_md.lower()
    for token in sorted(_capitalized_tokens(text)):
        if token in base_lower or token in allowed_extra or token in _STOPWORDS:
            continue
        return f"introduces unsupported proper noun: {token}"
    return None


def fact_check(
    base_md: str,
    tailored_md: str,
    *,
    profile: CandidateProfile,
    base_cv: CandidateCV | None,
    job: JobOpening | None = None,
    company_name: str | None = None,
    llm_used: bool = False,
    llm_rejected: str | None = None,
) -> dict[str, Any]:
    allowed_numbers = _allowed_numbers(
        job.title if job else None,
        company_name,
    )
    base_numbers = _numbers(base_md) | allowed_numbers
    tailored_numbers = _numbers(tailored_md)
    new_numbers = sorted(tailored_numbers - base_numbers)

    base_bullets = {
        bullet for bullet in _section_bullets(base_md, ("Work Experience", "Projects")) if bullet
    }
    tailored_bullets = _section_bullets(tailored_md, ("Work Experience", "Projects"))
    changed_bullets = [bullet for bullet in tailored_bullets if bullet not in base_bullets]

    base_keys = _base_skill_universe(base_md, profile, base_cv)
    # The deterministic focus sentence quotes the target job title; terms that
    # only occur in that quoted title (e.g. "SDET", "Angular") are not claims
    # about the candidate, so exclude the sentence from the skills scan.
    skill_scan_text = tailored_md
    if job is not None and not llm_used:
        skill_scan_text = _FOCUS_SENTENCE_RE.sub("", skill_scan_text)
    unsupported_skills = [
        skill for skill in extract_skills(skill_scan_text) if skill_key(skill) not in base_keys
    ]

    base_headings = [
        line.strip() for line in base_md.splitlines() if line.startswith(("# ", "## ", "### "))
    ]
    tailored_headings = [
        line.strip() for line in tailored_md.splitlines() if line.startswith(("# ", "## ", "### "))
    ]
    headings_ok = base_headings == tailored_headings

    checks = {
        "numbers_ok": not new_numbers,
        "bullets_verbatim": not changed_bullets,
        "skills_subset": not unsupported_skills,
        "headings_unchanged": headings_ok,
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "new_numbers": new_numbers,
        "changed_bullets": changed_bullets[:10],
        "unsupported_skills": unsupported_skills[:10],
        "llm_used": llm_used,
        "llm_rejected": llm_rejected,
        "base_sha256": _sha256(base_md),
        "job_description_sha256": _description_digest(job) if job is not None else None,
    }


# ---------------------------------------------------------------------------
# Optional local LLM summary
# ---------------------------------------------------------------------------


def _ollama_summary(
    job: JobOpening,
    company_name: str | None,
    base_md: str,
    profile: CandidateProfile,
    base_cv: CandidateCV | None,
    matched: list[str],
    missing: list[str],
    settings: Settings,
) -> tuple[str | None, str | None]:
    if not settings.ollama_enabled:
        return None, None
    try:
        from app.providers.llm import OllamaProvider

        provider = OllamaProvider(timeout=20.0)
        provider.enabled_flag = settings.ollama_enabled
        provider.base_url = settings.ollama_url.rstrip("/")
        provider.model = settings.ollama_model
        if not provider.enabled():
            return None, None
        health = provider.health_check()
        if not health.healthy:
            return None, f"ollama health check failed: {health.detail}"
        summary_bounds = _find_section(base_md.splitlines(), "Professional Summary")
        base_summary = ""
        if summary_bounds is not None:
            lines = base_md.splitlines()
            base_summary = " ".join(
                line.strip()
                for line in lines[summary_bounds[0] + 1 : summary_bounds[1]]
                if line.strip()
            )
        prompt = (
            "You are editing the professional summary of a candidate CV to align it with a "
            "job description. Rewrite the summary in 2-4 sentences. You MUST NOT add any "
            "skill, technology, company, job title, date, number, metric or claim that is "
            "not present in the base CV text. Use the job description only to choose which "
            'existing facts to emphasize. Return JSON {"summary": "..."}.\n\n'
            f"BASE CV SUMMARY:\n{base_summary}\n\n"
            f"BASE CV:\n{base_md[:12000]}\n\n"
            f"JOB TITLE: {job.title}\n"
            f"COMPANY: {company_name or 'unknown'}\n"
            f"JOB DESCRIPTION:\n{(job.description or '')[:6000]}\n\n"
            f"SUPPORTED JOB TERMS (already in base CV): {', '.join(matched) or 'none'}\n"
            f"UNSUPPORTED JOB TERMS (never mention): {', '.join(missing) or 'none'}\n"
        )
        result = provider.complete_json(prompt, '{"summary": "string"}')
        if not isinstance(result, dict):
            return None, "ollama returned no JSON"
        summary = re.sub(r"\s+", " ", str(result.get("summary") or "")).strip()
        rejection = llm_summary_rejection(summary, base_md, profile, base_cv, job, company_name)
        if rejection:
            return None, rejection
        return summary, None
    except Exception as exc:  # optional provider: failure must not block tailoring
        return None, f"{type(exc).__name__}: {str(exc)[:200]}"


# ---------------------------------------------------------------------------
# Markdown -> HTML -> PDF
# ---------------------------------------------------------------------------

_CV_CSS = """
@page { size: A4; }
* { box-sizing: border-box; }
body {
  font-family: Arial, Helvetica, sans-serif;
  color: #0f172a;
  font-size: 9.4pt;
  line-height: 1.36;
  margin: 0;
}
h1 { font-size: 19pt; margin: 0 0 3pt; letter-spacing: -0.01em; }
h2 {
  font-size: 10pt;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: #1e293b;
  border-bottom: 1px solid #cbd5e1;
  padding-bottom: 2pt;
  margin: 11pt 0 4pt;
  break-after: avoid;
}
h3 { font-size: 9.8pt; margin: 7pt 0 1pt; break-after: avoid; }
p { margin: 1.5pt 0; }
ul { margin: 1.5pt 0 3pt 13pt; padding: 0; }
li { margin: 1pt 0; break-inside: avoid; }
strong { color: #0f172a; }
code {
  font-family: "SFMono-Regular", Consolas, monospace;
  font-size: 8.6pt;
  background: #f1f5f9;
  padding: 0 2pt;
  border-radius: 2pt;
}
hr { border: 0; border-top: 1px solid #e2e8f0; margin: 6pt 0; }
"""


def _inline_markdown(text: str) -> str:
    escaped = html.escape(text)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    return escaped


def markdown_to_html(markdown_text: str, *, title: str = "CV") -> str:
    parts: list[str] = []
    paragraph: list[str] = []
    list_open = False

    def flush_paragraph() -> None:
        if paragraph:
            body = "<br/>".join(_inline_markdown(line) for line in paragraph)
            parts.append(f"<p>{body}</p>")
            paragraph.clear()

    def close_list() -> None:
        nonlocal list_open
        if list_open:
            parts.append("</ul>")
            list_open = False

    for raw in markdown_text.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            flush_paragraph()
            close_list()
            continue
        if stripped.startswith("### "):
            flush_paragraph()
            close_list()
            parts.append(f"<h3>{_inline_markdown(stripped[4:].strip())}</h3>")
        elif stripped.startswith("## "):
            flush_paragraph()
            close_list()
            parts.append(f"<h2>{_inline_markdown(stripped[3:].strip())}</h2>")
        elif stripped.startswith("# "):
            flush_paragraph()
            close_list()
            parts.append(f"<h1>{_inline_markdown(stripped[2:].strip())}</h1>")
        elif stripped in {"---", "***", "___"}:
            flush_paragraph()
            close_list()
            parts.append("<hr/>")
        elif stripped.startswith(("- ", "* ")):
            flush_paragraph()
            if not list_open:
                parts.append("<ul>")
                list_open = True
            parts.append(f"<li>{_inline_markdown(stripped[2:].strip())}</li>")
        else:
            close_list()
            paragraph.append(stripped)
    flush_paragraph()
    close_list()
    body = "\n".join(parts)
    safe_title = html.escape(title)
    return (
        '<!doctype html><html><head><meta charset="utf-8"/>'
        f"<title>{safe_title}</title><style>{_CV_CSS}</style></head>"
        f"<body>{body}</body></html>"
    )


def render_markdown_pdf(markdown_text: str, output_path: Path, *, title: str = "CV") -> None:
    from playwright.sync_api import sync_playwright

    html_doc = markdown_to_html(markdown_text, title=title)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_name(output_path.name + ".tmp")
    with _RENDER_LOCK, sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.set_content(html_doc, wait_until="load")
            page.pdf(
                path=str(temporary),
                format="A4",
                print_background=True,
                margin={"top": "13mm", "bottom": "13mm", "left": "15mm", "right": "15mm"},
            )
        finally:
            browser.close()
    temporary.replace(output_path)


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _description_digest(job: JobOpening) -> str:
    return _sha256((job.description or "").strip())[:16]


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")
    return cleaned[:48] or "cv"


def job_cv_filename(job: JobOpening, company_name: str | None) -> str:
    return f"{_slug(company_name or 'company')}-{_slug(job.title)}-{str(job.id)[:8]}.pdf"


def description_source(job: JobOpening) -> str:
    length = len((job.description or "").strip())
    if length >= TITLE_ONLY_DESCRIPTION_CHARS:
        return "job_description"
    if length > 0:
        return "short_description"
    return "title_only"


def _stored_check(row: JobCV | None, key: str) -> Any:
    if row is None or not isinstance(row.fact_check, dict):
        return None
    return row.fact_check.get(key)


def _is_current(row: JobCV | None, job: JobOpening, base_cv: CandidateCV) -> bool:
    if row is None or row.status != "generated" or not row.file_path:
        return False
    if not Path(row.file_path).exists():
        return False
    if _stored_check(row, "base_sha256") != _sha256(base_cv.content_md or ""):
        return False
    return _stored_check(row, "job_description_sha256") == _description_digest(job)


def tailor_cv_for_job(
    db: Session,
    job: JobOpening,
    profile: CandidateProfile,
    *,
    force: bool = False,
    settings: Settings | None = None,
) -> JobCV:
    """Generate (or return) the tailored CV for one job/profile pair."""
    settings = settings or get_settings()
    company = db.get(Company, job.company_id) if job.company_id else None
    company_name = company.name if company else None
    existing = db.scalar(
        select(JobCV).where(JobCV.job_id == job.id, JobCV.profile_id == profile.id)
    )
    base_cv = resolve_base_cv(db, profile)
    if (
        existing is not None
        and not force
        and base_cv is not None
        and _is_current(existing, job, base_cv)
    ):
        return existing

    row = existing or JobCV(job_id=job.id, profile_id=profile.id, status="pending")
    if existing is None:
        db.add(row)
    row.status = "generating"
    row.error = None

    if base_cv is None or not (base_cv.content_md or "").strip():
        row.status = "failed"
        row.error = (
            "No base CV Markdown is stored for this profile. "
            "Run `leadforge import-cv --profile <id> --path <cv.md>`."
        )
        db.flush()
        return row

    base_md = base_cv.content_md or ""
    matched, missing = split_job_terms(job, base_md, profile, base_cv)
    llm_summary, llm_rejected = _ollama_summary(
        job, company_name, base_md, profile, base_cv, matched, missing, settings
    )
    tailored_md = tailor_markdown(
        base_md,
        job,
        company_name=company_name,
        matched=matched,
        llm_summary=llm_summary,
    )
    checks = fact_check(
        base_md,
        tailored_md,
        profile=profile,
        base_cv=base_cv,
        job=job,
        company_name=company_name,
        llm_used=bool(llm_summary),
        llm_rejected=llm_rejected,
    )
    if not checks["passed"] and llm_summary:
        # An LLM rewrite that slips past validation falls back to deterministic.
        tailored_md = tailor_markdown(
            base_md, job, company_name=company_name, matched=matched, llm_summary=None
        )
        checks = fact_check(
            base_md,
            tailored_md,
            profile=profile,
            base_cv=base_cv,
            job=job,
            company_name=company_name,
            llm_used=False,
            llm_rejected=llm_rejected or "llm output failed fact gate",
        )
        llm_summary = None

    row.base_cv_id = base_cv.id
    row.content_md = tailored_md
    row.matched_keywords = matched
    row.missing_keywords = missing
    row.matched_skills = matched
    row.fact_check = checks
    row.description_source = description_source(job)
    row.method = "ollama" if llm_summary else "deterministic"
    row.model = settings.ollama_model if llm_summary else None
    row.generated_at = utcnow()

    if not checks["passed"]:
        row.status = "failed"
        row.error = "Fact gate rejected the generated CV: " + ", ".join(
            key for key, ok in checks["checks"].items() if not ok
        )
        row.file_path = None
        db.flush()
        return row

    try:
        output = resolve_cv_output_dir(settings) / job_cv_filename(job, company_name)
        render_markdown_pdf(tailored_md, output, title=f"{profile.name} — {job.title}")
        row.file_path = str(output)
        row.status = "generated"
    except Exception as exc:
        row.status = "failed"
        row.error = f"PDF rendering failed: {type(exc).__name__}: {str(exc)[:300]}"
        row.file_path = None
    db.flush()
    return row


def passing_job_ids(
    db: Session,
    *,
    campaign: Any | None = None,
    min_score: float | None = None,
    profile_id: Any | None = None,
    limit: int | None = None,
) -> list[tuple[JobOpening, JobMatch]]:
    threshold = min_score if min_score is not None else get_settings().cv_tailoring_min_score
    stmt = (
        select(JobMatch, JobOpening)
        .join(JobOpening, JobOpening.id == JobMatch.job_id)
        .where(JobOpening.is_active.is_(True), JobMatch.score >= threshold)
    )
    if profile_id is not None:
        stmt = stmt.where(JobMatch.profile_id == profile_id)
    if campaign is not None:
        company_ids = select(CampaignCompany.company_id).where(
            CampaignCompany.campaign_id == campaign.id
        )
        stmt = stmt.where(JobOpening.company_id.in_(company_ids))
    rows = db.execute(stmt.order_by(JobMatch.score.desc())).all()
    out: list[tuple[JobOpening, JobMatch]] = []
    seen: set[tuple[Any, Any]] = set()
    for match, job in rows:
        if match.disqualifiers:
            continue
        key = (job.id, match.profile_id)
        if key in seen:
            continue
        seen.add(key)
        out.append((job, match))
        if limit is not None and len(out) >= max(0, limit):
            break
    return out


def _is_missing_base(row: JobCV) -> bool:
    return bool(row.error and "No base CV Markdown" in row.error)


def tailor_batch(
    db: Session,
    *,
    campaign: Any | None = None,
    min_score: float | None = None,
    profile_id: Any | None = None,
    job_ids: list[Any] | None = None,
    limit: int | None = None,
    force: bool = False,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Generate tailored CVs for passing jobs. Returns stats + per-job refs."""
    settings = settings or get_settings()
    threshold = min_score if min_score is not None else settings.cv_tailoring_min_score
    stats: dict[str, Any] = {
        "considered": 0,
        "generated": 0,
        "regenerated": 0,
        "skipped": 0,
        "failed": 0,
        "title_only": 0,
        "missing_base_cv": 0,
        "errors": [],
    }
    results: list[dict[str, Any]] = []
    rows = passing_job_ids(
        db,
        campaign=campaign,
        min_score=threshold,
        profile_id=profile_id,
    )
    if job_ids is not None:
        wanted = {str(item) for item in job_ids}
        rows = [(job, match) for job, match in rows if str(job.id) in wanted]
    for job, match in rows:
        if limit is not None and stats["generated"] + stats["regenerated"] + stats["failed"] >= max(
            0, limit
        ):
            break
        profile = db.get(CandidateProfile, match.profile_id)
        if profile is None:
            continue
        stats["considered"] += 1
        existing = db.scalar(
            select(JobCV).where(JobCV.job_id == job.id, JobCV.profile_id == profile.id)
        )
        had_generated = bool(
            existing
            and existing.status == "generated"
            and existing.file_path
            and Path(existing.file_path).exists()
        )
        previous_generated_at = existing.generated_at if existing else None
        row = tailor_cv_for_job(db, job, profile, force=force, settings=settings)
        if row.status == "generated":
            changed = previous_generated_at != row.generated_at or force or not had_generated
            if had_generated and not changed:
                stats["skipped"] += 1
            elif had_generated:
                stats["regenerated"] += 1
            else:
                stats["generated"] += 1
        else:
            stats["failed"] += 1
            if _is_missing_base(row):
                stats["missing_base_cv"] += 1
            stats["errors"].append({"job_id": str(job.id), "title": job.title, "error": row.error})
        if row.description_source == "title_only":
            stats["title_only"] += 1
        results.append(
            {
                "job_id": str(job.id),
                "profile_id": str(profile.id),
                "job_cv_id": str(row.id),
                "company": job.company.name if job.company else None,
                "title": job.title,
                "score": match.score,
                "status": row.status,
                "method": row.method,
                "description_source": row.description_source,
                "matched": row.matched_keywords or [],
                "missing": row.missing_keywords or [],
                "file_path": row.file_path,
                "error": row.error,
            }
        )
    db.flush()
    return {"stats": stats, "results": results}
