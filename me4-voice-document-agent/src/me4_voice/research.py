"""Standalone web research with source-backed quotes."""

import argparse
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from functools import partial
import json
import os
from pathlib import Path
import re
from time import perf_counter
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from . import openrouter
from .index import SUFFIXES
from .openrouter import NoRedirect

complete = partial(openrouter.complete, effort="minimal")


KEY_NAMES = ("ME4_TAVILY_API_KEY", "TAVILY_API_KEY")

AUTHORITY_REQUEST = re.compile(r"\b(?:official(?:ly)?|first[- ]party|primary sources?|from the (?:manufacturer|publisher)|"
                               r"(?:manufacturer|publisher)(?:['’]s)? (?:guidance|instructions|recommendations?|docs?|"
                               r"advice|manuals?|website)|[\w.-]+['’]s\s+(?:own\s+)?(?:website|site))\b", re.I)
HOST = r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}"
EXPLICIT_HOST = re.compile(rf"\b(https?://|site:|(?:from|on|domain|use|check|at|only)\s+)({HOST})(?![a-z0-9-]|\.[a-z0-9-])", re.I)
SYNTHESIS = re.compile(r"\b(?:summari[sz]\w*|roundup|standings|headlines|top\s+(?:\d+|two|three|four|five))\b", re.I)
SECOND_LEVEL = {"ac", "co", "com", "edu", "gov", "net", "org"}
AUTHORITY_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["issuer", "domain"],
    "properties": {"issuer": {"type": "string"}, "domain": {"type": "string"}},
}


def explicit_domains(question):
    return tuple(host.lower() for prefix, host in EXPLICIT_HOST.findall(question)
                 if prefix.strip().lower() in {"http://", "https://", "site:", "domain"}
                 or Path(host.lower()).suffix not in SUFFIXES)


def requires_authority(question):
    return bool(explicit_domains(question) or AUTHORITY_REQUEST.search(question))


def domain_match(url, domains, *, secure=False):
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower().rstrip(".")
        return (not secure or parts.scheme == "https") and any(
            host == domain or host.endswith("." + domain) for domain in domains)
    except (TypeError, ValueError):
        return False


def authority_domains(question, domains=()):
    """Pin a user-specified host, or conservatively resolve a named publisher's canonical domain."""
    explicit = tuple(dict.fromkeys(domain.lower().rstrip(".") for domain in domains or explicit_domains(question)))
    if explicit:
        return tuple(domain for domain in explicit if re.fullmatch(HOST, domain)), None
    data, _ = openrouter.request_completion(
        "Identify the organization from which the user explicitly requests first-party guidance. Copy its "
        "name verbatim from the question and give its known canonical website base domain. Do not use distributors, "
        "social platforms, search results, or guess. If the name or domain is unknown, return empty strings.",
        question, "source_authority", AUTHORITY_SCHEMA, max_tokens=200, effort="minimal",
    )
    usage = data.get("usage")
    try:
        choice = data["choices"][0]
        proposal = json.loads(choice["message"]["content"]) if choice["finish_reason"] == "stop" else {}
        issuer, domain = proposal["issuer"].strip(), proposal["domain"].strip().lower()
    except (KeyError, IndexError, TypeError, AttributeError, ValueError):
        return (), usage
    if not issuer or not re.search(rf"(?<!\w){re.escape(issuer)}(?!\w)", question, re.I) or not re.fullmatch(HOST, domain):
        return (), usage
    parts = domain.split(".")
    suffix = 2 if len(parts[-1]) == 2 and parts[-2] in SECOND_LEVEL else 1
    # A model-proposed name is a discovery lead. Only an exact name-to-base-domain match is accepted.
    # Aliases or a publisher with no identifiable public name need a domain supplied by the user.
    slug = lambda value: re.sub(r"[^a-z0-9]", "", value.lower())
    if len(parts) != suffix + 1 or slug(parts[0]) != slug(issuer) or len(slug(issuer)) < 2:
        return (), usage
    return (domain,), usage


def authority_abstention(domains=()):
    return abstain("first_party_unverified") | {"answer": (
        "I couldn't verify the requested claim from the specified first-party source." if domains else
        "I couldn't establish a first-party source for that request. Please provide the publisher's official domain.")}


def api_key():
    for name in KEY_NAMES:
        if key := os.getenv(name, "").strip():
            return key
    project = Path(__file__).resolve().parents[2]
    path = project / "configs" / "tavily.local.env"
    if path.is_file():
        if not path.resolve().is_relative_to(project) or path.stat().st_mode & 0o077:
            raise ValueError("ME4 credential file must be private and inside ME4.")
        for line in path.read_text().splitlines():
            name, _, value = line.strip().removeprefix("export ").partition("=")
            if name.strip() in KEY_NAMES and (key := value.strip().strip("\"'")):
                return key
    raise ValueError("Configure ME4_TAVILY_API_KEY or configs/tavily.local.env.")


