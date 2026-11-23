"""Standalone web research with source-backed quotes."""

import argparse
from datetime import UTC, datetime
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


def search(question, domains=()):
    body = {"query": question, "search_depth": "basic", "max_results": 5,
            "include_answer": False, "include_raw_content": "text", "include_usage": True}
    if domains:
        body["include_domains"] = list(domains)
    request = Request("https://api.tavily.com/search", json.dumps(body).encode(),
                      {"Authorization": f"Bearer {api_key()}", "Content-Type": "application/json"})
    started = perf_counter()
    try:
        with build_opener(NoRedirect()).open(request, timeout=20) as response:
            data = json.load(response)
    except HTTPError as error:
        raise RuntimeError(f"Tavily returned HTTP {error.code}.") from None
    except (URLError, TimeoutError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Tavily request failed ({type(error).__name__}).") from None
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise RuntimeError("Tavily did not return search results.")
    return data, (perf_counter() - started) * 1000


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
        if url not in retained:
            retained[url] = {"id": f"W{len(retained) + 1}", "url": url,
                             "text": " ".join(raw.split())[:12_000]}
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


def gather(question, domains=()):
    """Step 1: one Tavily search, reduced to the retained source text. JSON-serialisable."""
    data, search_ms = search(question, domains)
    return {"evidence": retain_sources(data["results"]), "search_ms": search_ms, "usage": data.get("usage")}


def select(question, evidence):
    """Step 2: one OpenRouter quote selection, verified against the retained source text."""
    if not evidence:
        return abstain("no_source_text"), None, None
    today = datetime.now(UTC).date().isoformat()
    urls = json.dumps({row["id"]: row["url"] for row in evidence})
    completion, model_ms = complete(
        f"Question: {question}\nToday's UTC date: {today}. For time-sensitive questions, "
        "require evidence that establishes the requested date or current status. A historical "
        "claim alone does not establish current status. Respect any requested publisher or page. "
        "Choose a short contiguous quote and preserve any punctuation inside it. "
        f"Abstain if the evidence is insufficient. Source URLs by evidence ID: {urls}", evidence)
    return verify(completion, evidence), model_ms, completion.get("usage")


def research(question, domains=()):
    question = question.strip()
    if not question:
        raise ValueError("Enter a web research question.")
    started = perf_counter()
    gathered = gather(question, domains)
    result, model_ms, model_usage = select(question, gathered["evidence"])
    return {**result, "timing_ms": {"search": gathered["search_ms"], "model": model_ms,
                                    "total": (perf_counter() - started) * 1000},
            "usage": {"tavily": gathered["usage"], "openrouter": model_usage}}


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
