"""Headless model comparison: run Swift's own answer path (router, retrieval, table planner, grounded answer and
verification) on a fixed question set with one chat model, and write one JSON line per question.

    # OpenRouter (the production default, e.g. google/gemini-3.1-flash-lite)
    python experiments/model_eval/model_eval.py --db index.sqlite --bge BGE_DIR --originals DOCS_DIR \\
        --label gemini --key-file ~/.config/swift/openrouter.env --out gemini.jsonl
    # An OpenAI-compatible server such as vLLM (Qwen/Qwen3.8-27B, openai/gpt-oss-120b)
    python experiments/model_eval/model_eval.py ... --label qwen --base http://127.0.0.1:8000/v1 \\
        --model Qwen/Qwen3.8-27B --key-file ~/.config/swift/hpc-vllm.env --out qwen.jsonl
    python experiments/model_eval/model_eval.py --summary gemini.jsonl qwen.jsonl gptoss.jsonl

--base keeps Swift's transport rule: https, or plain http only on loopback (open an SSH tunnel to the vLLM node, e.g.
`ssh -N -L 8000:NODE:8000 localhost`). The key file holds one KEY=value line (VLLM_API_KEY, ME4_OPENROUTER_API_KEY or
OPENROUTER_API_KEY); the key is put into this process only and never printed. --originals is the folder holding the
indexed originals: their paths in a temporary copy of the index are rewritten to it, because Swift re-verifies each
original's SHA-256 before citing it. Correctness is a plain check that every expected term appears in an answered
reply (or, for a null expectation, that Swift did not state a value); read the answers before drawing conclusions.
Web research is off: every question here is about the indexed documents.
"""
import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def key_from(path):
    path = Path(path).expanduser()
    if path.stat().st_mode & 0o077:
        raise SystemExit(f"{path} must be private (chmod 600)")
    for line in path.read_text().splitlines():
        name, _, value = line.strip().partition("=")
        if name in {"VLLM_API_KEY", "ME4_OPENROUTER_API_KEY", "OPENROUTER_API_KEY"} and value:
            return value.strip().strip("\"'")
    raise SystemExit(f"no key line in {path}")


def relocated(db, originals, workdir):
    """A copy of the index whose original paths point into `originals` (same relative layout)."""
    copy = Path(workdir) / "index.sqlite"
    shutil.copyfile(db, copy)
    with sqlite3.connect(copy) as conn:
        paths = [row[0] for row in conn.execute("select distinct path from evidence")]
        old = os.path.commonpath(paths) if len(paths) > 1 else str(Path(paths[0]).parent)
        new = str(Path(originals).resolve(strict=True))
        for (table,) in conn.execute("select name from sqlite_master where type = 'table'").fetchall():
            if "path" in {row[1] for row in conn.execute(f"pragma table_info('{table}')")}:
                conn.execute(f"update '{table}' set path = ? || substr(path, ?) where path like ? || '%'",
                             (new, len(old) + 1, old))
    return copy


def usage_of(value, key):
    if isinstance(value, dict):
        own = value.get(key) if isinstance(value.get(key), (int, float)) else 0
        return own + sum(usage_of(v, key) for k, v in value.items() if k not in (key, "cost_details"))
    return sum(usage_of(v, key) for v in value) if isinstance(value, list) else 0


def correct(result, expect):
    answer = (result.get("answer") or "").casefold()
    if expect is None:  # an absent value or false premise: abstaining or saying there is none is right
        return result.get("status") != "answered" or any(
            w in answer for w in ("no budget", "not approved", "none", "no ", "not "))
    return result.get("status") == "answered" and all(term.casefold() in answer for term in expect)


def evaluate(args):
    os.environ.pop("ME4_OPENROUTER_BASE", None)
    os.environ.pop("ME4_EXPERIMENTAL_MODEL", None)
    if args.base:
        os.environ["ME4_OPENROUTER_BASE"] = args.base.rstrip("/")
        os.environ["ME4_EXPERIMENTAL_MODEL"] = args.model or sys.exit("--model is required with --base")
    if args.key_file:
        os.environ["ME4_OPENROUTER_API_KEY"] = key_from(args.key_file)
    from me4_voice import agent, openrouter  # after the environment is set

    questions = [json.loads(line) for line in (Path(args.questions)).read_text().splitlines() if line.strip()]
    model = args.model or openrouter.MODEL
    with tempfile.TemporaryDirectory() as workdir, Path(args.out).open("a") as out:
        db = relocated(args.db, args.originals, workdir)
        for item in questions[:args.limit]:
            started = time.perf_counter()
            try:
                result = agent.turn(db, item["question"], Path(args.bge), web=False)
            except Exception as error:  # one failed question is recorded, never the end of the run
                result = {"status": "error", "reason": f"{type(error).__name__}: {str(error)[:200]}"}
            row = {"label": args.label, "model": model, "id": item["id"], "kind": item["kind"],
                   "correct": correct(result, item.get("expect")), "route": result.get("route"),
                   "status": result.get("status"), "reason": result.get("reason"),
                   "seconds": round(time.perf_counter() - started, 2),
                   "prompt_tokens": usage_of([result.get("usage"), result.get("routing_usage")], "prompt_tokens"),
                   "completion_tokens": usage_of([result.get("usage"), result.get("routing_usage")], "completion_tokens"),
                   "cost_usd": round(usage_of([result.get("usage"), result.get("routing_usage")], "cost"), 6),
                   "answer": result.get("answer"), "question": item["question"], "expect": item.get("expect")}
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()
            print(f"{row['label']:>10} {row['id']:<4} {'ok ' if row['correct'] else 'BAD'} {row['status']:<10} "
                  f"{row['seconds']:>6.2f}s  {(row['answer'] or row['reason'] or '')[:90]}", flush=True)


def summary(paths):
    rows = [json.loads(line) for path in paths for line in Path(path).read_text().splitlines() if line.strip()]
    print(f"{'label':>10} {'correct':>8} {'median s':>9} {'p90 s':>7} {'errors':>7} {'cost $':>8}")
    for label in dict.fromkeys(row["label"] for row in rows):
        mine = [row for row in rows if row["label"] == label]
        seconds = sorted(row["seconds"] for row in mine)
        print(f"{label:>10} {sum(r['correct'] for r in mine):>4}/{len(mine):<3} {seconds[len(seconds) // 2]:>9.2f} "
              f"{seconds[min(len(seconds) - 1, int(0.9 * len(seconds)))]:>7.2f} "
              f"{sum(r['status'] == 'error' for r in mine):>7} {sum(r['cost_usd'] for r in mine):>8.4f}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--summary", nargs="+", metavar="JSONL", help="compare finished runs and exit")
    parser.add_argument("--db"), parser.add_argument("--bge"), parser.add_argument("--originals")
    parser.add_argument("--questions", default=str(HERE / "questions.jsonl"))
    parser.add_argument("--label"), parser.add_argument("--out")
    parser.add_argument("--base", help="OpenAI-compatible base URL ending in /v1 (https, or http on loopback)")
    parser.add_argument("--model", help="model id served at --base")
    parser.add_argument("--key-file", help="private file with one KEY=value line")
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()
    if args.summary:
        return summary(args.summary)
    missing = [name for name in ("db", "bge", "originals", "label", "out") if not getattr(args, name)]
    if missing:
        parser.error("missing --" + ", --".join(missing))
    evaluate(args)


if __name__ == "__main__":
    main()