class SearchError(RuntimeError):
    """A Tavily failure; recoverable ones (timeouts, 5xx, rate limits) are retried once, others end the search."""

    def __init__(self, message, recoverable, spoken=None):
        super().__init__(message)
        self.recoverable = recoverable
        self.spoken = spoken or "Web search failed, so I couldn't verify a public answer."


SEARCH_REFUSALS = {  # Tavily's documented error codes, said plainly instead of as a generic failure
    401: "Web search rejected this Swift's key, so nothing was searched.",
    403: "Web search rejected this Swift's key, so nothing was searched.",
    432: "This Swift's web search credits are used up, so nothing was searched.",
    433: "This Swift's web search spending limit is reached, so nothing was searched.",
}


def search(question, domains=(), *, topic="general", depth="basic", time_range=None, exclude=()):
    body = {"query": question, "search_depth": depth, "max_results": 5, "topic": topic,
            "include_answer": False, "include_raw_content": "text", "include_usage": True}
    if domains:
        body["include_domains"] = list(domains)
        body["include_domains_mode"] = "restrict"
    if time_range:
        body["time_range"] = time_range
    if exclude and not domains:
        body["exclude_domains"] = list(exclude)
    request = Request("https://api.tavily.com/search", json.dumps(body).encode(),
                      {"Authorization": f"Bearer {api_key()}", "Content-Type": "application/json"})
    started = perf_counter()
    try:
        with build_opener(NoRedirect()).open(request, timeout=20) as response:
            data = json.load(response)
    except HTTPError as error:
        raise SearchError(f"Tavily returned HTTP {error.code}.", error.code >= 500 or error.code == 429,
                          SEARCH_REFUSALS.get(error.code)) from None
    except (URLError, TimeoutError, json.JSONDecodeError) as error:
        raise SearchError(f"Tavily request failed ({type(error).__name__}).", True) from None
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise SearchError("Tavily did not return search results.", True)
    return data, (perf_counter() - started) * 1000


# ---------- Dates: when is a source from, and what period does a question need? ----------
MONTHS = {name: number for number, names in enumerate(
    (("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",), ("jun", "june"),
     ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"),
     ("dec", "december")), 1) for name in names}
MONTH = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
FUSED_YEAR_CLOCK = re.compile(rf"\b{MONTH}\.? \d{{1,2}},? (?:19|20)\d{{2}}(?=(?:[01]?\d|2[0-3]):[0-5]\d\b)", re.I)
DATE_PATTERNS = (
    (re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)"), lambda m: (int(m[1]), int(m[2]), int(m[3]))),
    (re.compile(rf"\b{MONTH}\.? (\d{{1,2}}),? (20\d\d)\b", re.I), lambda m: (int(m[3]), MONTHS[m[1].lower()[:3]], int(m[2]))),
    (re.compile(rf"\b(\d{{1,2}}) {MONTH}\.?,? (20\d\d)\b", re.I), lambda m: (int(m[3]), MONTHS[m[2].lower()[:3]], int(m[1]))),
)
# Hard windows: the user named the period. "Latest"-style questions have no fixed cutoff: they need dated evidence,
# get one search for newer sources when theirs is old, and an old answer says how old it is.
WINDOWS = ((re.compile(r"\b(today|tonight|yesterday|right now|this (?:morning|afternoon|evening)|breaking)\b", re.I), 3),
           (re.compile(r"\b(?:past|last|previous) (?:seven|7) days\b|\b(?:past|last) week\b", re.I), 7),
           (re.compile(r"\bthis week\b", re.I), 8), (re.compile(r"\bthis month\b", re.I), 31))
RECENT = re.compile(r"\b(latest|newest|most recent|recent(?:ly)?|current(?:ly)?|right now|now|so far|"
                    r"just (?:announced|released)|new (?:release|version)|latest updates?)\b", re.I)
OLD_FOR_LATEST_DAYS = 45
CURRENT_RELEASE = re.compile(
    r"\b(?:latest|newest|most recent|current)\b[^?.!]{0,45}\b(?:release|version)\b"
    r"|\b(?:release|version)\b[^?.!]{0,30}\b(?:latest|newest|current)\b", re.I)
VERSION = re.compile(r"(?<![\w.])v?\d+(?:\.\d+){1,3}(?!\w|\.\d)", re.I)
CURRENT_RELEASE_LINE = re.compile(r"\blatest(?: [\w.-]+){0,5} (?:release|version)\s*[-:–—]", re.I)
SUPERSEDED = re.compile(f"({VERSION.pattern})" + r"\s+(?:has been|is|was) superseded by\b", re.I)
RELEASE_SUBJECT = re.compile(
    r"\b(?:release|version) (?:of|for) (?P<topic>[^?;!]+?)"
    r"(?=[?;!]|\.(?:\s|$)|\s+\b(?:according to|from|on)\b|$)", re.I)
RELEASE_FOLLOWUP = re.compile(
    r"(?:and )?when (?:was (?:it|that|this version) released|did (?:it|that) come out)\s*\??", re.I)
