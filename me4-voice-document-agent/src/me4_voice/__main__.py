"""Minimal local ingest and ask commands."""

import argparse
from contextlib import closing
from decimal import Decimal
from itertools import combinations
import json
from pathlib import Path
import re
import sqlite3
from time import perf_counter

from .index import excerpt, ingest, lexical_scored, question_tokens, retrieve, source_current
from .openrouter import complete, complete_visual
from . import crosslingual, progressive, visual


def abstain(reason):
    return {
        "status": "abstained",
        "answer": "I could not verify an answer from the indexed evidence.",
        "reason": reason,
        "sources": [],
    }


def verify(data, evidence, *, web_evidence=None):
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

    documents = {row["id"]: row for row in evidence}
    web = {row["id"]: row for row in web_evidence or ()}
    by_id = documents | web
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
        if evidence_id in web:
            sources.append({"id": evidence_id, "url": row["url"], "quote": quote})
        else:
            if not source_current(row):
                return abstain("source_changed_reingest")
            sources.append({
                "id": evidence_id, "path": row["path"], "locator": row["locator"], "quote": quote,
            })
    if web_evidence is not None and {"url" in row for row in sources} != {True, False}:
        return abstain("missing_requested_source_type")
    return {"status": "answered", "answer": "\n".join(row["quote"] for row in sources),
            "sources": sources}


CHART_SUBJECT = re.compile(r"\b(?:charts?|graphs?|plots?|series|axes|axis|legend)\b", re.I)


