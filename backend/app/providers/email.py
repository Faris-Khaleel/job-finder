"""Contact enrichment and verification.

Design rules:

* A published address is evidence, an inferred address is a hypothesis.
* MX records prove a *domain* accepts mail, never that a *mailbox* exists.
  Only an SMTP RCPT acceptance for that exact address (on a domain that is not
  catch-all) may be labelled ``provider_verified``.
* When a mail server blocks probing (common from residential IPs) the honest
  result is ``domain_validated`` or ``unverified`` — never "valid".
* Personal addresses are only kept when they were published for business
  contact; role inboxes are recorded as company channels, not people.
"""

from __future__ import annotations

import contextlib
import random
import re
import smtplib
import string
import threading
import time
from dataclasses import dataclass
from typing import Any

import dns.resolver

from app.config import get_settings
from app.enums import ContactClassification
from app.providers.base import (
    ContactCandidate,
    ContactEnrichmentProvider,
    ContactVerificationProvider,
    ProviderHealth,
    ProviderUnavailable,
    VerificationOutcome,
)
from app.services.normalize import (
    is_role_email,
    normalize_domain,
    normalize_email,
    strip_diacritics,
)
from app.services.safety import UnsafeUrl, ensure_public_url

DISPOSABLE_DOMAINS = {
    "mailinator.com",
    "guerrillamail.com",
    "10minutemail.com",
    "tempmail.com",
    "temp-mail.org",
    "yopmail.com",
    "throwawaymail.com",
    "trashmail.com",
    "getnada.com",
    "sharklasers.com",
    "dispostable.com",
    "maildrop.cc",
    "fakeinbox.com",
    "mintemail.com",
    "mytemp.email",
}

PATTERN_ORDER = [
    "first.last",
    "firstlast",
    "first_last",
    "f.last",
    "first.l",
    "flast",
    "last.first",
    "first",
]


def name_parts(full_name: str) -> tuple[str, str]:
    cleaned = strip_diacritics(full_name or "")
    cleaned = re.sub(r"[^A-Za-z\s'\-]", " ", cleaned)
    parts = [p for p in cleaned.split() if p]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0].lower(), ""
    # Treat particles like "Al", "Bin", "Van" as part of the surname.
    first = parts[0].lower()
    last = parts[-1].lower()
    return first, last


def generate_local_part(pattern: str, first: str, last: str) -> str | None:
    if not first:
        return None
    if pattern == "first":
        return first
    if not last:
        return None
    mapping = {
        "first.last": f"{first}.{last}",
        "firstlast": f"{first}{last}",
        "first_last": f"{first}_{last}",
        "f.last": f"{first[0]}.{last}",
        "first.l": f"{first}.{last[0]}",
        "flast": f"{first[0]}{last}",
        "last.first": f"{last}.{first}",
    }
    local = mapping.get(pattern)
    if not local:
        return None
    return re.sub(r"[^a-z0-9._-]", "", local)


def detect_pattern(email_local: str, first: str, last: str) -> str | None:
    local = re.sub(r"[^a-z0-9._-]", "", email_local.lower())
    for pattern in PATTERN_ORDER:
        candidate = generate_local_part(pattern, first, last)
        if candidate and candidate == local:
            return pattern
    return None


def infer_pattern(known_emails: list[str], people: list[tuple[str, str]] = ()) -> str:
    """Infer a domain's address pattern from published addresses.

    ``people`` is an optional list of (full_name, email) pairs observed on the
    same site; those give an exact mapping and beat generic guessing.
    """
    votes: dict[str, int] = {}
    for full_name, email in people:
        local = email.split("@", 1)[0]
        first, last = name_parts(full_name)
        pattern = detect_pattern(local, first, last)
        if pattern:
            votes[pattern] = votes.get(pattern, 0) + 2
    for email in known_emails:
        local = email.split("@", 1)[0]
        if "." in local:
            parts = local.split(".")
            if len(parts) == 2 and len(parts[0]) == 1:
                votes["f.last"] = votes.get("f.last", 0) + 1
            elif len(parts) == 2 or len(parts) == 3:
                votes["first.last"] = votes.get("first.last", 0) + 1
        elif len(local) > 6:
            votes["firstlast"] = votes.get("firstlast", 0) + 1
    if not votes:
        return "first.last"
    return max(votes.items(), key=lambda kv: kv[1])[0]