RELEASE_DATE_QUESTION = re.compile(r"\b(?:when\b.{0,100}\b(?:released|come out)|release date)\b", re.I)
RELEASE_DATE_LINE = re.compile(r"\brelease(?:d| date)\s*(?::|on\b)?\s*", re.I)
HEADER_CHARS = 500  # publication and update lines sit at the top of the extracted page, never in footers
DATE_CUE = re.compile(r"\b(published|posted|updated|last updated|last modified|modified)\b\s*(?:on\b|:)?\s*", re.I)


def release_followup(question, last):
    """Resolve a short release-date follow-up from a verified web answer."""
    if (last.get("route") != "web" or last.get("status") != "answered"
            or not RELEASE_FOLLOWUP.fullmatch(question)):
        return None
    earlier = last.get("user") or ""
    if not CURRENT_RELEASE.search(earlier) or not (subject := RELEASE_SUBJECT.search(earlier)):
        return None
    versions = set(VERSION.findall(last.get("swift") or ""))
    if len(versions) != 1 or len(subject["topic"]) > 100:
        return None
    version, = versions
    return f"When was {subject['topic'].strip()} {version} released?", earlier if requires_authority(earlier) else None


def period(question, today):
    """What the question needs: a hard window in days (or None), soft recency, and any years the user named."""
    years = {int(year) for year in re.findall(r"\b(19\d\d|20\d\d)\b", question)}
    if re.search(r"\bthis year\b", question, re.I):
        years.add(today.year)
    window = min((days for pattern, days in WINDOWS if pattern.search(question)), default=None)
    return {"window_days": window, "recent": bool(window or RECENT.search(question)), "years": sorted(years)}


def first_date(text, today):
    """The earliest full date in text order (ISO, 'November 4, 2026', '4 Nov 2026'), if it is not in the future."""
    found = []
    for pattern, parts in DATE_PATTERNS:
        for match in pattern.finditer(text or ""):
            try:
                found.append((match.start(), date(*parts(match))))
            except ValueError:
                continue
    found = [item for item in sorted(found) if item[1] <= today + timedelta(days=1)]
    return found[0] if found else None


def parse_date(text, today):
    if found := first_date(text, today):
        return found[1]
    try:  # RFC 2822 dates from news feeds
        value = parsedate_to_datetime(text).date() if text else None
    except (TypeError, ValueError, IndexError):
        return None
    return value if value and value <= today + timedelta(days=1) else None


def header_dates(text, today):
    """Publication and update dates stated at the top of the page: a cued line ('Published: …', 'Updated …') or a
    dateline. Dates in footers, sidebars, related-story lists or the body never date the page."""
    head, found = text[:HEADER_CHARS], {}
    for cue in DATE_CUE.finditer(head):
        hit = first_date(head[cue.end():cue.end() + 40], today)
        if hit and hit[0] <= 4:
            kind = "updated" if re.search(r"updat|modif", cue[1], re.I) else "published"
            found.setdefault(kind, hit[1])
    if not found and (hit := first_date(text[:60], today)) and hit[0] == 0:
        found["published"] = hit[1]
    return found


def dated(evidence, today):
    """Each source's own date: the publisher date Tavily reports, else a cued header date. An update counts as the
    page's freshness date; event dates inside the page are only considered for the quoted words."""
    for row in evidence:
        header = header_dates(row["text"], today)
        published = parse_date(row.get("published_date") or "", today) or header.get("published")
        updated = header.get("updated")
        row["published_date"] = published.isoformat() if published else None
        if updated and (not published or updated >= published):
            row["date"], row["date_basis"] = updated.isoformat(), "updated"
        elif published:
            row["date"], row["date_basis"] = published.isoformat(), "published"
        else:
            row["date"], row["date_basis"] = None, None
    return evidence


def evidence_date(row, quote, today):
    """When the cited evidence is from: the page's own date, else a full date inside the quoted words (an event)."""
    if row["date"]:
        return row["date"], row["date_basis"]
    if hit := first_date(quote, today):
        return hit[1].isoformat(), "event"
    return None, None


def age(iso, today):
    return (today - date.fromisoformat(iso)).days


def in_window(row, need, today):
    """Before quoting: a hard window keeps pages dated inside it, and undated pages that mention a date inside it."""
    if not need["window_days"]:
        return True
    if row["date"] and 0 <= age(row["date"], today) <= need["window_days"]:
        return True
    return any(0 <= (today - value).days <= need["window_days"]
               for value in mentioned_dates(row["text"], today))


