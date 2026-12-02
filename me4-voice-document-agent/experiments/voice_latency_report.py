"""Class latency table from Swift's voice log (read-only; no provider calls).

usage: voice_latency_report.py VOICE_LOG [--since EPOCH] [--script PHRASES.txt] [--out report.json]

The machine exercise asks for one clock (the Pi's monotonic clock), mean and p95 per metric over N phrases x M runs,
and a JSON log per run. Swift's voice log already records each stage on the Pi:

  E2E (end of speech -> first audio sent to the speaker)  first_audio_sent_ms   (clock starts at the turn endpoint)
  ASR final (end of speech -> transcript)                  stt_finalize_ms
  Answer ready (transcript -> full answer, all routes)     qa_ms                (LLM TTFT is not logged per turn)
  TTS TTFB (text -> first audio chunk)                     tts_provider_first_byte_ms
  Barge-in (speech onset -> playback stopped)              speaker_stop_ms      (barge-in records)

WER is computed when --script gives the expected phrases, one per line, in spoken order; each transcript is
matched to the closest scripted phrase.
"""
import argparse
import json
import math
import re
import statistics
from pathlib import Path

METRICS = {"e2e_ms": "first_audio_sent_ms", "asr_final_ms": "stt_finalize_ms", "answer_ready_ms": "qa_ms",
           "tts_ttfb_ms": "tts_provider_first_byte_ms"}


def summary(values):
    if not values:
        return None
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1)]
    return {"n": len(values), "mean": round(statistics.fmean(values)), "p95": round(p95)}


def words(text):
    return re.findall(r"[a-z0-9']+", text.casefold())


def edits(ref, hyp):
    row = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, row[0] = row[0], i
        for j, h in enumerate(hyp, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (r != h))
    return row[-1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("log")
    parser.add_argument("--since", type=float, default=0.0)
    parser.add_argument("--script")
    parser.add_argument("--out")
    args = parser.parse_args()
    rows = [json.loads(line) for line in Path(args.log).read_text().splitlines() if line.strip()]
    rows = [row for row in rows if float(row.get("at") or 0) >= args.since]
    turns = [row for row in rows if row.get("timings") and row.get("transcript")]
    report = {"turns": len(turns), "overall": {}, "by_route": {}}
    for name, key in METRICS.items():
        report["overall"][name] = summary([row["timings"][key] for row in turns if row["timings"].get(key) is not None])
    for route in sorted({(row.get("result") or {}).get("route") or "none" for row in turns}):
        chosen = [row for row in turns if ((row.get("result") or {}).get("route") or "none") == route]
        report["by_route"][route] = summary([row["timings"]["first_audio_sent_ms"] for row in chosen
                                             if row["timings"].get("first_audio_sent_ms") is not None])
    report["overall"]["barge_in_ms"] = summary([row["speaker_stop_ms"] for row in rows
                                                if row.get("speaker_stop_ms") is not None])
    if args.script:
        phrases = [words(line) for line in Path(args.script).read_text().splitlines() if line.strip()]
        errors = total = 0
        for row in turns:
            hyp = words(row["transcript"])
            ref = min(phrases, key=lambda phrase: edits(phrase, hyp) / max(1, len(phrase)))
            errors, total = errors + edits(ref, hyp), total + len(ref)
        report["overall"]["wer"] = round(errors / total, 4) if total else None
    text = json.dumps(report, indent=1)
    if args.out:
        Path(args.out).write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