class PublicSiteEmailProvider(ContactEnrichmentProvider):
    """Attach emails that were literally published on the company's pages."""

    name = "public_site_email"

    def health_check(self) -> ProviderHealth:
        return ProviderHealth(self.name, True, "deterministic")

    def enrich(
        self, person: Any, company: Any, known_emails: list[dict[str, str]] | None = None
    ) -> list[ContactCandidate]:
        out: list[ContactCandidate] = []
        full_name = getattr(person, "full_name", person)
        first, last = name_parts(full_name)
        if not first:
            return out
        for item in known_emails or []:
            email = normalize_email(item.get("email") if isinstance(item, dict) else str(item))
            if not email:
                continue
            local = email.split("@", 1)[0].lower()
            compact = local.replace(".", "").replace("_", "").replace("-", "")
            matches = {
                f"{first}.{last}",
                f"{first}{last}",
                f"{first}_{last}",
                f"{first[0]}.{last}",
                f"{first}.{last[0]}",
                f"{first[0]}{last}",
                first,
            }
            if not last:
                matches = {first}
            if local in matches or (
                compact in {f"{first}{last}", f"{last}{first}"} and len(last) > 1
            ):
                source_url = item.get("source_url") if isinstance(item, dict) else None
                out.append(
                    ContactCandidate(
                        value=email,
                        classification=ContactClassification.PUBLICLY_PUBLISHED.value,
                        source_url=source_url,
                        provider=self.name,
                        confidence=0.9,
                        is_public=True,
                    )
                )
        return out


class PatternInferenceProvider(ContactEnrichmentProvider):
    """Generate the most likely address for a person from the domain pattern."""

    name = "pattern_inference"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        settings = get_settings()
        self.enabled_flag = settings.email_pattern_inference_enabled

    def health_check(self) -> ProviderHealth:
        return ProviderHealth(self.name, True, "deterministic")

    def enrich(
        self, person: Any, company: Any, known_emails: list[dict[str, str]] | None = None
    ) -> list[ContactCandidate]:
        if not self.enabled_flag:
            return []
        full_name = getattr(person, "full_name", person)
        first, last = name_parts(full_name)
        domain = getattr(company, "domain", None)
        if not first or not domain:
            return []
        emails = []
        for item in known_emails or []:
            email = normalize_email(item.get("email") if isinstance(item, dict) else str(item))
            if email and not is_role_email(email):
                emails.append(email)
        pattern = infer_pattern(emails)
        local = generate_local_part(pattern, first, last)
        if not local:
            return []
        email = f"{local}@{domain}"
        return [
            ContactCandidate(
                value=email,
                classification=ContactClassification.INFERRED.value,
                source_url=None,
                provider=self.name,
                confidence=0.25,
                is_public=False,
            )
        ]


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


@dataclass
class _DomainState:
    mx_hosts: list[str]
    catch_all: bool | None
    smtp_usable: bool
    checked_at: float