def citation_dates(row, quote, need, today):
    """Use the quoted event for period checks when it is explicit, and retain the page's own dates."""
    events = sorted(set(mentioned_dates(quote, today)))
    event = events[0].isoformat() if len(events) == 1 else None
    release_date = bool(RELEASE_DATE_LINE.search(quote))
    if event and not release_date and (at := row["text"].find(quote)) > 0:
        lead = row["text"][max(0, at - 30):at]
        release_date = any(cue.end() == len(lead) for cue in RELEASE_DATE_LINE.finditer(lead))
    if event and event == row["date"] and not release_date:
        first = first_date(quote, today)
        if first and first[0] == 0:
            event = None  # The quote opens with the page's dateline.
    stamp, basis = evidence_date(row, quote, today)
    if event and (need["recent"] or basis is None or release_date):
        stamp, basis = event, "event"
    if need["window_days"] and (not stamp or not 0 <= age(stamp, today) <= need["window_days"]
                                or any(not 0 <= (today - value).days <= need["window_days"] for value in events)):
        return None
    return {"date": stamp, "date_basis": basis, "published_date": row["published_date"], "event_date": event}


def mentioned_dates(text, today):
    values = []
    for pattern, parts in DATE_PATTERNS:
        for match in pattern.finditer(text):
            try:
                value = date(*parts(match))
            except ValueError:
                continue
            if value <= today + timedelta(days=1):
                values.append(value)
    return values


def too_old(row, need, today):
    return not in_window(row, need, today)


def names_year(row, need, quote=None):
    """Before quoting: the page is dated in, or mentions, the user's year. After quoting: the quoted words name the
    user's year, or name no year and sit on a page dated that year or within 200 characters of it. A quote about
    another year never answers this one."""
    if not need["years"]:
        return True
    wanted = set(need["years"])
    if quote is None:
        return bool(row["date"] and int(row["date"][:4]) in wanted) or any(str(y) in row["text"] for y in wanted)
    def years(text):
        # Some extracted datelines join a year to the adjacent clock (e.g. 20261:15 AM).
        separated = FUSED_YEAR_CLOCK.sub(r"\g<0> ", text)
        return {int(year) for year in re.findall(r"\b(19\d\d|20\d\d)\b", separated)}

    named = years(quote)
    if named:
        return bool(named & wanted)
    if row["date"] and int(row["date"][:4]) in wanted:
        return True
    at = row["text"].find(quote)
    context = row["text"][max(0, at - 200):at + len(quote) + 200] if at >= 0 else ""
    if years(context) & wanted:
        return True
    # Dated report and standings pages often give the edition once, above many rows.
    # Require agreement between the year in the page route and the opening text.
    path = urlsplit(row["url"]).path
    return at >= 0 and any(str(year) in path.split("/") and re.search(rf"\b{year}\b", row["text"][:300])
                           for year in wanted)


def retain_sources(results):
    retained = {}
    for row in results:
        if not isinstance(row, dict):
            continue
        url = row.get("url")
        raw = row.get("raw_content")
        if not (isinstance(url, str) and isinstance(raw, str) and raw.strip()
                and not any(ord(char) <= 32 or ord(char) == 127 for char in url)):
            continue
        try:
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
                continue
        except ValueError:
            continue
        if url not in retained:  # page text only: a search snippet alone never becomes evidence
            retained[url] = {"id": f"W{len(retained) + 1}", "url": url,
                             "text": " ".join(raw.split())[:12_000],
                             "published_date": row.get("published_date") if isinstance(row.get("published_date"), str)
                             else None}
    return list(retained.values())


def abstain(reason):
    return {"status": "abstained", "reason": reason,
            "answer": "I couldn't verify an answer from the retrieved sources.", "sources": []}


def verify(completion, evidence):
    try:
        choice = completion["choices"][0]
        if choice["finish_reason"] != "stop":
            return abstain("incomplete_model_response")
        selection = json.loads(choice["message"]["content"])
        flag, quotes = selection["abstain"], selection["quotes"]
    except (KeyError, IndexError, TypeError, json.JSONDecodeError):
        return abstain("invalid_model_response")
    if type(flag) is not bool or not isinstance(quotes, list):
        return abstain("invalid_model_response")
    if flag:
        return abstain("invalid_model_response" if quotes else "insufficient_evidence")
    if not 1 <= len(quotes) <= 2:
        return abstain("invalid_model_response")
    by_id = {row["id"]: row for row in evidence}
    sources = []
    for item in quotes:
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ("id", "quote")):
            return abstain("invalid_model_response")
        row = by_id.get(item["id"])
        if row is None:
            return abstain("unknown_evidence_id")
        quote = " ".join(item["quote"].split())
        span = page_span(quote, row["text"]) if 1 <= len(quote) <= 350 else None
        if span is None:
            return abstain("unsupported_quote") | {"rejected_quote": quote[:120], "rejected_id": row["id"]}
        sources.append({"id": row["id"], "url": row["url"], "quote": span})
    return {"status": "answered", "answer": "\n".join(row["quote"] for row in sources), "sources": sources}


def page_span(quote, text):
    """The page's own text for a quote, allowing only whitespace differences (never other characters).

    Live 2026-11-24: extraction joined "2026" and "1:15 AM" on a results page; the model's quote restored the
    space and was rejected. What is cited and spoken is always the page's span.
    """
    if (match := re.search(rf"(?<!\w){re.escape(quote)}(?!\w)", text)) is not None:
        return match.group(0)
    compact = re.sub(r"\s+", "", quote)
    if not compact:
        return None
    pattern = r"\s*".join(re.escape(char) for char in compact)
    match = re.search(rf"(?<!\w){pattern}(?!\w)", text)
    return match.group(0) if match else None