def chart_subject_matches(question, requested, visible):
    """Check that a visible label supports the reported span of the question."""
    def words(value):
        return re.findall(r"[^\W_]+", value.casefold())

    label = words(visible)
    subject = words(requested)
    if not label or len(visible) > 180 or len(requested) > 120:
        return False
    if not subject:  # generic reference to a chart; the model still has to provide its visible label
        return True
    query = words(question)
    # Pi 2026-12-02 (G18): the question named the visible series verbatim ("recovered braking energy") while
    # requested_series held the document title. A visible label of two or more words that the question itself
    # contains, word for word, identifies the requested subject.
    if len(label) >= 2 and any(query[i:i + len(label)] == label for i in range(len(query) - len(label) + 1)):
        return True
    ignored = {"the", "a", "an", "of", "for", "in", "chart", "graph", "plot", "series", "s"}
    terms = set(subject) - ignored
    label_terms = set(label) - ignored
    for start in range(len(query) - len(subject) + 1):
        span = query[start:start + len(subject)]
        if span == subject:
            return bool(terms) and len(terms & label_terms) >= max(min(2, len(terms)), (2 * len(terms) + 2) // 3)
        # Accept one truncated ASR word only when the visible label supplies the expansion
        # and at least two other topic words in that same label survive in the transcript.
        differences = [(heard, wanted) for heard, wanted in zip(span, subject) if heard != wanted]
        if len(differences) == 1 and label_terms <= terms and len(label_terms & set(span)) >= 2:
            heard, wanted = differences[0]
            if wanted in label_terms and 2 <= len(heard) < len(wanted) and wanted.startswith(heard):
                return True
    return False


def chart_labels_match(question, selection):
    """Bind a chart's identity and its selected legend label independently."""
    if "visible_subject" not in selection:
        # Retained responses from before the chart and legend fields were separate.
        return chart_subject_matches(question, selection["requested_series"], selection["visible_series"])
    requested, visible = selection["requested_subject"], selection["visible_subject"]
    series, legend = selection["requested_series"], selection["visible_series"]
    if not selection["multiple_series"]:
        return not (series or legend) and chart_subject_matches(question, requested, visible)

    def tokens(text):
        return re.findall(r"[^\W_]+", text.casefold())

    selected, heard = tokens(legend), tokens(series)
    query = " " + " ".join(tokens(question)) + " "
    if (not selected or selected != heard or len(legend) > 120 or len(series) > 120
            or f" {' '.join(heard)} " not in query or not tokens(visible) or len(visible) > 180):
        return False
    if not requested:
        return True
    # "Site measured heat" can name the "Site seasonal heat" chart and the "Measured" series at once.
    # Remove the verified legend words and require all the remaining subject words on the printed chart.
    subject = tokens(requested)
    terms = set(subject) - set(heard) - {"the", "a", "an", "of", "for", "in", "chart", "graph", "plot", "series", "s"}
    return (0 < len(requested) <= 120 and bool(terms) and f" {' '.join(subject)} " in query
            and terms <= set(tokens(visible)))


EACH_YEAR = re.compile(r"\b(?:each|every)\s+year\b|\byear[- ]by[- ]year\b|\ball\s+annual values\b", re.I)
SHARED_UNIT = re.compile(r"(?:[A-Za-z%/$\u20ac\u00a3]+(?: [A-Za-z/]+){0,2})?")
VALUE_UNIT = re.compile(r"(-?[0-9]{1,12}(?:\.[0-9]{1,6})?)\s*([A-Za-z][A-Za-z/]{0,11})")


def verify_visual(data, images, *, years=(), question="", chart=False):
    try:
        choice = data["choices"][0]
        if choice["finish_reason"] != "stop":
            return abstain("incomplete_model_response")
        selection = json.loads(choice["message"]["content"])
    except (KeyError, IndexError, TypeError, json.JSONDecodeError):
        return abstain("invalid_model_response")
    chart = chart or bool(years)
    chart_fields = {"requested_series", "visible_series"} if chart else set()
    separate = chart and isinstance(selection, dict) and bool(
        {"requested_subject", "visible_subject", "multiple_series"} & selection.keys())
    if separate:
        chart_fields |= {"requested_subject", "visible_subject"}
    expected = ({"abstain", "source_id", "answer", "count"} | chart_fields
                | ({"multiple_series"} if separate else set()) | ({"values"} if years else set()))
    if (not isinstance(selection, dict) or set(selection) != expected
            or type(selection["abstain"]) is not bool or type(selection["count"]) is not int
            or separate and type(selection["multiple_series"]) is not bool
            or not all(isinstance(selection[key], str) for key in {"source_id", "answer"} | chart_fields)):
        return abstain("invalid_model_response")
    source_id, answer, count = selection["source_id"], " ".join(selection["answer"].split()), selection["count"]
    if selection["abstain"]:
        return abstain("invalid_model_response" if source_id or answer or count != -1 or selection.get("values")
                       or any(selection[key] for key in chart_fields) or selection.get("multiple_series")
                       else "insufficient_evidence")
    if source_id not in images:
        return abstain("unknown_visual_evidence_id")
    if chart and not chart_labels_match(question, selection):
        return abstain("chart_subject_unverified")
    if years:
        values = selection["values"]
        # Pi 2026-12-02 (G18): every value carried the same visible unit ("14 MWh"), as the general chart rule asks.
        # One shared unit moves to answer; the numbers are unchanged. Mixed or partial units stay refused.
        if isinstance(values, list) and values and all(isinstance(value, str) for value in values):
            units = {match.group(2) if (match := VALUE_UNIT.fullmatch(value.strip())) else None for value in values}
            if len(units) == 1 and None not in units:
                values = [VALUE_UNIT.fullmatch(value.strip()).group(1) for value in values]
                answer = units.pop()
        # Pi 2026-12-02 (G18): answer holds the shared unit, but the model wrote a sentence there and the template
        # spliced it after every value. Only a short unit is kept; otherwise the verified numbers stand alone.
        if not SHARED_UNIT.fullmatch(answer):
            answer = ""
        if (count != -1 or len(answer) > 45 or not isinstance(values, list) or len(values) != len(years)
                or any(not isinstance(value, str) or not re.fullmatch(r"-?[0-9]{1,12}(?:\.[0-9]{1,6})?%?", value)
                       for value in values)
                or len({value.endswith("%") for value in values}) != 1):
            return abstain("incomplete_chart_series")
        numbers = [Decimal(value.rstrip("%")) for value in values]
        labels = [f"{value}{' ' + answer if answer else ''} in {year}" for value, year in zip(values, years)]
        peak, low = numbers.index(max(numbers)), numbers.index(min(numbers))
        if EACH_YEAR.search(question):
            answer = ", ".join(labels[:-1]) + ", and " + labels[-1] + "." if len(labels) > 1 else labels[0] + "."
        elif peak == low:
            answer = f"It stayed at {labels[0].rsplit(' in ', 1)[0]} from {years[0]} to {years[-1]}."
        else:
            parts = [f"It went from {labels[0]} to {labels[-1]}"]
            if 0 < peak < len(years) - 1:
                parts.append(f"with a peak of {labels[peak]}")
            if 0 < low < len(years) - 1:
                parts.append(f"with a low of {labels[low]}")
            answer = ", ".join(parts) + "."
    if not 1 <= len(answer) <= 350 or count < -1:
        return abstain("invalid_model_response")
    row, _ = images[source_id]
    if not visual.source_current(row):
        return abstain("source_changed_reingest")
    return {"status": "answered", "answer": f"{count} {answer}" if count >= 0 else answer,
            "count": count if count >= 0 else None,
            "sources": [{key: row[key] for key in ("id", "path", "locator")} | {"evidence_kind": "pixels"}]}


def retrieve_evidence(db, question, bge_model=None, *, visual_hints=True, visual_answers=False, limit=6,
                      named_deck=False, translate=True):
    """(evidence rows, index status, visual rows). With translate, a question in another language than the indexed
    documents is retrieved in theirs (crosslingual); index["retrieval_query"] then records the query and its usage."""
    index = None
    visual_rows = []
    if progressive.enabled(db):
        db.row_factory = sqlite3.Row
        query, translated = crosslingual.retrieval_query(db, question) if translate else (question, None)
        with db:
            db.execute("BEGIN")
            index = progressive.status(db, visual_hints=visual_hints)
            dense = bge_model is not None and progressive.dense_ready(index)
            evidence = (progressive.retrieve_dense(db, query, bge_model, visual_hints=visual_hints, limit=limit,
                                                   partial=index["vectors"] < index["embeddable"])
                        if dense else retrieve(db, query, limit))
            if named_deck:
                decks = visual.named_sources(db, question)
                if len(decks) == 1 and decks[0][1].suffix.casefold() == ".pptx":
                    path = str(decks[0][1])
                    # A deck title identifies the source even when only its cover repeats the title.
                    # Keep that deck's original rows and backfill from its slides if global ranking hid them.
                    scoped = {row["id"]: row for row in evidence if row["path"] == path}
                    for row, _ in lexical_scored(db, question_tokens(question), limit, path=path):
                        scoped.setdefault(row["id"], row)
                    evidence = list(scoped.values())[:limit]
            if visual_hints and visual_answers:
                visual_rows = visual.candidates(db, evidence) if dense else []
                if exact := visual.caption_candidate(db, question):
                    if not visual_rows or visual_rows[0]["id"] != exact["id"]:
                        visual_rows = [*visual_rows[:1], exact]
        index["retrieval"] = "bge" if dense else "fts5"
        if translated:
            index["retrieval_query"] = translated
    elif bge_model is not None:
        raise ValueError("BGE questions require a progressive index.")
    else:
        evidence = retrieve(db, question, limit)
    return [row for row in evidence if row["text"]], index, visual_rows


VISUAL_QUESTION = re.compile(
    r"\b(charts?|flow[- ]?charts?|graphs?|plots?|diagrams?|figures?|photos?|pictures?|images?|drawings?|maps?|screenshots?|"
    r"illustrations?|engravings?|engraved|frontispieces?|(?:satellite|survey|illustrated)\s+plates?|"
    r"colou?rs?|look(?:s)? like|shown|depict\w*|visible|arrows?|bars?|trend|lines? on|pie|axis|legend|"
    # A capitalized "Square" or "Circle" after a word is part of a name ("Ozamiz Square"), not a drawn shape.
    r"shapes?|(?-i:circles?|squares?(?![ \t-]+brackets?\b))|(?<![\w'] )(?-i:Circles?|Squares?(?![ \t-]+brackets?\b))|diamonds?|triangles?|hexagons?|slide\s+[1-9][0-9]*)\b", re.I)
DECK_REFERENCE = re.compile(r"\b(?:decks?|presentations?|pptx)\b", re.I)
PHOTO_ONLY_TEXT = ("I can only read the text in {name} (OCR). Answering about what the image shows needs visual "
                   "answers, which are off on this Swift.")


# Questions that ask for an explanation, list, comparison or several parts: one or two verbatim quotes cannot hold
# their answer (live 2026-11-28: six modernization initiatives and seven listed uncertainties both abstained as
# unsupported quotes), so they get a written answer verified like the benchmark's: verbatim quotes, every figure
# quoted or calculated, one correction. "How many", "how long" or "how much" ask for one figure and stay quoted; "how
# does", "how is" and "how to" ask how something works.
IN_DEPTH = re.compile(r"\b(?:explain|describe|why|compare|contrast|relationship|impact|factors|steps|what are|list|"
                      r"summar\w*|differ\w*|how\s+(?:do|does|did|is|are|was|were|can|could|should|would|will|has|"
                      r"have|to))\b", re.I)
IN_DEPTH_WORDS = 12
IN_DEPTH_PASSAGES = 8  # Experiment C (2026-11-28): deeper evidence helped only in-depth questions


UNALIGNED_SERIES = ("The chart's text lists its values apart from its labels, so I can't verify which value belongs "
                    "to which label. Visual answers can read the chart itself.")


def in_depth(question):
    """Judged on the current question: a follow-up's query also carries the prior question (agent.routed_turn)."""
    current = question.rpartition("Current question:")[2]
    return bool(IN_DEPTH.search(current)) or len(current.split()) >= IN_DEPTH_WORDS


AGREEMENT = re.compile(r"\b(?:do|did)\s+(?:the|these|both)\s+(?:documents|sources|reports|files)\s+"
                       r"(?:agree|disagree|contradict)\b|\b(?:conflicts?|contradictions?)\s+(?:between|across)\b", re.I)
CHART_RANGE = re.compile(r"\bfrom\s+(?:FY\s*)?((?:19|20)\d{2})\s+(?:to|through)\s+(?:FY\s*)?((?:19|20)\d{2})\b", re.I)


def compare_passages(db, evidence):
    """Try one cross-file lookup using shared named entries from the leading passage."""
    if not evidence:
        return evidence
    lead = evidence[0]
    # Named entries followed by a parenthetical qualifier are often retained across versions,
    # even when the surrounding terminology has changed.
    names = list(dict.fromkeys(re.findall(r"\b([A-Z][a-zA-Z]{3,})\s*\(", lead["text"])))[:4]
    if len(names) < 2:
        return evidence
    match = " OR ".join(f'("{a}" AND "{b}")' for a, b in combinations(names, 2))
    other = db.execute("SELECT * FROM evidence WHERE evidence MATCH ? AND path != ? "
                       "ORDER BY bm25(evidence), rowid LIMIT 1", (match, lead["path"])).fetchone()
    if other is None:
        return evidence
    row = excerpt(dict(other))
    return [lead, row, *(item for item in evidence[1:] if item["id"] != row["id"])][:max(2, len(evidence))]


def chart_years(question):
    if not re.search(r"\b(?:chart|plot|graph)\b", question, re.I) or not (
            EACH_YEAR.search(question) or re.search(r"\b(?:chang\w*|trend|evolv\w*)\b", question, re.I)):
        return ()
    match = CHART_RANGE.search(question)
    if match:
        first, last = map(int, match.groups())
        if 0 < last - first < 25:
            return tuple(range(first, last + 1))
    return ()


def written(question, evidence, *, compare_sources=False):
    """A verified written answer over the retrieved passages, with each quote cited by file and locator. In-depth
    questions get cited sentences (cited.answer: each sentence checked on its own citations, a short spoken lead);
    agreement questions keep grounded's attributed two-source comparison."""
    from . import cited as cited_answers, grounded, structured_calc  # grounded -> agent_loop -> agent imports this module

    rows = {row["id"]: row for row in evidence}
    passages = [{"id": row["id"], "text": row["text"], "document": row["path"], "label": f"{Path(row['path']).name}, {row['locator']}"}
                for row in evidence]
    result = (grounded.answer(question, grounded.Evidence(passages), style="complete", compare_sources=True)
              if compare_sources else
              cited_answers.calculated_answer(question, grounded.Evidence(passages)) if structured_calc.enabled(question)
              else cited_answers.answer(question, grounded.Evidence(passages)))
    usage = {"calls": result["usage"]}
    if result["status"] != "answered":
        return abstain(result["reason"] or "insufficient_evidence") | ({"answer": UNALIGNED_SERIES} if result[
            "reason"] == "unaligned_series" else {}) | {
            "usage": usage, "model_requests": result["model_requests"], "rejections": result.get("rejections")}
    cited = [source for source in result["sources"] if source["evidence_kind"] == "text"]
    if any(not source_current(rows[source["id"]]) for source in cited):
        return abstain("source_changed_reingest") | {"usage": usage}
    return {"status": "answered", "answer": result["answer"], "answer_kind": "written",
            **({"spoken_answer": result["spoken_answer"]} if result.get("spoken_answer") else {}),
            "sources": [{"id": source["id"], "path": rows[source["id"]]["path"],
                         "locator": rows[source["id"]]["locator"], "quote": source["quote"]} for source in cited],
            "usage": usage, "model_requests": result["model_requests"]}


NUMERIC_QUESTION = re.compile(r"\b(?:how (?:many|much)|what (?:number|value|level|share|percent(?:age)?|total|count)|"
                              r"which (?:number|value))\b", re.I)


def raster_ocr(row):
    """OCR of a picture: a standalone photo or scan, or a titled slide whose content is one raster picture."""
    return visual.is_photo(row) or (Path(row["path"]).suffix.lower() == ".pptx" and visual.title_raster_slide(row))


def label_provenance(result, evidence):
    """Text answers from photos and scans are OCR: say so, so they are never mistaken for a visual reading."""
    photos = {row["id"] for row in evidence if visual.is_photo(row)}
    for source in result.get("sources") or []:
        if source.get("id") in photos and "evidence_kind" not in source:
            source["evidence_kind"] = "ocr"
    return result


def followup_evidence(db, question, previous_quote, limit=6):
    """Recover a unique cited original from a verbatim prior answer before looking for the new fact there."""
    quote = previous_quote.strip()
    if "\n" in quote or not 20 <= len(quote) <= 350:
        return []
    tokens = question_tokens(question)
    if not tokens:
        return []
    phrase = '"' + quote.replace('"', '""') + '"'
    originals = db.execute(
        "SELECT path, digest FROM evidence WHERE evidence MATCH ? AND instr(text, ?) > 0 "
        "GROUP BY path, digest LIMIT 2", (phrase, quote)).fetchall()
    if len(originals) != 1:
        return []
    path, digest = originals[0]
    db.row_factory = sqlite3.Row
    return [row for row, _ in lexical_scored(db, tokens, limit, path=path) if row["digest"] == digest]


def ask(db, question, bge_model=None, *, visual_hints=True, visual_answers=False, scoped_evidence=(), pages=()):
    started = perf_counter()
    agreement = bool(AGREEMENT.search(question.rpartition("Current question:")[2]))
    visual_question, deep = bool(VISUAL_QUESTION.search(question)), agreement or in_depth(question)
    targeted = None
    if visual_answers and not agreement and (visual_question or visual.EXPLICIT_POSITION.search(question)):
        try:
            targeted = visual.named_pages(db, question)
        except (OSError, visual.SourceChanged):
            return abstain("source_changed_reingest") | {"timings": {
                "retrieval_ms": round((perf_counter() - started) * 1_000, 3), "model_ms": None,
                "answer_ms": round((perf_counter() - started) * 1_000, 3)}}
    if pages and visual_answers:
        targeted = list(pages)  # the caller already resolved which original pages must be read
    if scoped_evidence:
        evidence, index, visual_rows = scoped_evidence, None, []
    elif targeted is None:
        evidence, index, visual_rows = retrieve_evidence(
            db, question, bge_model, visual_hints=visual_hints,
            visual_answers=visual_answers and visual_question and not agreement, limit=IN_DEPTH_PASSAGES if deep else 6,
            named_deck=not deep and not visual_question and bool(DECK_REFERENCE.search(question)))
    else:
        evidence, index, visual_rows = [], None, targeted
    if agreement and evidence:
        evidence = compare_passages(db, evidence)
    photos = [row for row in evidence[:3] if visual.is_photo(row)] if visual_question else []
    if visual_answers and not agreement and visual_question and targeted is None:
        # A verified cover can account for both image slots. Its text guides plate selection, not the answer.
        if cover := visual.cover_pages(db, question, evidence):
            visual_rows = cover
        elif not visual_rows:
            visual_rows = photos[:2] or visual.figure_rows(evidence[:4])
            if not photos and not any(visual.phrases(question) & visual.phrases(row["text"]) for row in visual_rows):
                try:
                    visual_rows = visual.facing_pages(db, question, evidence) or visual_rows
                except visual.SourceChanged:
                    elapsed = round((perf_counter() - started) * 1_000, 3)
                    return abstain("source_changed_reingest") | {"timings": {
                        "retrieval_ms": elapsed, "model_ms": None, "answer_ms": elapsed}}
    diagrams = (visual.diagram_rows(question, evidence[:4])
                if visual_answers and not agreement and targeted is None and not scoped_evidence else [])
    if diagrams:
        # Connectors and their directions are drawn, not written: the page's text is a bag of box labels.
        visual_rows = diagrams
    if (visual_answers and not agreement and not visual_rows and targeted is None and evidence
            and NUMERIC_QUESTION.search(question) and raster_ocr(evidence[0])):
        # Corvane 2026-12-02: a slide's raster bar chart OCRs to "60 51 50 47 40 38 ... Q1 Q2 Q3 Q4", which ties no
        # value to its quarter; text answers gave 47, 51 and an abstention for Q2. A numeric question whose best
        # evidence is OCR of a picture is read from the original pixels by the same verified visual path.
        visual_rows = [evidence[0]]
    retrieval_ms = (perf_counter() - started) * 1_000
    model_ms = pixel_prepare_ms = None
    metadata = {}
    years = chart_years(question) if visual_question else ()
    chart = visual_question and bool(years or CHART_SUBJECT.search(question))
    if visual_rows:
        render_started = perf_counter()
        try:
            native_answer = visual.dependency_answer(question, visual_rows)
            images = {} if native_answer else visual.prepare(visual_rows[:visual.MAX_ANSWER_IMAGES])
        except visual.SourceChanged:
            result = abstain("source_changed_reingest")
        else:
            pixel_prepare_ms = (perf_counter() - render_started) * 1_000
            if native_answer:
                result = native_answer
            elif images:
                related = bool((visual.EXPLICIT_RELATION_DIAGRAM.search(question)
                                and visual.RELATION_QUESTION.search(question))
                               or visual.diagram_rows(question, [row for row, _ in images.values()]))
                # An "organization chart" or "flowchart" has no data series for the chart-label check to bind.
                chart = chart and not (related and not years)
                data, model_ms = (complete_visual(question, images, years=years, chart=True) if chart else
                                  complete_visual(question, images, relations=True) if related else
                                  complete_visual(question, images))
                result = verify_visual(data, images, years=years, question=question, chart=chart)
                metadata = {field: data.get(field) for field in ("id", "model", "provider", "usage")}
            else:
                result = abstain("visual_context_unavailable")
    elif targeted is not None or chart and visual_answers and not agreement:
        result = abstain("visual_context_unavailable")
    elif not evidence:
        result = abstain("no_retrieval_matches")
    elif any(not source_current(row) for row in evidence):
        result = abstain("source_changed_reingest")
    elif deep:
        model_started = perf_counter()
        result = label_provenance(written(question, evidence, compare_sources=agreement), evidence)
        model_ms = (perf_counter() - model_started) * 1_000
    else:
        data, model_ms = complete(question, evidence)
        result = label_provenance(verify(data, evidence), evidence)
        metadata = {field: data.get(field) for field in ("id", "model", "provider", "usage")}
        if photos and result["status"] != "answered":
            result |= {"answer": PHOTO_ONLY_TEXT.format(name=Path(photos[0]["path"]).name),
                       "reason": "visual_answers_disabled"}
    if index is not None:
        result["index"] = index
        if (index.get("retrieval_query") or {}).get("usage"):
            result["retrieval_usage"] = index["retrieval_query"]["usage"]
        if (index["state"] == "indexing"
                and result.get("reason") in {"no_retrieval_matches", "insufficient_evidence"}):
            result["answer"] = (f"I could not verify an answer yet: {index['native_pending']} of "
                                f"{index['native_total']} files are still being indexed.")
        elif (index["state"] in {"enriching", "incomplete"}
                and result.get("reason") in {"no_retrieval_matches", "insufficient_evidence"}):
            result["answer"] = "I could not verify an answer from the available evidence. Index coverage is incomplete."
    result.update(metadata, timings={
        **({"pixel_prepare_ms": round(pixel_prepare_ms, 3)} if pixel_prepare_ms is not None else {}),
        "retrieval_ms": round(retrieval_ms, 3),
        "model_ms": round(model_ms, 3) if model_ms is not None else None,
        "answer_ms": round((perf_counter() - started) * 1_000, 3),
    })
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path, help="local .sqlite or .sqlite3 index")
    commands = parser.add_subparsers(dest="command", required=True)
    ingest_options = commands.add_parser("ingest")
    ingest_options.add_argument("folder", type=Path)
    ingest_options.add_argument("--progressive", action="store_true", help="publish FTS5, then resume local OCR and BGE")
    ingest_options.add_argument("--tessdata", type=Path, help="directory containing eng.traineddata")
    ingest_options.add_argument("--bge-model", type=Path, help="qualified local BGE-small ONNX directory")
    ingest_options.add_argument("--seed", type=Path, action="append",
                                help="a progressive index or knowledge package whose OCR and vectors are reused for "
                                     "identical files (repeatable)")
    package_options = commands.add_parser("package", help="export a compact knowledge package from a finished index")
    package_options.add_argument("out", type=Path, help="new .sqlite file; put it in the ZIP root as "
                                                         ".swift-index.sqlite")
    ask_options = commands.add_parser("ask")
    ask_options.add_argument("question")
    ask_options.add_argument("--bge-model", type=Path, help="use BGE when the progressive index is ready")
    ask_options.add_argument("--no-visual-hints", action="store_true", help="ignore imported visual hints")
    ask_options.add_argument("--visual-answers", action="store_true",
                             help="allow sending retrieved original page or slide pixels to the model")
    import_options = commands.add_parser("import-visual-hints", help="import local JSONL descriptions for retrieval")
    import_options.add_argument("records", type=Path)
    import_options.add_argument("--bge-model", required=True, type=Path)
    caption_options = commands.add_parser("caption", help="send selected original images to OpenRouter for retrieval hints")
    caption_options.add_argument("--bge-model", required=True, type=Path)
    caption_options.add_argument("--budget-usd", required=True, type=float)
    commands.add_parser("status", help="show progressive index coverage")
    args = parser.parse_args()
    if args.db.suffix not in {".sqlite", ".sqlite3"}:
        parser.error("--db must end in .sqlite or .sqlite3")
    try:
        if args.command == "package":
            result = progressive.export_package(args.db, args.out)
        elif args.command == "ingest":
            start = perf_counter()
            if args.progressive:
                if args.tessdata is None or args.bge_model is None:
                    ingest_options.error("--progressive requires --tessdata and --bge-model")
                result = progressive.ingest(args.db, args.folder, args.tessdata, args.bge_model, args.seed)
            else:
                if args.tessdata is not None or args.bge_model is not None:
                    ingest_options.error("--tessdata and --bge-model require --progressive")
                with closing(sqlite3.connect(args.db)) as db:
                    result = ingest(db, args.folder)
            result["ingest_ms"] = round((perf_counter() - start) * 1_000, 3)
        elif args.command == "import-visual-hints":
            result = progressive.import_visual_hints(args.db, args.records, args.bge_model)
        elif args.command == "caption":
            from .visual_captions import enrich

            result = enrich(args.db, args.bge_model, args.budget_usd)
        else:
            if not args.db.is_file():
                raise ValueError("No document index. Run ingest first.")
            with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                if args.command == "status":
                    db.row_factory = sqlite3.Row
                    with db:
                        db.execute("BEGIN")
                        result = progressive.status(db)
                else:
                    result = ask(db, args.question, args.bge_model, visual_hints=not args.no_visual_hints,
                                 visual_answers=args.visual_answers)
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as error:
        parser.exit(1, f"me4_voice: {error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