class LocalEmailVerifier(ContactVerificationProvider):
    """Deterministic multi-signal verifier.

    Signals: syntax, disposable domain, role address, MX, SMTP RCPT probe,
    catch-all detection. The provider never claims mailbox existence from MX.
    """

    name = "local_verifier"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        settings = get_settings()
        self.smtp_enabled = settings.smtp_probe_enabled
        self.smtp_timeout = settings.smtp_probe_timeout_seconds
        self.from_domain = settings.smtp_probe_from_domain
        self._cache: dict[str, _DomainState] = {}
        self._lock = threading.Lock()
        self._probes = 0
        self.max_probes = settings.smtp_probe_max_per_run
        self.resolver = dns.resolver.Resolver()
        self.resolver.timeout = 4.0
        self.resolver.lifetime = 6.0

    def health_check(self) -> ProviderHealth:
        try:
            self.resolver.resolve("example.com", "MX")
            dns_ok = True
            detail = "dns ok"
        except Exception as exc:
            dns_ok, detail = False, f"dns failure: {exc}"
        return ProviderHealth(
            self.name, dns_ok, f"{detail}; smtp={'on' if self.smtp_enabled else 'off'}"
        )

    # -- helpers ---------------------------------------------------------
    def _mx(self, domain: str) -> list[str]:
        try:
            answers = self.resolver.resolve(domain, "MX")
            records = sorted(
                ((r.preference, str(r.exchange).rstrip(".")) for r in answers),
                key=lambda x: x[0],
            )
            hosts: list[str] = []
            for _, host in records:
                if not host:
                    continue
                # MX targets are attacker-influenced (public DNS). Never open
                # an SMTP connection to a loopback/private/link-local host.
                try:
                    ensure_public_url(f"http://{host}")
                except UnsafeUrl:
                    continue
                hosts.append(host)
            return hosts
        except Exception:
            return []

    def _smtp_rcpt(self, mx_host: str, address: str) -> tuple[int, str]:
        try:
            with smtplib.SMTP(timeout=self.smtp_timeout) as smtp:
                smtp.ehlo_or_helo_if_needed()
                code, _ = smtp.mail(f"probe@{self.from_domain}")
                if code not in (250, 251):
                    return code, "MAIL FROM rejected"
                code, message = smtp.rcpt(address)
                with contextlib.suppress(Exception):
                    smtp.rset()
                return code, message.decode(errors="replace")[:200] if isinstance(
                    message, bytes
                ) else str(message)[:200]
        except TimeoutError:
            return 0, "smtp timeout"
        except (ConnectionRefusedError, OSError) as exc:
            return 0, f"smtp blocked: {exc}"
        except smtplib.SMTPServerDisconnected:
            return 0, "smtp disconnected"
        except smtplib.SMTPException as exc:
            return 0, f"smtp error: {exc}"

    def _domain_state(self, domain: str) -> _DomainState:
        with self._lock:
            cached = self._cache.get(domain)
            if cached and time.time() - cached.checked_at < 3600:
                return cached
        mx_hosts = self._mx(domain)
        catch_all: bool | None = None
        smtp_usable = False
        if mx_hosts and self.smtp_enabled and self._probes < self.max_probes:
            # Not security-sensitive: a random local part probes catch-all behaviour.
            random_local = "".join(
                random.choices(string.ascii_lowercase + string.digits, k=18)  # noqa: S311
            )
            code, _ = self._smtp_rcpt(mx_hosts[0], f"{random_local}@{domain}")
            self._probes += 1
            if code == 250:
                catch_all = True
                smtp_usable = True
            elif code in (550, 551, 553):
                catch_all = False
                smtp_usable = True
            elif code in (450, 451, 452):
                catch_all = None
                smtp_usable = True
        state = _DomainState(mx_hosts, catch_all, smtp_usable, time.time())
        with self._lock:
            self._cache[domain] = state
        return state

    # -- main ------------------------------------------------------------
    def verify(self, email: str) -> VerificationOutcome:
        email = normalize_email(email) or (email or "").strip()
        checks: list[dict[str, Any]] = []
        domain = email.split("@", 1)[1] if "@" in email else ""

        # 1. syntax
        from email_validator import EmailNotValidError, validate_email

        try:
            validate_email(email, check_deliverability=False)
            checks.append({"check": "syntax", "result": "pass"})
        except EmailNotValidError as exc:
            checks.append({"check": "syntax", "result": "fail", "detail": str(exc)})
            return VerificationOutcome(
                email, ContactClassification.INVALID.value, checks, detail="syntax"
            )

        # 2. disposable / role
        if domain.lower() in DISPOSABLE_DOMAINS:
            checks.append({"check": "disposable", "result": "fail"})
            return VerificationOutcome(
                email, ContactClassification.INVALID.value, checks, detail="disposable"
            )
        checks.append({"check": "disposable", "result": "pass"})
        if is_role_email(email):
            checks.append({"check": "role", "result": "shared_inbox"})

        # 3. MX
        state = self._domain_state(domain)
        if not state.mx_hosts:
            checks.append({"check": "mx", "result": "fail"})
            return VerificationOutcome(
                email, ContactClassification.UNAVAILABLE.value, checks, detail="no MX record"
            )
        checks.append({"check": "mx", "result": "pass", "detail": ",".join(state.mx_hosts[:2])})

        if state.catch_all is True:
            checks.append({"check": "catch_all", "result": "true"})
            return VerificationOutcome(
                email,
                ContactClassification.CATCH_ALL.value,
                checks,
                detail="domain accepts all recipients",
            )

        # 4. SMTP probe
        with self._lock:
            budget_left = self._probes < self.max_probes
        if not self.smtp_enabled or not state.smtp_usable or not budget_left:
            checks.append(
                {
                    "check": "smtp",
                    "result": "unavailable",
                    "detail": "port 25 blocked, probing disabled or probe budget reached",
                }
            )
            return VerificationOutcome(
                email,
                ContactClassification.DOMAIN_VALIDATED.value,
                checks,
                detail="MX valid; mailbox not proven",
            )

        with self._lock:
            self._probes += 1
        code, message = self._smtp_rcpt(state.mx_hosts[0], email)
        checks.append({"check": "smtp", "result": str(code), "detail": message})
        if code in (250, 251):
            return VerificationOutcome(
                email,
                ContactClassification.PROVIDER_VERIFIED.value,
                checks,
                detail="mailbox accepted by MX",
            )
        if code in (550, 551, 553, 501):
            return VerificationOutcome(
                email, ContactClassification.INVALID.value, checks, detail="mailbox rejected"
            )
        return VerificationOutcome(
            email,
            ContactClassification.DOMAIN_VALIDATED.value,
            checks,
            detail=f"inconclusive SMTP response {code}",
        )