def gather(question, domains=(), **plan):
    """One Tavily search, reduced to the retained page text. JSON-serialisable."""
    data, search_ms = search(question, domains, **plan)
    evidence = retain_sources(data["results"])
    if domains:
        hosts = tuple(domain.lower().rstrip(".") for domain in domains)
        evidence = [row for row in evidence if domain_match(row["url"], hosts)]
    return {"evidence": evidence, "search_ms": search_ms, "usage": data.get("usage")}


SCOPE_BREAK = re.compile(r"[;:!?&]|\.\s|,|\b(?:and|or|but|which|whereas|while|including|along with|compared with|"
                         r"part of|belongs to|located in|lies in|is in|such as)\b",
                         re.I)
SCOPE_EXTENSION = re.compile(r"^\s+(?:and|or|region|area|territory|district|metro(?:politan)?|county|province)\b", re.I)


def subject_assertion(quote, subject):
    """A conservative scope check for a resolved scalar fact. A mention inside another
    entity's statement is not evidence about the requested entity."""
    # Do not split digit-grouping commas. Require the selected quote to be a single assertion.
    span = re.sub(r"(?<=\d),(?=\d{3}\b)", "", quote).strip()
    if SCOPE_BREAK.search(span):
        return False
    anchor = re.match(rf"(?:the\s+)?{re.escape(subject)}(?!\w)", span, re.I)
    if anchor is None:
        return False
    tail = span[anchor.end():]
    return bool(re.search(r"\w", tail)) and not SCOPE_EXTENSION.match(tail)


def select(question, evidence, today=None, *, subject=None):
    """One OpenRouter quote selection, verified against the page text, then checked against the question's period."""
    today = today or datetime.now(UTC).date()
    need = period(question, today)
    evidence = dated(evidence, today)
    usable = [row for row in evidence if in_window(row, need, today) and names_year(row, need)]
    if not usable:
        return period_failure(evidence, need, "no_source_text" if not evidence else None), None, None
    if need["recent"]:  # the selector sees the newest sources first (undated last, search order otherwise kept)
        usable.sort(key=lambda row: row["date"] or "", reverse=True)
    if SYNTHESIS.search(question) and subject is None:
        return synthesize(question, usable, need, today)
    scope = {"subject": subject} if subject else {}
    asked_versions = {token.lower().lstrip("v") for token in VERSION.findall(question)}
    release_headers = []
    if len(asked_versions) == 1 and RELEASE_DATE_QUESTION.search(question):
        for row in usable:
            for cue in RELEASE_DATE_LINE.finditer(row["text"][:2_500]):
                hit = first_date(row["text"][cue.end():cue.end() + 35], today)
                prefix = row["text"][max(0, cue.start() - 100):cue.start()]
                # A nearby replacement version in a supersession notice does not own this release date.
                heading = re.split(r"\b(?:note|notice):", prefix, maxsplit=1, flags=re.I)[0]
                versions = {token.lower().lstrip("v") for token in VERSION.findall(heading)}
                if hit and hit[0] <= 2 and versions == asked_versions:
                    release_headers.append(row | {"text": row["text"][max(0, cue.start() - 100):cue.end() + 40]})
                    break
    packet = release_headers or usable
    compact = {"max_tokens": 384} if release_headers else {}
    result, model_ms, usage = select_once(question, packet, need, today, **scope, **compact)
    requests = 1
    if release_headers and result["status"] != "answered":
        result, more_ms, more_usage = select_once(question, usable, need, today, **scope)
        model_ms, usage, requests = model_ms + more_ms, merged(usage, more_usage), requests + 1
    if requests == 1 and result.get("reason") in MODEL_FAILURES:  # the model's error, not missing evidence: one retry, no new search
        feedback = (f"Your previous selection was rejected ({result['reason']}"
                    + (f": {result['rejected_quote']!r} is not exact text of {result['rejected_id']}"
                       if result.get("rejected_quote") else "") + "). Copy one contiguous passage exactly.")
        if result["reason"] == "subject_scope_unverified":
            feedback += f" Select a single assertion specifically about {subject!r}, or abstain."
        if result["reason"] == "superseded_release":
            feedback += " Select current release evidence and omit superseded versions."
        result, more_ms, more_usage = select_once(question, usable, need, today, feedback, **scope)
        model_ms, usage, requests = model_ms + more_ms, merged(usage, more_usage), requests + 1
    current_index = CURRENT_RELEASE.search(question) and any(
        CURRENT_RELEASE_LINE.search(source["quote"]) and VERSION.search(source["quote"])
        for source in result["sources"])
    newer = [row for row in usable if need["recent"] and not current_index and result["status"] == "answered" and row["date"]
             and row["date"] > (result["as_of"] or "") and row["id"] not in {s["id"] for s in result["sources"]}]
    if newer:
        # Live 2026-11-24: a 'latest' answer quoted an April page although an ESA page dated 1 November was in the
        # same results. The newer sources get one selection of their own; the older answer stands if they don't
        # establish one.
        again, more_ms, more_usage = select_once(question, newer, need, today, **scope)
        model_ms, usage, requests = model_ms + more_ms, merged(usage, more_usage), requests + 1
        if again["status"] == "answered" and (again["as_of"] or "") > (result["as_of"] or ""):
            result = again | {"superseded": result["as_of"]}
    if requests > 1:
        usage = dict(usage or {}, model_requests=requests)
    return {k: v for k, v in result.items() if k not in ("rejected_quote", "rejected_id")}, model_ms, usage


