"""Publisher-page dating, selector packet reduction and conflicting release claims (synthetic pages)."""
from datetime import date
import json
import unittest
from unittest.mock import patch

from me4_voice import research

TODAY = date(2026, 12, 4)
QUESTION = "What is the latest stable release of Quill?"
STALE = "Quill Source Releases Latest Quill Release - Quill 4.2.1 Stable Releases Quill 4.2.1 - Oct. 21, 2026"
TABLE = "Release version Release date 1. Quill 4.2.2Oct. 25, 2026DownloadRelease notes 2. Quill 4.2.1Oct. 21, 2026Download"


def page(url, text, published=None, identity="W1"):
    return {"id": identity, "url": url, "text": text, "published_date": published}


def reply(identity, quote):
    content = {"abstain": not quote, "quotes": [{"id": identity, "quote": quote}] if quote else []}
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(content)}}], "usage": {}}, 1.0


class Dating(unittest.TestCase):
    def test_article_address_dates_an_otherwise_undated_page_with_its_own_label(self):
        row, = research.dated([page("https://agency.example/blog/2026/12/01/arm-capture", "At 2:54 a.m. caught.")], TODAY)
        self.assertEqual((row["date"], row["date_basis"], row["published_date"]), ("2026-12-01", "url", None))

    def test_publisher_dates_win_and_archives_or_future_addresses_date_nothing(self):
        stated, archive, future = research.dated([
            page("https://a.example/2026/12/01/x", "text", "2026-11-02"),
            page("https://a.example/blog/2026/12/01/", "text"),
            page("https://a.example/2027/01/01/x", "text")], TODAY)
        self.assertEqual((stated["date"], stated["date_basis"]), ("2026-11-02", "published"))
        self.assertIsNone(archive["date"])
        self.assertIsNone(future["date"])

    def test_window_answer_cites_the_address_date_without_calling_it_the_event(self):
        rows = [page("https://agency.example/2026/12/01/capture", "At 2:54 a.m. the crew captured the craft.")]
        with patch.object(research, "complete", return_value=reply("W1", "At 2:54 a.m. the crew captured the craft.")):
            result, _, _ = research.select("In the past week, when was the craft captured?", rows, TODAY)
        source, = result["sources"]
        self.assertEqual((source["date_basis"], source["event_date"]), ("url", None))
        self.assertIn("do not state the day", result["answer"])

    def test_recent_address_does_not_make_an_old_event_current(self):
        quote = "On 3 March 2020 the crew captured the craft."
        rows = [page("https://agency.example/2026/12/01/recap", quote)]
        with patch.object(research, "complete", return_value=reply("W1", quote)):
            result, _, _ = research.select("In the past week, when was the craft captured?", rows, TODAY)
        self.assertEqual(result["status"], "abstained")


class Releases(unittest.TestCase):
    def rows(self, extra=""):
        return research.dated([page("https://www.quill.example/downloads/source", STALE),
                               page("https://www.quill.example/downloads", TABLE + extra, identity="W2")], TODAY)

    def test_dated_publisher_entries_only(self):
        rows = self.rows(" Quill 5.0.0a1 - Nov. 2, 2026 Quill 4.3.0 - Oct. 1, 2027 Quill 6.0.0 documentation")
        rows += [page("https://forum.example/t/1", "Quill 9.9.9 - Nov. 1, 2026", identity="W3")]
        self.assertEqual(research.listed_release(QUESTION, rows, TODAY, "Quill")[0], (4, 2, 2))
        self.assertIsNone(research.listed_release("What is the latest Quill 3 release?", rows, TODAY, "Quill"))

    def test_older_quote_is_asked_again_and_the_newer_one_accepted(self):
        replies = [reply("W1", "Latest Quill Release - Quill 4.2.1"), reply("W2", "Quill 4.2.2 Oct. 25, 2026")]
        with patch.object(research, "complete", side_effect=replies) as model:
            result, _, _ = research.select(QUESTION, self.rows(), TODAY)
        self.assertEqual(result["sources"][0]["quote"], "Quill 4.2.2 Oct. 25, 2026")
        self.assertEqual(model.call_count, 2)

    def test_persisting_conflict_abstains(self):
        stale = reply("W1", "Latest Quill Release - Quill 4.2.1")
        with patch.object(research, "complete", side_effect=[stale, stale]):
            result, _, _ = research.select(QUESTION, self.rows(), TODAY)
        self.assertEqual(result["reason"], "conflicting_release_claims")


class Publisher(unittest.TestCase):
    def run_research(self, domain, packets):
        proposal = ({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
            {"issuer": "Quill", "domain": domain})}}], "usage": {}}, 1.0)
        searched = []

        def gather(query, domains=(), **plan):
            searched.append(tuple(domains))
            return {"evidence": packets[min(len(searched), len(packets)) - 1], "search_ms": 1.0, "usage": {"credits": 1}}

        def model(prompt, rows):
            return reply(rows[0]["id"], rows[0]["text"])

        with patch.object(research.openrouter, "request_completion", return_value=proposal), \
                patch.object(research, "gather", side_effect=gather), patch.object(research, "complete", side_effect=model):
            return research.research(QUESTION, today=TODAY), searched

    def test_publisher_domain_is_searched_first(self):
        result, searched = self.run_research("quill.example", [[page(
            "https://www.quill.example/downloads", "Quill 4.2.2 - Oct. 25, 2026")]])
        self.assertEqual(searched, [("quill.example",)])
        self.assertNotIn("publisher_confirmed", result)

    def test_unrelated_proposal_is_not_searched_and_third_party_answer_says_so(self):
        result, searched = self.run_research("mirror.example", [[page(
            "https://blog.example/quill", "Quill 4.2.2 - Oct. 25, 2026")]])
        self.assertEqual(searched[0], ())
        self.assertFalse(result["publisher_confirmed"])
        self.assertIn("couldn't confirm", result["answer"])


class Packet(unittest.TestCase):
    def test_long_pages_keep_original_relevant_passages_and_abstention_sees_full_text(self):
        filler = "unrelated navigation words " * 700
        needle = "The heron gauge uses a beryl lens."
        rows = [page(f"https://s{n}.example/p", filler + (needle + " " if n == 0 else "") + filler[:2000], identity=f"W{n}")
                for n in range(4)]
        small = research.reduced("Which lens does the heron gauge use?", rows)
        self.assertLessEqual(sum(len(r["text"]) for r in small), research.SELECTOR_BUDGET + 200)
        self.assertIn(needle, small[0]["text"])
        for part in small[0]["text"].split(research.OMITTED):
            self.assertIn(part, rows[0]["text"])
        sizes = []

        def model(prompt, evidence):
            sizes.append(sum(len(r["text"]) for r in evidence))
            return reply("W0", "") if len(sizes) == 1 else reply("W0", needle)

        with patch.object(research, "complete", side_effect=model):
            result, _, _ = research.select("Which lens does the heron gauge use?", rows, TODAY)
        self.assertEqual(result["status"], "answered")
        self.assertEqual(sizes[1], sum(len(r["text"]) for r in rows))


if __name__ == "__main__":
    unittest.main()
