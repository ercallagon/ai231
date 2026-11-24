"""Standalone web research with source-backed quotes."""

import argparse
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import Path
import re
from time import perf_counter
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from .openrouter import NoRedirect, complete


KEY_NAMES = ("ME4_TAVILY_API_KEY", "TAVILY_API_KEY")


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
    """A Tavily failure; recoverable ones (timeouts, 5xx) get one alternative search, others none."""

    def __init__(self, message, recoverable):
        super().__init__(message)
        self.recoverable = recoverable


def search(question, domains=(), *, topic="general", depth="basic", time_range=None, exclude=()):
    body = {"query": question, "search_depth": depth, "max_results": 5, "topic": topic,
            "include_answer": False, "include_raw_content": "text", "include_usage": True}
    if domains:
        body["include_domains"] = list(domains)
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
        raise SearchError(f"Tavily returned HTTP {error.code}.", error.code >= 500) from None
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
DATE_PATTERNS = (
    (re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)"), lambda m: (int(m[1]), int(m[2]), int(m[3]))),
    (re.compile(rf"\b{MONTH}\.? (\d{{1,2}}),? (20\d\d)\b", re.I), lambda m: (int(m[3]), MONTHS[m[1].lower()[:3]], int(m[2]))),
    (re.compile(rf"\b(\d{{1,2}}) {MONTH}\.?,? (20\d\d)\b", re.I), lambda m: (int(m[3]), MONTHS[m[2].lower()[:3]], int(m[1]))),
)
URGENT = re.compile(r"\b(today|tonight|yesterday|right now|this morning|this afternoon|breaking)\b", re.I)
RECENT = re.compile(r"\b(latest|newest|most recent|recent(?:ly)?|current(?:ly)?|now|this week|so far|update[sd]?|"
                    r"just (?:announced|released)|new release)\b", re.I)


def period(question, today):
    """How fresh the evidence must be: a maximum age in days (or None) and any years the user named."""
    years = {int(year) for year in re.findall(r"\b(19\d\d|20\d\d)\b", question)}
    max_age = 3 if URGENT.search(question) else 45 if RECENT.search(question) else None
    if re.search(r"\bthis month\b", question, re.I):
        max_age = min(max_age or 31, 31)
    if re.search(r"\bthis year\b", question, re.I):
        years.add(today.year)
    return {"max_age_days": max_age, "years": sorted(years)}


def parse_date(text):
    for pattern, parts in DATE_PATTERNS:
        if match := pattern.search(text or ""):
            try:
                return date(*parts(match))
            except ValueError:
                return None
    try:  # RFC 2822 dates from news feeds
        return parsedate_to_datetime(text).date() if text else None
    except (TypeError, ValueError, IndexError):
        return None


def latest_mentioned(text, today):
    found = []
    for pattern, parts in DATE_PATTERNS:
        for match in pattern.finditer(text):
            try:
                value = date(*parts(match))
            except ValueError:
                continue
            if value <= today + timedelta(days=1):
                found.append(value)
    return max(found, default=None)


def dated(evidence, today):
    """Each source's date: the publisher's date when Tavily reports one, else the latest date its text mentions."""
    for row in evidence:
        published = parse_date(row.get("published_date") or "")
        if published and published <= today + timedelta(days=1):
            row["date"], row["date_basis"] = published.isoformat(), "published"
        elif mentioned := latest_mentioned(row["text"], today):
            row["date"], row["date_basis"] = mentioned.isoformat(), "mentioned"
        else:
            row["date"], row["date_basis"] = None, None
    return evidence


def too_old(row, need, today):
    return bool(need["max_age_days"]) and (
        row["date"] is None or (today - date.fromisoformat(row["date"])).days > need["max_age_days"])


def names_year(row, need, quote=None):
    """The user's year appears in the source's date or near the cited words (or anywhere, before quoting)."""
    if not need["years"]:
        return True
    if row["date"] and int(row["date"][:4]) in need["years"]:
        return True
    text = row["text"]
    if quote is not None and (at := text.find(quote)) >= 0:
        text = text[max(0, at - 300):at + len(quote) + 300]
    return any(str(year) in text for year in need["years"])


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
        if not 1 <= len(quote) <= 350 or not re.search(rf"(?<!\w){re.escape(quote)}(?!\w)", row["text"]):
            return abstain("unsupported_quote")
        sources.append({"id": row["id"], "url": row["url"], "quote": quote})
    return {"status": "answered", "answer": "\n".join(row["quote"] for row in sources), "sources": sources}