def merged(*usages):
    """Provider usage of several calls as one record (numbers summed)."""
    total = {}
    for usage in usages:
        for key, value in (usage or {}).items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                total[key] = total.get(key, 0) + value
    return total


def select_once(question, usable, need, today, feedback="", *, subject=None, max_tokens=None):
    urls = json.dumps({row["id"]: row["url"] for row in usable})
    dates = json.dumps({row["id"]: (f"{row['date_basis']} {row['date']}" if row["date"] else "undated")
                        for row in usable})
    completion, model_ms = complete(
        f"Question: {question}\nToday's UTC date: {today.isoformat()}. For time-sensitive questions, "
        "require evidence that establishes the requested date or current status. A historical "
        "claim alone does not establish current status. For 'latest' questions, quote the newest event the "
        "sources establish for this subject. When sources disagree about current status, quote "
        "the source that establishes the newer event or current status; otherwise abstain. Prefer the "
        "responsible organization or publisher's own current listing, announcement or records. Treat "
        "publication and update dates as page metadata, never as the date of the event itself. For a "
        "time window, select a passage that includes the event date when the page states it. "
        + ("For latest stable versions, prefer the publisher's current download or release index. "
           "Distinguish the overall stable release from prereleases, older supported branches, and "
           "historical releases marked superseded. Include the exact version and its own release date "
           "if the source provides both, using a second quote if necessary. "
           if CURRENT_RELEASE.search(question) else "") +
        "The quote itself must name or unambiguously refer to the exact entity and measurement asked about. "
        "A parent region, similarly named entity, or headline that omits the requested facts is insufficient. "
        "Respect any requested publisher or page. If asked when a release occurred, quote its explicitly "
        "stated release date for that exact version. A page date or an unrelated release date is insufficient. "
        "Choose a short contiguous quote and preserve any punctuation inside it. "
        f"Abstain if the evidence is insufficient. Source URLs by evidence ID: {urls}. "
        f"Source dates by evidence ID: {dates}" + (f"\n{feedback}" if feedback else "") +
        (f"\nUse exactly one short assertion beginning with {subject!r} (optionally preceded by 'the'). "
         "Stop before clauses about other entities. An incidental mention is insufficient." if subject else ""), usable,
        **({"max_tokens": max_tokens} if max_tokens else {}))
    result = verify(completion, usable)
    if result["status"] == "answered":
        if subject and (len(result["sources"]) != 1 or not subject_assertion(result["sources"][0]["quote"], subject)):
            return abstain("subject_scope_unverified"), model_ms, completion.get("usage")
        rows = {row["id"]: row for row in usable}
        for source in result["sources"]:
            row = rows[source["id"]]
            if CURRENT_RELEASE.search(question) and (
                    set(VERSION.findall(source["quote"])) & set(SUPERSEDED.findall(row["text"][:2_500]))):
                return abstain("superseded_release"), model_ms, completion.get("usage")
            if not names_year(row, need, source["quote"]):
                return abstain("wrong_period_evidence"), model_ms, completion.get("usage")
            stamps = citation_dates(row, source["quote"], need, today)
            if stamps is None:
                return period_failure([row], need), model_ms, completion.get("usage")
            source.update(stamps)
        result["as_of"] = max((s["date"] for s in result["sources"] if s["date"]), default=None)
    return result, model_ms, completion.get("usage")


