"""Normalisation helpers: domains, URLs, names, e-mail addresses, locations.

Everything here is deterministic and dependency-light so it can be unit tested
without network access. Scraped text is treated as untrusted input: helpers
only extract bounded, typed values and never execute or interpret instructions
found in content.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import tldextract

_extractor = tldextract.TLDExtract(suffix_list_urls=())

# Hosts that are never a company's own domain (aggregators / social networks).
NON_COMPANY_HOSTS = {
    "linkedin.com",
    "facebook.com",
    "twitter.com",
    "x.com",
    "instagram.com",
    "youtube.com",
    "crunchbase.com",
    "glassdoor.com",
    "indeed.com",
    "wikipedia.org",
    "medium.com",
    "github.com",
    "github.io",
    "angel.co",
    "wellfound.com",
    "g2.com",
    "bloomberg.com",
    "reuters.com",
    "techcrunch.com",
    "forbes.com",
    "thenationalnews.com",
    "gulfnews.com",
    "khaleejtimes.com",
    "arabianbusiness.com",
    "zawya.com",
    "wamda.com",
    "magnitt.com",
    "bayt.com",
    "naukrigulf.com",
    "dubizzle.com",
    "google.com",
    "searx.be",
    "bing.com",
    "duckduckgo.com",
    "tracxn.com",
    "pitchbook.com",
    "cbinsights.com",
    "dnb.com",
    "zoominfo.com",
    "apollo.io",
    "signalhire.com",
    "rocketreach.co",
    "lusha.com",
    "hunter.io",
    "bit.ly",
    "linktr.ee",
    "notion.site",
    "wordpress.com",
    "blogspot.com",
    "substack.com",
    "apple.com",
    "play.google.com",
    "apps.apple.com",
}

# TLDs that are country-code second levels; registrable domain is 3 labels.
_MULTI_LEVEL = {"co.uk", "com.au", "co.in", "com.br", "co.jp", "com.sg", "co.za", "com.tr"}

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "gclid",
    "fbclid",
    "ref",
    "ref_src",
    "trk",
    "trackingid",
    "mc_cid",
    "mc_eid",
}

LEGAL_SUFFIXES = {
    "llc",
    "ltd",
    "limited",
    "inc",
    "incorporated",
    "corp",
    "corporation",
    "co",
    "company",
    "gmbh",
    "ag",
    "sa",
    "sas",
    "bv",
    "nv",
    "plc",
    "pte",
    "pty",
    "fz",
    "fzco",
    "fzllc",
    "dmcc",
    "lcc",
    "sole",
    "establishment",
    "holding",
    "holdings",
    "group",
}


def normalize_domain(value: str | None) -> str | None:
    """Return the registrable domain (``www.`` stripped, lower-case)."""
    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = "http://" + raw
    try:
        host = (urlparse(raw).hostname or "").lower().strip(".")
    except ValueError:
        return None
    if not host:
        return None
    if host.startswith("www."):
        host = host[4:]
    ext = _extractor(host)
    if not ext.domain or not ext.suffix:
        return host if "." in host else None
    suffix = ext.suffix
    if f"{ext.domain}.{suffix}" in ("co.uk",):
        return host
    if f"{ext.domain}.{suffix}" in _MULTI_LEVEL:
        return (
            f"{ext.subdomain}.{ext.domain}.{suffix}".strip(".")
            if ext.subdomain
            else f"{ext.domain}.{suffix}"
        )
    return f"{ext.domain}.{suffix}"


def is_non_company_host(domain: str | None) -> bool:
    if not domain:
        return True
    d = domain.lower()
    return any(d == bad or d.endswith("." + bad) for bad in NON_COMPANY_HOSTS)


def normalize_url(url: str | None, keep_query: bool = False) -> str | None:
    if not url:
        return None
    url = url.strip()
    if not url:
        return None
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    try:
        parts = urlparse(url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if not host:
        return None
    scheme = "https"
    path = re.sub(r"/+", "/", parts.path or "/")
    if path != "/":
        path = path.rstrip("/")
    query = ""
    if keep_query and parts.query:
        pairs = [
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if k.lower() not in TRACKING_PARAMS
        ]
        pairs.sort()
        query = urlencode(pairs)
    return urlunparse((scheme, host, path or "/", "", query, ""))


def normalize_email(value: str | None) -> str | None:
    if not value:
        return None
    email = value.strip().strip(".,;:<>()[]\"'").lower()
    if email.startswith("mailto:"):
        email = email[7:]
    if "@" not in email:
        return None
    local, _, domain = email.rpartition("@")
    if not local or not domain:
        return None
    domain = normalize_domain(domain) or domain
    return f"{local}@{domain}"


EMAIL_RE = re.compile(
    r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,24}",
)

# Role/shared inboxes are not people. They are still useful as company channels.
ROLE_PREFIXES = {
    "info",
    "hello",
    "contact",
    "support",
    "sales",
    "team",
    "careers",
    "jobs",
    "hr",
    "press",
    "media",
    "admin",
    "office",
    "enquiries",
    "inquiries",
    "help",
    "billing",
    "legal",
    "privacy",
    "marketing",
    "partnerships",
    "recruitment",
    "talent",
    "noreply",
    "no-reply",
    "donotreply",
}


def extract_emails(text: str) -> list[str]:
    seen: list[str] = []
    for match in EMAIL_RE.findall(text or ""):
        email = normalize_email(match)
        if (
            email
            and email not in seen
            and not email.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"))
        ):
            seen.append(email)
    return seen


def is_role_email(email: str) -> bool:
    local = email.split("@", 1)[0].lower()
    return local in ROLE_PREFIXES or local.startswith(("info+", "noreply+"))


def strip_diacritics(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", value) if not unicodedata.combining(c))


def normalize_name(value: str | None) -> str:
    if not value:
        return ""
    value = strip_diacritics(value).lower()
    value = re.sub(r"[^a-z0-9\s\-']", " ", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value


def normalize_company_name(value: str | None) -> str:
    name = normalize_name(value)
    if not name:
        return ""
    tokens = [t for t in name.split(" ") if t]
    while tokens and tokens[-1] in LEGAL_SUFFIXES:
        tokens.pop()
    while tokens and tokens[0] in {"the"}:
        tokens.pop(0)
    return " ".join(tokens)


def split_name(full_name: str) -> tuple[str, str]:
    cleaned = re.sub(r"\s+", " ", (full_name or "").strip())
    cleaned = re.sub(r"\b(mr|mrs|ms|dr|eng|prof)\.?\s+", "", cleaned, flags=re.I)
    parts = cleaned.split(" ")
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], " ".join(parts[1:])


def name_from_email(email: str) -> str | None:
    local = email.split("@", 1)[0]
    local = re.sub(r"[0-9]+", "", local)
    parts = [p for p in re.split(r"[._\-+]", local) if p]
    if len(parts) < 2:
        return None
    return " ".join(p.capitalize() for p in parts[:3])


UAE_CITIES = {
    "dubai": "Dubai",
    "abu dhabi": "Abu Dhabi",
    "sharjah": "Sharjah",
    "ajman": "Ajman",
    "ras al khaimah": "Ras Al Khaimah",
    "fujairah": "Fujairah",
    "umm al quwain": "Umm Al Quwain",
    "al ain": "Al Ain",
    # Arabic spellings that appear in LinkedIn's Arabic-locale snippets.
    "دبي": "Dubai",
    "أبو ظبي": "Abu Dhabi",
    "ابو ظبي": "Abu Dhabi",
    "أبوظبي": "Abu Dhabi",
    "ابوظبي": "Abu Dhabi",
    "الشارقة": "Sharjah",
    "شارقة": "Sharjah",
    "عجمان": "Ajman",
    "رأس الخيمة": "Ras Al Khaimah",
    "راس الخيمة": "Ras Al Khaimah",
    "الفجيرة": "Fujairah",
    "أم القيوين": "Umm Al Quwain",
    "ام القيوين": "Umm Al Quwain",
    "العين": "Al Ain",
}

UAE_MARKERS = {
    "uae",
    "u.a.e",
    "united arab emirates",
    "emirates",
    "dubai",
    "abu dhabi",
    "sharjah",
    "ajman",
    "ras al khaimah",
    "fujairah",
    "umm al quwain",
    "al ain",
    "difc",
    "adgm",
    "dmcc",
    "الإمارات",
    "الامارات",
    "الإمارات العربية المتحدة",
    "الامارات العربية المتحدة",
}


def find_uae_city(text: str | None) -> str | None:
    if not text:
        return None
    low = text.lower()
    for key, canonical in sorted(UAE_CITIES.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"\b{re.escape(key)}\b", low):
            return canonical
    return None


def mentions_uae(text: str | None) -> bool:
    if not text:
        return False
    low = f" {text.lower()} "
    return any(re.search(rf"[^a-z]{re.escape(m)}[^a-z]", low) for m in UAE_MARKERS)


def domain_root_label(domain: str) -> str:
    return (domain or "").split(".")[0]


def company_slug_candidates(name: str) -> list[str]:
    base = normalize_company_name(name).replace(" ", "")
    if not base:
        return []
    return [base, f"{base}hq", f"{base}global", f"{base}uae"]


def clean_text(value: str | None, limit: int = 4000) -> str:
    if not value:
        return ""
    text = re.sub(r"<[^>]+>", " ", value)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


# Markdown/HTML fragments that frequently arrive inside meta descriptions and
# "about" copy. They are presentation syntax, not prose.
_MD_IMAGE = re.compile(r"!\s*\[[^\]]*\]\([^)]*\)")
_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MD_MARKUP = re.compile(r"(?m)^#{1,6}\s*|[*_`~]{2,}")
_HTTP = re.compile(r"https?://\S+")
_SPACES = re.compile(r"\s+")
_STRONG_UI_COPY = (
    "where would you like",
    "download the app",
    "get the app",
    "find deals",
    "order food",
    "sign up",
    "log in",
    "check out our",
    "check out some",
    "top home services",
    "top stores",
)
_UI_COPY = (
    "where would you like",
    "set my location",
    "we couldn't find",
    "we couldn’t find",
    "try a different search",
    "skip to content",
    "subscribe to our newsletter",
    "download the app",
    "cookie",
    "all rights reserved",
)


def _phrase_in(phrase: str, text: str) -> bool:
    """Whole-word/phrase check so "log in" does not match "catalog in"."""
    return re.search(rf"(?<![a-z]){re.escape(phrase)}(?![a-z])", text) is not None


def clean_description(value: str | None, limit: int = 600) -> str | None:
    """Return a prose description, or None when the text is not prose.

    Websites put image links, navigation labels and app-store badges into
    ``og:description`` often enough that storing the raw value produced fields
    like ``![](https://cdn.../hero.svg)``. Missing is better than junk: this
    keeps a description only when it reads like sentences a human wrote.
    """
    if not value:
        return None
    text = _MD_IMAGE.sub(" ", value)
    text = _MD_LINK.sub(r"\1", text)
    text = _MD_MARKUP.sub(" ", text)
    text = _HTTP.sub(" ", text)
    text = _SPACES.sub(" ", text).strip(" -|•·–—")
    # Drop the leading "#" of a markdown heading (#1 Super app...).
    text = re.sub(r"^#+\s*", "", text)
    if len(text) < 40:
        return None
    letters = sum(ch.isalpha() for ch in text)
    if letters / len(text) < 0.65:
        return None
    if len(text.split()) < 8:
        return None
    lowered = text.lower()
    if any(_phrase_in(marker, lowered) for marker in _STRONG_UI_COPY):
        return None
    if sum(_phrase_in(marker, lowered) for marker in _UI_COPY) >= 2:
        return None
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    return text


_BIDI_MARKS = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\u200b-\u200d\ufeff]")
_REMOTE_ONLY = {"remote", "worldwide", "anywhere", "global", "online", "hybrid", "remote only"}

# Common non-UAE places that show up in search snippets (Arabic + Latin).
# The table is intentionally small and deterministic; an unlisted non-UAE
# place still resolves to ``is_uae=False`` with no country.
_NON_UAE_PLACES: list[tuple[str, str | None, str | None]] = [
    ("الدوحة", "Doha", "Qatar"),
    ("الرياض", "Riyadh", "Saudi Arabia"),
    ("جدة", "Jeddah", "Saudi Arabia"),
    ("القاهرة", "Cairo", "Egypt"),
    ("بيروت", "Beirut", "Lebanon"),
    ("عمان", "Amman", "Jordan"),
    ("doha", "Doha", "Qatar"),
    ("qatar", None, "Qatar"),
    ("riyadh", "Riyadh", "Saudi Arabia"),
    ("jeddah", "Jeddah", "Saudi Arabia"),
    ("saudi arabia", None, "Saudi Arabia"),
    ("cairo", "Cairo", "Egypt"),
    ("egypt", None, "Egypt"),
    ("amman", "Amman", "Jordan"),
    ("beirut", "Beirut", "Lebanon"),
    ("london", "London", "United Kingdom"),
    ("united kingdom", None, "United Kingdom"),
    ("manchester", "Manchester", "United Kingdom"),
    ("gothenburg", "Gothenburg", "Sweden"),
    ("stockholm", "Stockholm", "Sweden"),
    ("sweden", None, "Sweden"),
    ("berlin", "Berlin", "Germany"),
    ("munich", "Munich", "Germany"),
    ("germany", None, "Germany"),
    ("amsterdam", "Amsterdam", "Netherlands"),
    ("netherlands", None, "Netherlands"),
    ("paris", "Paris", "France"),
    ("france", None, "France"),
    ("madrid", "Madrid", "Spain"),
    ("spain", None, "Spain"),
    ("dublin", "Dublin", "Ireland"),
    ("ireland", None, "Ireland"),
    ("new york", "New York", "United States"),
    ("san francisco", "San Francisco", "United States"),
    ("united states", None, "United States"),
    ("toronto", "Toronto", "Canada"),
    ("canada", None, "Canada"),
    ("sydney", "Sydney", "Australia"),
    ("australia", None, "Australia"),
    ("karachi", "Karachi", "Pakistan"),
    ("lahore", "Lahore", "Pakistan"),
    ("islamabad", "Islamabad", "Pakistan"),
    ("pakistan", None, "Pakistan"),
    ("bangalore", "Bengaluru", "India"),
    ("bengaluru", "Bengaluru", "India"),
    ("hyderabad", "Hyderabad", "India"),
    ("chennai", "Chennai", "India"),
    ("mumbai", "Mumbai", "India"),
    ("pune", "Pune", "India"),
    ("delhi", "Delhi", "India"),
    ("noida", "Noida", "India"),
    ("india", None, "India"),
    ("manila", "Manila", "Philippines"),
    ("philippines", None, "Philippines"),
    ("singapore", "Singapore", "Singapore"),
    ("kuala lumpur", "Kuala Lumpur", "Malaysia"),
    ("malaysia", None, "Malaysia"),
]

# LinkedIn renders "Location" under this label in each UI language we have seen
# in search snippets. Matching the label (not free text) is what keeps a bio
# like "teams located in Berlin and New York" from being read as a location.
_LOCATION_LABEL = re.compile(
    r"(?<![A-Za-z])(?:location|plats|الموقع|standort|lieu|localisation|ubicación|"
    r"ubicacion|locatie|posizione|lokalizacja|所在地|地点)\s*[:：]\s*",
    re.I,
)


@dataclass(frozen=True)
class ParsedLocation:
    raw: str | None
    city: str | None
    country: str | None
    is_uae: bool
    from_label: bool = False


def parse_profile_location(snippet: str | None) -> ParsedLocation | None:
    """Read an explicitly labelled location from a search-result snippet.

    Returns ``None`` when the snippet carries no location label, so callers can
    distinguish "unknown" from "known to be outside the UAE".
    """
    if not snippet:
        return None
    text = _BIDI_MARKS.sub("", snippet)
    match = _LOCATION_LABEL.search(text)
    if not match:
        city = find_uae_city(text)
        if city:
            return ParsedLocation(city, city, "United Arab Emirates", True)
        return None
    tail = text[match.end() :]
    raw = re.split(r"\s*[·|•\n]\s*", tail, maxsplit=1)[0].strip(" .,;:،؛-–—")
    if not raw:
        return None
    if raw.lower() in _REMOTE_ONLY:
        return ParsedLocation(raw, None, None, False, from_label=True)
    city = find_uae_city(raw)
    if city:
        return ParsedLocation(raw, city, "United Arab Emirates", True, from_label=True)
    if mentions_uae(raw):
        return ParsedLocation(raw, None, "United Arab Emirates", True, from_label=True)
    low = raw.lower()
    for key, place, country in _NON_UAE_PLACES:
        if key.isascii():
            if re.search(rf"(?<![A-Za-z]){re.escape(key)}(?![A-Za-z])", low):
                return ParsedLocation(raw, place, country, False, True)
        elif key in raw:
            return ParsedLocation(raw, place, country, False, True)
    return ParsedLocation(raw, None, None, False, from_label=True)


def is_outside_uae_location(snippet: str | None) -> bool:
    """True only when the snippet explicitly places the person outside the UAE.

    A remote label (including "Remote - EMEA") is not a foreign place, and a
    snippet that mentions the UAE elsewhere (e.g. "Gothenburg; hiring in
    Dubai") is left for the of-record sticky filter rather than rejected here.
    """
    parsed = parse_profile_location(snippet)
    if not parsed or not parsed.from_label or parsed.is_uae:
        return False
    raw = (parsed.raw or "").strip().lower()
    if raw in _REMOTE_ONLY or raw.startswith("remote"):
        return False
    return not mentions_uae(snippet)