def gather(question, domains=(), **plan):
    """One Tavily search, reduced to the retained page text. JSON-serialisable."""
    data, search_ms = search(question, domains, **plan)
    return {"evidence": retain_sources(data["results"]), "search_ms": search_ms, "usage": data.get("usage")}


def select(question, evidence, today=None):
    """One OpenRouter quote selection, verified against the page text, then checked against the question's period."""
    today = today or datetime.now(UTC).date()
    need = period(question, today)
    evidence = dated(evidence, today)
    usable = [row for row in evidence if not too_old(row, need, today) and names_year(row, need)]
    if not usable:
        return period_failure(evidence, need, "no_source_text" if not evidence else None), None, None
    urls = json.dumps({row["id"]: row["url"] for row in usable})
    dates = json.dumps({row["id"]: (f"{row['date_basis']} {row['date']}" if row["date"] else "undated")
                        for row in usable})
    completion, model_ms = complete(
        f"Question: {question}\nToday's UTC date: {today.isoformat()}. For time-sensitive questions, "
        "require evidence that establishes the requested date or current status. A historical "
        "claim alone does not establish current status. When sources disagree about current status, quote "
        "the most recent dated source only if it clearly supersedes the others; otherwise abstain. "
        "Respect any requested publisher or page. "
        "Choose a short contiguous quote and preserve any punctuation inside it. "
        f"Abstain if the evidence is insufficient. Source URLs by evidence ID: {urls}. "
        f"Source dates by evidence ID: {dates}", usable)
    result = verify(completion, usable)
    if result["status"] == "answered":
        rows = {row["id"]: row for row in usable}
        for source in result["sources"]:
            row = rows[source["id"]]
            if not names_year(row, need, source["quote"]):
                return abstain("wrong_period_evidence"), model_ms, completion.get("usage")
            source["date"], source["date_basis"] = row["date"], row["date_basis"]
        result["as_of"] = max((s["date"] for s in result["sources"] if s["date"]), default=None)
    return result, model_ms, completion.get("usage")


def period_failure(evidence, need, reason=None):
    if reason:
        return abstain(reason)
    newest = max((row["date"] for row in evidence if row["date"]), default=None)
    if need["max_age_days"]:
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


def fallback_plan(need, first_evidence):
    """One alternative, chosen by what failed: dated news for fresh questions, a deeper search elsewhere otherwise."""
    if need["max_age_days"]:
        return {"topic": "news", "time_range": "day" if need["max_age_days"] <= 3 else "month"}
    return {"depth": "advanced", "exclude": sorted({urlsplit(row["url"]).hostname for row in first_evidence})[:5]}


def research(question, domains=(), today=None):
    """Search, read the pages, verify quotes and their period, and cite. At most two searches and two model calls."""
    question = question.strip()
    if not question:
        raise ValueError("Enter a web research question.")
    started, today = perf_counter(), today or datetime.now(UTC).date()
    need = period(question, today)
    attempts, usage, plan, first, result = [], {"tavily": [], "openrouter": []}, {}, [], None
    for attempt in range(2):
        try:
            gathered = gather(question, domains, **plan)
        except SearchError as error:
            attempts.append({"plan": plan or {"topic": "general"}, "outcome": "search_failed", "error": str(error)})
            result = abstain("search_failed") | {"answer": "Web search failed, so I couldn't verify a public answer."}
            if not error.recoverable or attempt:
                break
            continue  # retry the same search once after a timeout or server error
        usage["tavily"].append(gathered["usage"])
        first = first or gathered["evidence"]
        result, model_ms, model_usage = select(question, gathered["evidence"], today)
        if model_usage is not None or model_ms is not None:
            usage["openrouter"].append(model_usage)
        attempts.append({"plan": plan or {"topic": "general"}, "sources": len(gathered["evidence"]),
                         "search_ms": round(gathered["search_ms"], 1), "model_ms": model_ms and round(model_ms, 1),
                         "outcome": result.get("reason") or "answered"})
        if result["status"] == "answered":
            break
        plan = fallback_plan(need, first)
    return {**result, "period": need, "attempts": attempts,
            "provider_requests": {"tavily": len(attempts), "openrouter": len(usage["openrouter"])},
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