def synthesize(question, web, need, today, *, documents=()):
    """Synthesize original evidence once and restore only verified original citations."""
    from . import grounded
    from .index import source_current

    rows = {row["id"]: row for row in (*documents, *web)}
    passages = [
        row | {"label": (f"Public source {row['url']} ({row.get('date') or 'undated'})" if "url" in row else
                         f"Local document {Path(row['path']).name}, {row['locator']}")}
        for row in rows.values()
    ]
    instructions = (
        "Cover each requested part with a supporting quote. Copy contiguous quotes exactly. "
        "Write concise natural sentences for speech and keep raw table rows in the quotes. "
        "Use the exact subject, geography, metric, and period asked for. A broader area's figure or merely "
        "a headline, episode title or row label does not establish the requested facts. "
        "For current claims prefer the responsible organization's own current records. Distinguish "
        "when an event occurred from when its source was published or updated. For a requested time window, "
        "include the event date in the quote when the source gives it. "
        "If a needed part has no support, abstain."
    )
    if documents:
        instructions += " Use both the local and public evidence, with a distinct attributed claim from each."

    def original_quote(quote, row):
        quote = " ".join(quote.split())
        return page_span(quote, row["text"]) if 1 <= len(quote) <= 350 else None

    started = perf_counter()
    result = grounded.answer(question, grounded.Evidence(passages), style="complete", guidance=instructions,
                             max_attempts=1, quote_match=original_quote, effort="minimal", asked=today)
    elapsed = (perf_counter() - started) * 1000
    usage = merged(*result["usage"])
    if result["status"] != "answered":
        return abstain(result["reason"] or "insufficient_evidence"), elapsed, usage
    sources = []
    for selected in result["sources"]:
        row = rows[selected["id"]]
        quote = selected["quote"]
        if "url" in row:
            if not names_year(row, need, quote):
                return abstain("wrong_period_evidence"), elapsed, usage
            stamps = citation_dates(row, quote, need, today)
            if stamps is None:
                return period_failure([row], need), elapsed, usage
            sources.append({"id": row["id"], "url": row["url"], "quote": quote, **stamps})
        else:
            if not source_current(row):
                return abstain("source_changed_reingest"), elapsed, usage
            sources.append({"id": row["id"], "path": row["path"], "locator": row["locator"], "quote": quote})
    if documents and {"url" in row for row in sources} != {True, False}:
        return abstain("missing_requested_source_type"), elapsed, usage
    return {"status": "answered", "answer": result["answer"], "sources": sources,
            "as_of": max((row["date"] for row in sources if row.get("date")), default=None)}, elapsed, usage


def period_failure(evidence, need, reason=None):
    if reason:
        return abstain(reason)
    newest = max((row["date"] for row in evidence if row["date"]), default=None)
    if need["window_days"]:
        result = abstain("stale_evidence")
        result["answer"] = ("I only found older sources" + (f"; the newest is from {spoken_date(newest)}" if newest else "")
                            + ", so I can't confirm the current answer.")
    else:
        result = abstain("wrong_period_evidence")
        result["answer"] = f"I couldn't find sources about {' or '.join(map(str, need['years']))}."
    result["newest_source_date"] = newest
    return result


def spoken_date(iso):
    value = date.fromisoformat(iso)
    return f"{value.day} {value.strftime('%B %Y')}"


def needs_newer(result, need, today):
    """A 'latest' answer whose evidence is undated or old earns a search for newer sources."""
    return (need["recent"] and not need["window_days"] and result["status"] == "answered"
            and (result["as_of"] is None or age(result["as_of"], today) > OLD_FOR_LATEST_DAYS))


# Global safeguards for one question, instead of a fixed number of attempts. Searches stop earlier when an
# answer is verified, when a search adds no new pages, or when the failure can't be fixed by searching again.
MAX_SEARCHES, MAX_SELECTIONS, MAX_CREDITS, SEARCH_BUDGET_S = 4, 5, 5, 25.0  # advanced depth costs 2 credits
MODEL_FAILURES = {"invalid_model_response", "incomplete_model_response", "unsupported_quote", "unknown_evidence_id",
                  "subject_scope_unverified", "superseded_release"}


def initial_search(question, today, domains=()):
    need = period(question, today)
    if days := need["window_days"]:
        window = "day" if days <= 3 else "week" if days <= 8 else "month"
        return question, {"topic": "general" if domains else "news", "time_range": window}
    if CURRENT_RELEASE.search(question):
        # Keep the full topic, including subjects mentioned before “latest”.
        topic = re.sub(r"^(?:(?:could|can|would) you (?:please )?)?"
                       r"(?:look up|find|search(?: the web)?(?: for)?)[ :]+", "", question, flags=re.I)
        topic = re.split(r"[?!.]\s+(?:use|check)\s+", topic, maxsplit=1, flags=re.I)[0].strip(" ?")
        return f"{topic} official downloads release notes", {}
    return question, {}


def search_plans(need, seen_hosts, domains=()):
    """Alternatives in order, each aimed at what the earlier searches lacked (never the same plan twice)."""
    if need["window_days"]:
        window = "day" if need["window_days"] <= 3 else "week" if need["window_days"] <= 8 else "month"
        # Publisher pages and release logs are also indexed outside the news corpus.
        if not domains:
            yield {"time_range": window}
        # An older or undated index may report a current event. The quote still has to pass the date check.
        yield {"depth": "advanced"}
    elif need["recent"]:
        yield {"topic": "news", "time_range": "year"}
        yield {"depth": "advanced", "time_range": "month"}
        yield {"depth": "advanced", "exclude": sorted(seen_hosts)[:5]}
    else:
        yield {"depth": "advanced", "exclude": sorted(seen_hosts)[:5]}
        yield {"topic": "news", "depth": "advanced"}