class HunterVerifier(ContactVerificationProvider):
    """Optional paid verifier (disabled unless a key is configured)."""

    name = "hunter"
    paid = True

    def __init__(self, api_key: str = "", enabled: bool = False, **kwargs):
        super().__init__(**kwargs)
        self.api_key = api_key
        self.enabled_flag = enabled

    def enabled(self) -> bool:
        return bool(self.api_key and self.enabled_flag)

    def health_check(self) -> ProviderHealth:
        return ProviderHealth(
            self.name,
            self.enabled(),
            "configured" if self.enabled() else "disabled (needs key and HUNTER_ENABLED=true)",
        )

    def verify(self, email: str) -> VerificationOutcome:
        if not self.enabled():
            raise ProviderUnavailable("Hunter disabled (needs key and HUNTER_ENABLED=true)")
        import httpx

        self.limiter.acquire()
        start = time.monotonic()
        resp = httpx.get(
            "https://api.hunter.io/v2/email-verifier",
            params={"email": email, "api_key": self.api_key},
            timeout=self.timeout,
        )
        if resp.status_code != 200:
            self.record_usage("verify", success=False, error=str(resp.status_code))
            raise ProviderUnavailable(f"hunter status {resp.status_code}")
        data = resp.json().get("data", {})
        status = data.get("status")
        mapping = {
            "valid": ContactClassification.PROVIDER_VERIFIED.value,
            "accept_all": ContactClassification.CATCH_ALL.value,
            "invalid": ContactClassification.INVALID.value,
            "disposable": ContactClassification.INVALID.value,
            "webmail": ContactClassification.DOMAIN_VALIDATED.value,
            "unknown": ContactClassification.DOMAIN_VALIDATED.value,
            "blocked": ContactClassification.UNVERIFIED.value,
        }
        classification = mapping.get(status, ContactClassification.UNVERIFIED.value)
        latency = int((time.monotonic() - start) * 1000)
        self.record_usage("verify", latency_ms=latency, success=True, cost=0.005)
        return VerificationOutcome(
            email,
            classification,
            [{"check": "hunter", "result": status or "unknown", "detail": str(data.get("score"))}],
            provider=self.name,
            cost_usd=0.005,
            detail=f"hunter status {status}",
        )


def best_classification(outcomes: list[VerificationOutcome]) -> ContactClassification:
    from app.enums import CLASSIFICATION_RANK

    if not outcomes:
        return ContactClassification.UNVERIFIED
    return max(
        (ContactClassification(o.classification) for o in outcomes),
        key=lambda c: CLASSIFICATION_RANK[c],
    )


def contact_domain_matches(email: str, domains: list[str]) -> bool:
    email_domain = normalize_domain(email.split("@", 1)[-1]) or ""
    return email_domain in {normalize_domain(d) for d in domains if d}
