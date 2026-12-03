"""A bounded saved-page recovery path for verified-answer abstentions."""
from collections import defaultdict
from contextlib import closing
import os
import re
import sqlite3

from . import grounded, index, web_answer, web_evidence

REQUEST_LIMIT = 20_000
SOURCE_LIMIT = 5_200
COPY_FAILURES = {"unsupported_quote", "unknown_evidence_id", "unsupported_calculation", "unsupported_answer"}
RELATIVE = re.compile(
    r"\b(?:now|today|tonight|yesterday|tomorrow|currently|current|latest|upcoming|forthcoming|next|last|previous|past|"
    r"at present|this (?:week|month|quarter|year))\b",
    re.I,
)


PERSON_GROUP = re.compile(r"^(?:who|which|what)\b.{0,96}\b(?:players?|employees?|members?|officers?)\b", re.I)
HISTORIC = re.compile(r"\b(?:original|founding)\b", re.I)
FACT_QUESTION = re.compile(r"^(?:who|what|which|when|where)\b", re.I)
AGGREGATE = re.compile(
    r"\b(?:average|mean|median|total|sum|how many|how much|percentage|most|highest|lowest|"
    r"market caps?|dividend yield|return on assets|grossed)\b", re.I,
)


def enabled():
    return os.getenv("ME4_WEB_RECOVERY") == "1"


def eligible(question, reason):
    question = question.strip()
    if RELATIVE.search(question) or (PERSON_GROUP.search(question) and not HISTORIC.search(question)):
        return False
    if reason in COPY_FAILURES:
        return True
    return reason == "insufficient_evidence" and bool(FACT_QUESTION.search(question)) and not AGGREGATE.search(question)


def search(question, pages):
    """Rank intact blocks across saved sources and preserve per-source coverage and heading context."""
    alternate = web_evidence.pack(question, pages)
    rows = list(alternate.passages.values())
    if not rows:
        return alternate
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute(index.EVIDENCE_SCHEMA)
        db.executemany(
            "INSERT INTO evidence(id,path,locator,digest,text) VALUES (?,?,'','',?)",
            ((row["id"], row["document"], row["text"]) for row in rows
             if not row["id"].endswith("-snippet")),
        )
        hits = index.retrieve(db, question, len(rows))
    ranks = {row["id"]: n for n, row in enumerate(hits)}
    kept, by_source = set(), defaultdict(int)
    size = 0
    for row in sorted(rows, key=lambda row: ranks.get(row["id"], len(rows))):
        if row["id"] not in ranks:
            break
        length = len(row["text"])
        source = row["document"]
        if size + length <= REQUEST_LIMIT and by_source[source] + length <= SOURCE_LIMIT:
            kept.add(row["id"])
            by_source[source] += length
            size += length
    snapshots = {f"W{i}": page for i, page in enumerate(pages)}
    return grounded.Evidence(
        row | {"path": str(snapshots[row["document"]].get("path") or ""),
               "locator": snapshots[row["document"]].get("page_name") or ""}
        for row in rows if row["id"] in kept
    )


def recover(question, pages, evidence, first, context, asked):
    """Try one citation-ID answer, with the existing strict scope check, on an eligible abstention."""
    reason = first.get("reason")
    if first["status"] != "abstained" or not evidence.passages or not eligible(question, reason):
        return first, evidence
    if reason in COPY_FAILURES:
        candidate = evidence
    else:
        try:
            candidate = search(question, pages)
        except (OSError, ValueError, sqlite3.Error):
            return first, evidence
        original_text = "\n".join(old["text"] for old in evidence.passages.values())
        if not any(row["text"] not in original_text for row in candidate.passages.values()):
            return first, evidence
    try:
        result = web_answer.answer(question, candidate, context, asked)
    except (RuntimeError, ValueError):
        return first, evidence
    trace = {"usage": [*first["usage"], *result["usage"]], "replies": [*first["replies"], *result["replies"]]}
    if result["status"] in {"answered", "invalid_premise"}:
        return result | trace, candidate
    return first | trace, evidence