def settle_recent(result, today):
    """The best 'latest' answer found is old or undated: answer with its age stated, or decline when undated."""
    if result["as_of"] is None:
        return abstain("undated_evidence") | {
            "answer": "I found sources, but none is dated, so I can't tell whether this is the latest."}
    label = ("The newest event I verified is from" if any(
        source.get("date") == result["as_of"] and source.get("date_basis") == "event"
        for source in result["sources"]) else "The newest source I found is from")
    return result | {"answer": f"{label} {spoken_date(result['as_of'])}, so there may be "
                               f"newer information. {result['answer']}", "possibly_outdated": True}


def research(question, domains=(), today=None, *, authority_question=None, require_first_party=False, subject=None):
    """Search, read the pages, verify quotes and their period, and cite; search again only while it can help."""
    question = question.strip()
    if not question:
        raise ValueError("Enter a web research question.")
    started, today = perf_counter(), today or datetime.now(UTC).date()
    need = period(question, today)
    attempts, usage = [], {"tavily": [], "openrouter": []}
    scoped = bool(domains or require_first_party or authority_question is not None or requires_authority(question))
    if scoped:
        domains, resolution_usage = authority_domains(authority_question or question, domains)
        if resolution_usage is not None:
            usage["openrouter"].append(resolution_usage)
    query, plan = initial_search(question, today, domains)
    seen, hosts, result, held, plans, retried, repeats = set(), set(), None, None, None, False, 0
    while (not scoped or domains) and len(attempts) < MAX_SEARCHES and len(usage["openrouter"]) < MAX_SELECTIONS:
        try:
            gathered = gather(query, domains, **plan)
        except SearchError as error:
            attempts.append({"plan": plan or {"topic": "general"}, "outcome": "search_failed", "error": str(error)})
            result = abstain("search_failed") | {"answer": error.spoken}
            if not error.recoverable or retried:
                break
            retried = True
            continue  # the same search once more after a timeout, server error or rate limit
        usage["tavily"].append(gathered["usage"])
        if scoped:
            gathered["evidence"] = [row for row in gathered["evidence"] if domain_match(row["url"], domains, secure=True)]
        fresh = [row for row in gathered["evidence"] if row["url"] not in seen]
        repeats = repeats + 1 if attempts and not fresh else 0
        seen |= {row["url"] for row in gathered["evidence"]}
        hosts |= {urlsplit(row["url"]).hostname for row in gathered["evidence"]}
        record = {"plan": plan or {"topic": "general"}, "sources": len(gathered["evidence"]), "new": len(fresh),
                  "search_ms": round(gathered["search_ms"], 1)}
        if repeats:  # nothing new to read; model errors were already retried on the same pages in select
            attempts.append(record | {"outcome": "no_new_sources"})
            if repeats >= 2:  # two different plans added nothing: more searching is unlikely to help
                break
        else:
            try:
                result, model_ms, model_usage = select(question, gathered["evidence"], today,
                                                       **({"subject": subject} if subject else {}))
            except RuntimeError as error:  # the selector failed: keep what was already verified
                attempts.append(record | {"outcome": "model_failed", "error": str(error)[:120]})
                result = abstain("model_unavailable") | {
                    "answer": "The language model was unavailable, so I couldn't verify a public answer."}
                break
            if model_usage is not None or model_ms is not None:
                usage["openrouter"].append(model_usage)
            attempts.append(record | {"model_ms": model_ms and round(model_ms, 1),
                                      "outcome": result.get("reason") or "answered", "as_of": result.get("as_of")})
            if result["status"] == "answered":
                held = result if held is None or (result["as_of"] or "") > (held["as_of"] or "") else held
                if not needs_newer(result, need, today):
                    break
        if perf_counter() - started > SEARCH_BUDGET_S:
            break
        plans = plans or search_plans(need, hosts, domains)
        if (plan := next(plans, None)) is None:
            break
        spent = sum(int((u or {}).get("credits") or 1) for u in usage["tavily"])
        if spent + (2 if plan.get("depth") == "advanced" else 1) > MAX_CREDITS:
            break
    if held is not None and (result["status"] != "answered" or (result["as_of"] or "") <= (held["as_of"] or "")):
        result = held
    if result is None or (scoped and result["status"] != "answered" and result.get("reason") in {
            "no_source_text", "insufficient_evidence"}):
        result = authority_abstention(domains)
    if needs_newer(result, need, today):
        result = settle_recent(result, today)
    return {**result, "period": need, "attempts": attempts,
            "provider_requests": {"tavily": len(attempts), "openrouter": sum(
                (u or {}).get("model_requests", 1) for u in usage["openrouter"])},
            "timing_ms": {"total": (perf_counter() - started) * 1000},
            "usage": usage}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", help="Public web research question")
    parser.add_argument("--domain", action="append", default=[], help="Restrict search to this domain (repeatable)")
    args = parser.parse_args()
    try:
        result = research(args.question, args.domain)
    except (RuntimeError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
