"""Minimal local ingest and ask commands."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
from time import perf_counter

from .index import ingest, retrieve, source_current
from .openrouter import complete


def abstain(reason):
    return {
        "status": "abstained",
        "answer": "I could not verify an answer from the indexed evidence.",
        "reason": reason,
        "sources": [],
    }


def verify(data, evidence):
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return abstain("invalid_model_response")
    if choices[0].get("finish_reason") != "stop":
        return abstain("incomplete_model_response")
    try:
        result = json.loads(choices[0]["message"]["content"])
    except (KeyError, TypeError, json.JSONDecodeError):
        return abstain("invalid_model_response")
    if not (isinstance(result, dict) and set(result) == {"abstain", "quotes"}
            and type(result["abstain"]) is bool
            and isinstance(result.get("quotes"), list)):
        return abstain("invalid_model_response")
    quotes = result["quotes"]
    if result["abstain"]:
        return abstain("invalid_model_response" if quotes else "insufficient_evidence")
    if not 1 <= len(quotes) <= 2:
        return abstain("invalid_model_response")

    by_id = {row["id"]: row for row in evidence}
    sources = []
    for selection in quotes:
        if not isinstance(selection, dict) or set(selection) != {"id", "quote"}:
            return abstain("invalid_model_response")
        evidence_id, quote = selection.get("id"), selection.get("quote")
        if not isinstance(evidence_id, str) or evidence_id not in by_id:
            return abstain("unknown_evidence_id")
        row = by_id[evidence_id]
        if not isinstance(quote, str):
            return abstain("invalid_model_response")
        quote = " ".join(quote.split())
        if not 1 <= len(quote) <= 350 or not re.search(
            rf"(?<!\w){re.escape(quote)}(?!\w)", row["text"]
        ):
            return abstain("unsupported_quote")
        if not source_current(row):
            return abstain("source_changed_reingest")
        sources.append({
            "id": evidence_id, "path": row["path"], "locator": row["locator"], "quote": quote,
        })
    return {"status": "answered", "answer": "\n".join(row["quote"] for row in sources),
            "sources": sources}


def ask(db, question):
    started = perf_counter()
    evidence = retrieve(db, question)
    retrieval_ms = (perf_counter() - started) * 1_000
    model_ms = None
    metadata = {}
    if not evidence:
        result = abstain("no_retrieval_matches")
    elif any(not source_current(row) for row in evidence):
        result = abstain("source_changed_reingest")
    else:
        data, model_ms = complete(question, evidence)
        result = verify(data, evidence)
        metadata = {field: data.get(field) for field in ("id", "model", "provider", "usage")}
    result.update(metadata, timings={
        "retrieval_ms": round(retrieval_ms, 3),
        "model_ms": round(model_ms, 3) if model_ms is not None else None,
        "answer_ms": round((perf_counter() - started) * 1_000, 3),
    })
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path, help="local .sqlite or .sqlite3 index")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("ingest").add_argument("folder", type=Path)
    commands.add_parser("ask").add_argument("question")
    args = parser.parse_args()
    if args.db.suffix not in {".sqlite", ".sqlite3"}:
        parser.error("--db must end in .sqlite or .sqlite3")
    try:
        if args.command == "ingest":
            start = perf_counter()
            with closing(sqlite3.connect(args.db)) as db:
                result = ingest(db, args.folder)
            result["ingest_ms"] = round((perf_counter() - start) * 1_000, 3)
        else:
            if not args.db.is_file():
                raise ValueError("No document index. Run ingest first.")
            with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                result = ask(db, args.question)
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as error:
        parser.exit(1, f"me4_voice: {error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
