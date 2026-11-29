"""Offline evidence-selection study (no model calls): which pages reach the e2e answer call under different selection
rules, measured against every question's gold pages, after page_evidence's per-page and total character budget.

usage: evidence_selection.py rank PACK_DIR STATE BGE OUT_JSON      # cache Swift's top-30 pages per question
       evidence_selection.py score PACK_DIR RANKED_JSON [PACK_DIR RANKED_JSON ...]
Page ids follow the benchmark spec (<doc_id>__p<n>), so a page's document and its neighbours are known.
"""
import json
import re
import statistics
import sys
from pathlib import Path

PAGE_CHARS, CONTEXT_CHARS = 8_000, 24_000
PAGE_ID = re.compile(r"^(?P<doc>.+)__p(?P<n>\d+)$")


def doc_of(page):
    m = PAGE_ID.match(page)
    return m["doc"] if m else page


def neighbour(page, step):
    m = PAGE_ID.match(page)
    return f"{m['doc']}__p{int(m['n']) + step}" if m else None


def budgeted(pages, texts):
    """The pages page_evidence would actually send: each cut to PAGE_CHARS, stopping when CONTEXT_CHARS is spent."""
    out, budget = [], CONTEXT_CHARS
    for page in pages:
        text = texts.get(page, "").strip()[:min(PAGE_CHARS, budget)]
        if text:
            out.append((page, len(text)))
            budget -= len(text)
        if budget <= 0:
            break
    return out


def words(text):
    return set(re.findall(r"[^\W_]+", text.casefold()))


def dedupe(ranked, texts, k, threshold=0.8):
    chosen, sets = [], []
    for page in ranked:
        w = words(texts.get(page, ""))
        if w and any(len(w & s) / len(w | s) >= threshold for s in sets):
            continue
        chosen.append(page)
        sets.append(w)
        if len(chosen) == k:
            break
    return chosen


def with_neighbours(ranked, texts, k, heads=1, keep=None):
    """The top `keep` ranked pages, then the +-1 neighbours of the top `heads` pages, then the rest of the ranking."""
    keep = k if keep is None else keep
    chosen = list(ranked[:keep])
    for page in ranked[:heads]:
        for step in (1, -1):
            n = neighbour(page, step)
            if n and n in texts and n not in chosen:
                chosen.append(n)
    chosen += [p for p in ranked if p not in chosen]
    return chosen[:max(k, len(ranked[:keep]) + 2 * heads)]


def doc_focus(ranked, k, depth=20, rrf=60):
    """Re-order the top `depth` pages by their own RRF score plus their document's summed RRF score."""
    top = ranked[:depth]
    page_score = {p: 1 / (rrf + i) for i, p in enumerate(top, 1)}
    doc_score = {}
    for p, s in page_score.items():
        doc_score[doc_of(p)] = doc_score.get(doc_of(p), 0) + s
    return sorted(top, key=lambda p: -(page_score[p] + doc_score[doc_of(p)]))[:k]


def same_doc_first(ranked, k, depth=20):
    """Keep rank 1; fill with the top document's other ranked pages before other documents (stable within groups)."""
    head = doc_of(ranked[0]) if ranked else None
    top = ranked[:depth]
    return ([p for p in top if doc_of(p) == head] + [p for p in top if doc_of(p) != head])[:k]


def strategies(ranked, texts):
    return {
        "top3": ranked[:3], "top5 (current)": ranked[:5], "top6": ranked[:6], "top8": ranked[:8],
        "top5 dedupe": dedupe(ranked, texts, 5),
        "top5 + nbrs(top1)": with_neighbours(ranked, texts, 7, heads=1, keep=5),
        "top3 + nbrs(top1)": with_neighbours(ranked, texts, 5, heads=1, keep=3),
        "top4 + nbrs(top1)": with_neighbours(ranked, texts, 6, heads=1, keep=4),
        "top5 + nbrs(top2)": with_neighbours(ranked, texts, 9, heads=2, keep=5),
        "doc-focus5": doc_focus(ranked, 5), "doc-focus8": doc_focus(ranked, 8),
        "same-doc-first5": same_doc_first(ranked, 5),
        "top8 adaptive (budget)": ranked[:8],
    }


def rank(pack, state, bge, out):
    from me4_voice import bench_adapter
    entry = bench_adapter.Collections(state, None, bge).get(pack.name)
    questions = [json.loads(line) for line in (pack / "questions.jsonl").open()]
    out.write_text(json.dumps({q["qid"]: bench_adapter.ranked_pages(entry, q["question"], bge, 30) for q in questions}))


def score(pairs):
    report = {}
    for pack, ranked_path in pairs:
        ranked = json.loads(Path(ranked_path).read_text())
        texts = {p.stem: p.read_text(errors="replace") for p in (pack / "pages").glob("*.md")}
        questions = [json.loads(line) for line in (pack / "questions.jsonl").open()]
        stats = {}
        for q in questions:
            gold = set(q["gold_pages"])
            if not gold:
                continue
            for name, pages in strategies(ranked[q["qid"]], texts).items():
                sent = budgeted(pages, texts)
                got = gold & {p for p, _ in sent}
                s = stats.setdefault(name, {"any": [], "all": [], "frac": [], "pages": [], "chars": [],
                                            "multi_all": [], "multi_frac": []})
                s["any"].append(bool(got))
                s["all"].append(got == gold)
                s["frac"].append(len(got) / len(gold))
                s["pages"].append(len(sent))
                s["chars"].append(sum(c for _, c in sent))
                if len(gold) > 1:
                    s["multi_all"].append(got == gold)
                    s["multi_frac"].append(len(got) / len(gold))
        n = len(next(iter(stats.values()))["any"])
        m = len(next(iter(stats.values()))["multi_all"])
        print(f"\n{pack.name}: {n} questions ({m} with 2+ gold pages)")
        print(f"{'strategy':<24}{'any':>7}{'all':>7}{'gold%':>7}{'multi all':>10}{'multi gold%':>12}{'pages':>7}{'chars':>8}")
        for name, s in stats.items():
            row = {k: round(100 * statistics.mean(v), 1) for k, v in s.items() if k not in ("pages", "chars")}
            row |= {"pages": round(statistics.mean(s["pages"]), 2), "chars": round(statistics.mean(s["chars"]))}
            report.setdefault(pack.name, {})[name] = row
            print(f"{name:<24}{row['any']:>7}{row['all']:>7}{row['frac']:>7}{row['multi_all']:>10}"
                  f"{row['multi_frac']:>12}{row['pages']:>7}{row['chars']:>8}")
    return report


if __name__ == "__main__":
    if sys.argv[1] == "rank":
        rank(*(Path(a) for a in sys.argv[2:6]))
    else:
        args = sys.argv[2:]
        out = None
        if "--out" in args:
            out = Path(args[args.index("--out") + 1])
            args = args[:args.index("--out")]
        result = score([(Path(args[i]), args[i + 1]) for i in range(0, len(args), 2)])
        if out:
            out.write_text(json.dumps(result, indent=1))
