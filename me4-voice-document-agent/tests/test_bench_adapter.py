"""Class RAG benchmark adapter contract (me4-rag-bench docs/ADAPTER.md), offline: model calls are doubles."""

from contextlib import closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
from http.server import ThreadingHTTPServer
import unittest
from unittest.mock import patch

from me4_voice import agent_loop, bench_adapter, grounded, openrouter, progressive, research

PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


def completion(payload):
    return ({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(payload)}}],
             "usage": {"prompt_tokens": 100, "completion_tokens": 10, "cost": 0.0001}}, 5.0)


def reply(answer="", quotes=(), images=(), calculation="", abstain=False, invalid_premise=False):
    return {"abstain": abstain, "invalid_premise": invalid_premise,
            "quotes": [{"id": i, "quote": q} for i, q in quotes], "images": list(images),
            "calculation": calculation, "answer": answer}


def cited_reply(text, unit="1.1"):
    """A plain-text cited document answer (cited.py), as the gold and e2e modes now request."""
    return completion_text(f"{text} [{unit}].")


def completion_text(content):
    return ({"choices": [{"finish_reason": "stop", "message": {"content": content}}],
             "usage": {"prompt_tokens": 100, "completion_tokens": 10, "cost": 0.0001}}, 5.0)


class GroundedCheckTest(unittest.TestCase):
    evidence = grounded.Evidence([
        {"id": "doc__p2", "text": "Finances. The harbor earned 12 million credits and spent 9 million credits."},
        {"id": "doc__p4", "text": "| Dock | Ships |\n| A | 40 |\n| C | 60 |"}],
        {"image:doc__p4": ({"label": "page"}, PNG)})

    def run_reply(self, *replies, premise=False):
        calls = iter(replies)
        with patch.object(openrouter, "request_completion", side_effect=lambda *a, **k: completion(next(calls))):
            return grounded.answer("What was the harbor's profit?", self.evidence, premise=premise)

    def test_short_paraphrase_with_verbatim_quote_and_checked_calculation(self):
        result = self.run_reply(reply("3 million credits", [("doc__p2", "earned 12 million credits and spent 9 "
                                                             "million credits")], calculation="12 - 9"))
        self.assertEqual((result["status"], result["answer"]), ("answered", "3 million credits"))
        self.assertEqual(result["sources"][0]["id"], "doc__p2")

    def test_an_accounting_negative_in_parentheses_supports_its_negative_but_not_a_made_up_sign(self):
        evidence = grounded.Evidence([{"id": "bank__p112", "text": "| Derivative assets (CVA) | 31 | $ 159 |\n"
                                                                    "| Derivative liabilities (DVA) | (27) | (207) |\n"
                                                                    "| Funding (FVA) | 21 | 33 |"}], {})
        def run(*replies):
            calls = iter(replies)
            with patch.object(openrouter, "request_completion", side_effect=lambda *a, **k: completion(next(calls))):
                return grounded.answer("Net valuation adjustment?", evidence)
        net = reply("a $4 million gain", [("bank__p112", "Derivative assets (CVA) | 31"),
                                           ("bank__p112", "Derivative liabilities (DVA) | (27)")], calculation="31 + (-27)")
        self.assertEqual((run(net)["status"], run(net)["answer"]), ("answered", "a $4 million gain"))
        made_up = reply("a $10 million gain", [("bank__p112", "Derivative assets (CVA) | 31"),
                                               ("bank__p112", "Funding (FVA) | 21 | 33")], calculation="31 + (-21)")
        self.assertEqual(run(made_up, made_up)["reason"], "unsupported_calculation", "21 is never shown negative")

    def test_unsupported_figure_is_corrected_once_then_abstains(self):
        bad = reply("4 million credits", [("doc__p2", "earned 12 million credits")])
        result = self.run_reply(bad, bad)
        self.assertEqual((result["status"], result["answer"], result["reason"]),
                         ("abstained", "I don't know", "unsupported_figure"))
        self.assertEqual(result["model_requests"], 2)

    def test_fabricated_quote_and_unknown_ids_are_refused(self):
        for bad, reason in ((reply("12", [("doc__p2", "earned 12 billion")]), "unsupported_quote"),
                            (reply("12", [("other", "earned 12 million")]), "unknown_evidence_id"),
                            (reply("60", images=["image:other"]), "unknown_visual_evidence_id"),
                            (reply("60"), "unsupported_answer")):
            self.assertEqual(self.run_reply(bad, bad)["reason"], reason)

    def test_small_numbers_are_not_free_answer_figures(self):
        bad = reply("4 million credits", [("doc__p2", "earned 12 million credits")])
        self.assertEqual(self.run_reply(bad, bad)["reason"], "unsupported_figure")
        half = reply("6 million credits", [("doc__p2", "earned 12 million credits")], calculation="12 / 2")
        self.assertEqual(self.run_reply(half)["answer"], "6 million credits")  # a unit factor as an operand

    def test_table_row_quotes_match_without_cell_pipes_but_words_must_match(self):
        result = self.run_reply(reply("Dock C, 60 ships", [("doc__p4", "C 60")]))
        self.assertEqual(result["status"], "answered")  # the table row "| C | 60 |" without its pipes
        bad = reply("Dock C, 61 ships", [("doc__p4", "C 61")])
        result = self.run_reply(bad, bad)
        self.assertEqual(result["reason"], "unsupported_quote")
        self.assertEqual(result["rejections"][0], {"reason": "unsupported_quote", "id": "doc__p4", "quote": "C 61"})
        evidence = grounded.Evidence([{"id": "p", "text": "The firm\u2019s **net income** rose \u2014 sharply."}])
        verdict, _, _ = grounded.check(reply("rose", [("p", "The firm's net income rose - sharply.")]), evidence, "q")
        self.assertEqual(verdict["status"], "answered")  # typographic quotes, dashes and emphasis made plain

    def test_sentence_punctuation_is_ignored_but_figures_are_not(self):
        evidence = grounded.Evidence([{"id": "p", "text": "Risks include sanctions. acts of terrorism and 4,104.9 shares."}])
        for quote, ok in (("Risks include sanctions, acts of terrorism", True), ("4,104.9 shares", True),
                          ("4,104 9 shares", False), ("Risks include... terrorism", True)):
            verdict, reason, _ = grounded.check(reply("x", [("p", quote)]), evidence, "q")
            self.assertEqual(verdict is not None, ok, quote)

    def test_elided_quotes_stay_on_one_row_or_line_and_never_skip_a_negation(self):
        evidence = grounded.Evidence([{"id": "t", "text": (
            "| Period | Shares | Price | Value | Left |\n| Third quarter | 30,343,933 | 209.61 | 6,361 | 23,639 |\n"
            "| October | 6,173,254 | 218.00 | 1,345 | 22,294 |\n\nRevenue did not increase in 2024 because fees fell.\n"
            "Widening regional conflicts resulting in the involvement of neighboring countries could result in "
            "additional economic disruptions.")}])
        for quote, ok in (("Third quarter ... 6,361", True),  # a row label and a cell from the same row
                          ("Third quarter \u2026 6,361 ... 23,639", True),
                          ("Third quarter ... 1,345", False),  # a cell from the next row
                          ("Third quarter 6,361", False),  # skipped cells must be marked
                          ("6,361 ... Third quarter", False),  # pieces in source order only
                          ("Revenue did ... increase in 2024", False),  # the skip hides "not"
                          ("Revenue did not increase ... because fees fell", True),
                          ("Widening regional conflicts... could result in additional economic disruptions", True),
                          ("Widening regional conflicts ... fees fell", False),  # pieces on different lines
                          ("... ", False), ("a ... b ... c ... d ... e", False)):
            verdict, reason, _ = grounded.check(reply("6,361", [("t", quote)]), evidence, "q")
            self.assertEqual(verdict is not None, ok, quote)
        verdict, _, _ = grounded.check(reply("6,361", [("t", "Third quarter ... 6,361")]), evidence, "q")
        self.assertEqual(verdict["sources"][0]["quote"], "Third quarter ... 6,361")
        self.assertTrue(grounded.figures_supported("6,361", verdict))
        self.assertFalse(grounded.figures_supported("30,343,933", verdict))  # only the quoted pieces support figures
        long_gap = grounded.Evidence([{"id": "g", "text": "Alpha begins " + "filler words " * 40 + "omega ends."}])
        self.assertIsNone(grounded.check(reply("x", [("g", "Alpha begins ... omega ends")]), long_gap, "q")[0])

    def test_elisions_never_skip_a_qualifier_and_figures_come_only_from_the_pieces(self):
        evidence = grounded.Evidence([{"id": "q", "text": (
            "Net revenue may rise by up to 12% in 2025 if rates fall, to approximately 61.8 billion.\n"
            "| Fourth quarter | 18,485,627 | 233.37 | 4,313 | 19,326 |")}])
        for quote, ok in (("Net revenue may rise by up to 12% in 2025", True),  # verbatim: the qualifiers stay
                          ("Net revenue ... rise by up to 12%", False),  # hides "may"
                          ("Net revenue may rise by ... 12%", False),  # hides "up to"
                          ("Net revenue may rise by up to 12% ... rates fall", False),  # hides "if"
                          ("rates fall ... 61.8 billion", False),  # hides "approximately"
                          ("Fourth quarter ... 4,313", True)):  # table cells are no qualifier
            verdict, _, _ = grounded.check(reply("x", [("q", quote)]), evidence, "q")
            self.assertEqual(verdict is not None, ok, quote)
        for pieces in (["1", "5"], ["rose 5", "1% in 2024"], ["$1", "000"], ["-", "5"], ["2023", "12-31"]):
            joined = " ... ".join(pieces)
            self.assertEqual(agent_loop.figures(joined), set().union(*map(agent_loop.figures, pieces)), joined)
        verdict, _, _ = grounded.check(reply("x", [("q", "Fourth quarter ... 4,313")]), evidence, "q")
        self.assertFalse(grounded.figures_supported("18,485,627", verdict))  # a skipped cell supports nothing

    def test_an_elision_may_cross_a_hard_wrapped_sentence_but_never_pairs_rows(self):
        evidence = grounded.Evidence([{"id": "w", "text": (
            "and there are no clinically\nmeaningful differences in safety, purity, and potency\n"
            "The product is biosimilar to a reference product;\nthe facility meets standards; and\n"
            "| Revenue 2023 | 54.1 |\n| revenue 2024 | 61.8 |\nRevenue 2023: 54.1\nRevenue 2024: 61.8")}])
        for quote, ok in (("there are no clinically ... meaningful differences in safety", True),
                          ("there are no clinically meaningful differences", True),  # a plain quote always could
                          # two items, figure-free and in order: the same support as quoting each (Round 4)
                          ("biosimilar to a reference product ... the facility meets standards", True),
                          ("Revenue 2023 ... 61.8", False)):  # neither table rows nor lines with figures merge
            verdict, _, _ = grounded.check(reply("x", [("w", quote)]), evidence, "q")
            self.assertEqual(verdict is not None, ok, quote)

    def test_whole_list_items_and_rows_may_be_joined_but_never_parts_of_them(self):
        evidence = grounded.Evidence([{"id": "s", "text": (
            "21st Century Cures Implementation\n- Real world evidence policy development\n"
            "- Patient-focused drug development\nNot funded in 2018:\n- Drug development tools program\n"
            "| Revenue 2023 | 54.1 |\n| Revenue 2024 | 61.8 |\nThe fee may rise by up to 12% if approved.")}])
        for quote, ok in (
                ("21st Century Cures Implementation ... Real world evidence policy development ... "
                 "Patient-focused drug development", True),  # whole bullets: the same as three quotes
                ("Real world evidence policy development ... Drug development tools program", True),
                ("Revenue 2023 54.1 ... Revenue 2024 61.8", True),  # whole rows keep each label with its value
                ("Revenue 2023 ... 61.8", False),  # a label and another row's value
                ("Real world evidence ... Drug development tools", False),  # parts of lines
                ("The fee ... rise by up to 12%", False),  # a skip inside one line still hides "may"
                (" ... ".join(["21st Century Cures Implementation"] * 9), False),  # at most eight lines
                # figure-free pieces may continue across lines, in order: the same support as separate quotes
                ("Real world evidence ... Patient-focused drug development", True),
                ("Patient-focused drug development ... Real world evidence", False),  # out of order
                ("Implementation ... Drug development tools program", False),  # the skip hides "Not funded"
                ("Revenue 2023 ... 61.8", False)):  # a later line's figure never joins an earlier label
            verdict, _, _ = grounded.check(reply("x", [("s", quote)]), evidence, "q")
            self.assertEqual(verdict is not None, ok, quote)

    def test_a_bound_the_evidence_puts_on_a_figure_survives_into_the_answer(self):
        quotes = ["Net revenue may rise by up to 12% in 2025", "assets of about $61.8 billion"]
        for text, dropped in (("Net revenue will rise 12% in 2025", ["12"]),  # "up to" lost
                              ("revenue may rise by as much as 12% in 2025", []),  # another bound keeps the meaning
                              ("assets of $61.8 billion", ["61.8"]),
                              ("assets of roughly $61.8 billion in 2025", [])):  # a year is not bounded
            self.assertEqual(grounded.dropped_bounds(text, quotes), dropped, text)
        self.assertEqual(grounded.dropped_bounds("rise 12%", quotes + ["Revenue rose 12% in 2024"]), [],
                         "a figure some quote states plainly may be stated plainly")

    def test_written_answers_synthesize_sources_but_every_figure_and_bound_is_checked(self):
        evidence = grounded.Evidence([
            {"id": "a", "text": "In FY 2019, CDER approved 45 NMEs, including 23 orphan drugs.\nThe fee may rise by up "
                                "to 12% next year."},
            {"id": "b", "text": "In CY 2017 so far, CDER has approved 40 NMEs, including 17 orphan drugs."}])
        quotes = [("a", "In FY 2019, CDER approved 45 NMEs, including 23 orphan drugs"),
                  ("b", "In CY 2017 so far, CDER has approved 40 NMEs, including 17 orphan drugs")]
        replies = {
            "faithful": reply("CDER approved 45 NMEs in fiscal 2019 (23 orphan) against 40 in calendar 2017 so far "
                              "(17 orphan), so the bases differ.", quotes),
            "calculated": reply("2019 had 5 more NMEs than 2017 so far.", quotes, calculation="45 - 40"),
            "invented": reply("CDER approved 45 NMEs in 2019 and 52 in 2018.", quotes),
            "unbounded": reply("The fee will rise 12%.", [("a", "The fee may rise by up to 12% next year")])}
        outcomes = {}
        for name, body in replies.items():
            completion = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(body)}}],
                          "usage": {"cost": 0.001}}
            with patch.object(grounded.openrouter, "request_completion", return_value=(completion, 5.0)) as model:
                result = grounded.answer("Compare 2017 and 2019 approvals", evidence, style="complete")
            outcomes[name] = (result["status"], result["reason"], model.call_count)
            if name == "faithful":
                self.assertIn("up to six short verbatim passages", model.call_args[0][0])
                self.assertIn("Say so when sources disagree", model.call_args[0][0])
        self.assertEqual(outcomes, {"faithful": ("answered", None, 1), "calculated": ("answered", None, 1),
                                    "invented": ("abstained", "unsupported_figure", 2),
                                    "unbounded": ("abstained", "dropped_qualifier", 2)})

    def test_a_chart_text_layer_never_lets_the_model_pair_its_labels_with_its_values(self):
        axis = "Approvals by FY Fiscal Year 2014 2015 2016 2017 2018 2019 36 32 27 25 17 10"
        self.assertEqual(grounded.unaligned_series(axis), ({"2014", "2015", "2016", "2017", "2018", "2019"},
                                                           {"36", "32", "27", "25", "17", "10"}))
        for text, paired in (("36 approvals in fiscal year 2014 and 10 in 2019", True),  # the live mistake
                             ("The chart covers fiscal years 2014 to 2019.", False),  # labels only
                             ("Values range from 10 to 36.", False)):  # values only
            self.assertEqual(grounded.paired_series(text, [axis]), paired, text)
        for quote in ("Fiscal Year 2014 Approvals 10 2015 Approvals 17 2016 Approvals 25",  # pairs stated in text
                      "Revenue 10 17 25 32 36 27", "Years 2019 2017 2018 36 32 27"):  # no evenly stepped labels
            self.assertIsNone(grounded.unaligned_series(quote), quote)
        evidence = grounded.Evidence([{"id": "c", "text": axis}])
        completion = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(reply(
            "36 approvals in fiscal year 2014 and 10 in 2019", [("c", axis)]))}}], "usage": {"cost": 0.001}}
        with patch.object(grounded.openrouter, "request_completion", return_value=(completion, 5.0)) as model:
            result = grounded.answer("How did approvals change from 2014 to 2019?", evidence, style="complete")
        self.assertEqual((result["status"], result["reason"], model.call_count), ("abstained", "unaligned_series", 2))
        self.assertIn("never pair them", model.call_args[0][0])

    def test_a_footnote_number_glued_to_a_word_neither_blocks_a_quote_nor_supports_a_figure(self):
        text = ("PES have a role in smoothing the transition, sup- porting jobseekers and to mitigate any transition "
                "effects12 Several have introduced steps. GDP grew 3% in 2023.")
        self.assertIsNotNone(grounded.quoted("to mitigate any transition effects", text))  # hr-24, 2026-12-02
        self.assertIsNotNone(grounded.quoted("transition effects12 Several have introduced", text))  # as printed
        self.assertIsNotNone(grounded.quoted("transition effects Several have introduced", text))
        for wrong in ("to mitigate any transition effect", "transition effects 12 Several", "effects1 Several"):
            self.assertIsNone(grounded.quoted(wrong, text), wrong)
        evidence = grounded.Evidence([{"id": "p", "text": text}])
        verdict, reason, _ = grounded.check(reply("12 effects", [("p", "mitigate any transition effects")]),
                                            evidence, "q")
        self.assertFalse(grounded.figures_supported("12 effects", verdict))  # the dropped marker supports nothing

    def test_a_calculation_may_state_its_result_or_none_but_the_result_is_never_trusted(self):
        quoted = [("doc__p2", "earned 12 million credits and spent 9 million credits")]
        for calculation, answer, expected in (("12 - 9 = 3", "3 million credits", ("answered", None)),  # hr-173
                                              ("N/A", "12 million credits", ("answered", None)),
                                              ("None", "12 million credits", ("answered", None)),
                                              ("12 - 9 = 4", "4 million credits", ("abstained", "invalid_calculation")),
                                              ("12 - 9 = 3", "4 million credits", ("abstained", "unsupported_figure")),
                                              ("13 - 9 = 4", "4 million credits", ("abstained", "unsupported_calculation")),
                                              ("12 - 9 == 3", "3 million credits", ("abstained", "invalid_calculation")),
                                              # a unit constant scales; it never adds an unquoted figure
                                              ("12 + 5 = 17", "17 million credits", ("abstained", "unsupported_calculation")),
                                              ("9 - 2", "7 million credits", ("abstained", "unsupported_calculation")),
                                              ("12 * 12", "144 million credits", ("answered", None)),
                                              ("(12 - 9) / 12 * 100", "25%", ("answered", None))):
            result = self.run_reply(reply(answer, quoted, calculation=calculation), reply(abstain=True))
            first = result["rejections"][0]["reason"] if result["status"] == "abstained" else None
            self.assertEqual((result["status"], first), expected, calculation)

    def test_a_text_page_listed_as_an_image_is_ignored_and_grants_no_pixels(self):
        quoted = [("doc__p2", "earned 12 million credits")]
        for images in (["doc__p2"], ["image:doc__p2"]):
            verdict, reason, _ = grounded.check(reply("12 million credits", quoted, images=images), self.evidence, "q")
            self.assertEqual((verdict["status"], reason), ("answered", None))
            self.assertEqual([s["evidence_kind"] for s in verdict["sources"]], ["text"])
            self.assertFalse(verdict["pixels"])
            self.assertFalse(grounded.figures_supported("15 million credits", verdict))  # still needs support
        result = self.run_reply(reply("15 million credits", quoted, images=["doc__p2"], calculation="30 / 2"),
                                reply(abstain=True))
        self.assertEqual(result["rejections"][0]["reason"], "unsupported_calculation")
        self.assertEqual(self.run_reply(reply("60", images=["image:other"]), reply(abstain=True))["rejections"][0]
                         ["reason"], "unknown_visual_evidence_id")

    def test_an_unknown_image_beside_verified_quotes_is_ignored_and_grants_no_pixels(self):
        quoted = [("doc__p2", "earned 12 million credits")]
        verdict, reason, _ = grounded.check(reply("12 million credits", quoted, images=["image:other"]),
                                            self.evidence, "q")
        self.assertEqual((verdict["status"], reason), ("answered", None))
        self.assertEqual([s["evidence_kind"] for s in verdict["sources"]], ["text"])
        self.assertFalse(verdict["pixels"])
        self.assertFalse(grounded.figures_supported("15 million credits", verdict))
        result = self.run_reply(reply("15 million credits", quoted, images=["image:other"]), reply(abstain=True))
        self.assertEqual(result["rejections"][0]["reason"], "unsupported_figure")  # a figure still needs a quote

    def test_a_cited_passages_label_and_dates_are_context_but_other_figures_still_need_quotes(self):
        evidence = grounded.Evidence([{"id": "slide__2", "label": "briefing.pptx, slide 2",
                                       "text": "Crew allocation from 1 April 2026\nNorth | 12\nSouth | 9"}])
        verdict, reason, _ = grounded.check(reply("12", [("slide__2", "North | 12")]), evidence, "q")
        self.assertEqual(reason, None)
        self.assertTrue(grounded.figures_supported("12 crews (slide 2) as of 1 April 2026", verdict))
        self.assertFalse(grounded.figures_supported("9 crews in the North", verdict), "an unquoted value is refused")
        self.assertFalse(grounded.figures_supported("12 crews from 3 April 2026", verdict))  # a date not in the passage
        for unrelated in ("2 crews in the North", "12 crews, up 1 from March", "12 crews and 2026 more planned",
                          "12 crews on 4 April 2026"):  # a locator's or date's bare number supports nothing else
            self.assertFalse(grounded.figures_supported(unrelated, verdict), unrelated)

    def test_recorded_ocr_false_acceptance_controls_stay_refused(self):
        """Controls from codex/verifier-false-rejections (2026-12-02), replayed on the promoted OCR repair."""
        scan = grounded.Evidence([{"id": "s__p1", "label": "report.pdf, page 7", "text": (
            "Our liquidity could be affected by the withdrawa of or failure to attract client deposits or invested "
            "funds. Loans were not managec centrally.\nAs of December 31, 2024 total loans were 1,095,835 million.")}])

        def verdict(answer, quote):
            v, reason, _ = grounded.check(reply(answer, [("s__p1", quote)]), scan, "q")
            return grounded.figures_supported(answer, v) if v is not None else reason

        self.assertIs(verdict("Withdrawal of client deposits.", "the withdrawal of or failure to attract client "
                                                                 "deposits or invested funds"), True)
        self.assertEqual(verdict("Loans were managed centrally.", "Loans were now managec centrally"),
                         "unsupported_quote")  # a negation is never repaired
        self.assertEqual(verdict("Deposits of 7 million.", "the withdrawa of or failure to attract client "
                                                          "deposits or invested 7 funds"), "unsupported_quote")
        self.assertIs(verdict("As of December 31, 2024, total loans were $1,095,835 million (page 7).",
                              "total loans were 1,095,835 million"), True)
        self.assertIs(verdict("In 2023, total loans were $1,095,835 million.",
                              "total loans were 1,095,835 million"), False)  # a year not on the cited page
        self.assertIs(verdict("Total loans were $1,095,835 million, up 31 million.",
                              "total loans were 1,095,835 million"), False)  # an amount never comes from a date
        self.assertIs(verdict("Total loans were $1,095,835 million, up 7 million.",
                              "total loans were 1,095,835 million"), False)  # nor from the page number

    def test_ocr_damaged_scan_words_are_repaired_to_the_source_but_never_change_meaning(self):
        page = ("I have called this principle,\nby which each slight variation,\nif viseful,\nis preserved, by the\nterm\n"
                "Natural\nSelection. This preservation of favour-\nable individual differences and variations, and the\n"
                "destruction of those which are injurious, I have called Natural Selection.")
        quote = "I have called this principle, by which each slight variation, if useful, is preserved, by the term Natural Selection"
        self.assertEqual(grounded.quoted(quote, page), "I have called this principle by which each slight variation if "
                         "viseful is preserved by the term Natural Selection", "the source's own words are kept")
        self.assertIsNotNone(grounded.quoted("This preservation of favourable individual differences and variations, "
                                             "and the destruction of those which are injurious", page))
        for changed in (quote.replace("useful", "harmful"), quote.replace("I have called", "I have not called"),
                        "if useful is preserved"):  # a different word, a negation, too short to repair
            self.assertIsNone(grounded.quoted(changed, page))

    def test_answers_leave_room_for_long_reasoning(self):
        seen = []
        with patch.object(openrouter, "request_completion",
                          side_effect=lambda *a, **k: seen.append(k.get("max_tokens", a[4] if len(a) > 4 else 0))
                          or completion(reply(abstain=True))):
            grounded.answer("q", self.evidence)
        self.assertGreaterEqual(seen[0], 1200)  # reasoning tokens count against the cap

    def test_retry_feedback_names_the_rejected_quote(self):
        prompts, calls = [], iter([reply("12", [("doc__p2", "earned 12 billion")]), reply(abstain=True)])
        with patch.object(openrouter, "request_completion",
                          side_effect=lambda prompt, *a, **k: prompts.append(prompt) or completion(next(calls))):
            grounded.answer("q", self.evidence)
        self.assertIn("'earned 12 billion' is not exact text of doc__p2", prompts[1])
        self.assertIn("write ... only for words or cells skipped within one sentence or table row", prompts[1])

    def test_attached_image_may_be_named_by_its_page_id(self):
        result = self.run_reply(reply("Dock C", images=["doc__p4"]))
        self.assertEqual(result["sources"], [{"id": "image:doc__p4", "evidence_kind": "pixels"}])
        content = self.evidence.content("q")
        self.assertEqual(json.loads(content[0]["text"])["image_ids"], ["image:doc__p4"])

    def test_operands_must_come_from_quotes(self):
        bad = reply("-21", [("doc__p2", "earned 12 million credits")], calculation="12 - 33")
        self.assertEqual(self.run_reply(bad, bad)["reason"], "unsupported_calculation")

    def test_pixel_reading_needs_a_named_original_image(self):
        result = self.run_reply(reply("Dock C", images=["image:doc__p4"]))
        self.assertEqual(result["sources"], [{"id": "image:doc__p4", "evidence_kind": "pixels"}])

    def test_abstention_is_final_and_false_premise_only_when_allowed(self):
        self.assertEqual(self.run_reply(reply(abstain=True))["model_requests"], 1)
        self.assertEqual(self.run_reply(reply(invalid_premise=True), premise=True)["answer"], "invalid question")
        prompts = []
        with patch.object(openrouter, "request_completion",
                          side_effect=lambda prompt, *a, **k: prompts.append(prompt) or completion(reply(abstain=True))):
            grounded.answer("q", self.evidence, premise=False)
        self.assertIn("Set invalid_premise=false.", prompts[0])


class EndpointTest(unittest.TestCase):
    def test_proxy_base_is_loopback_http_or_https_only(self):
        for base, expected in (("", openrouter.URL),
                               ("http://127.0.0.1:8790/v1", "http://127.0.0.1:8790/v1/chat/completions"),
                               ("https://example.org/api/v1/", "https://example.org/api/v1/chat/completions")):
            with patch.dict(os.environ, {"ME4_OPENROUTER_BASE": base}):
                self.assertEqual(openrouter.endpoint(), expected)
        for base in ("http://192.168.1.5:8790/v1", "https://user:pw@example.org/v1", "ftp://127.0.0.1/v1"):
            with patch.dict(os.environ, {"ME4_OPENROUTER_BASE": base}), self.assertRaises(ValueError):
                openrouter.endpoint()


class AdapterHttpTest(unittest.TestCase):
    """The four calls over real HTTP, against real progressive indexes (FTS; BGE stubbed out)."""

    def setUp(self):
        self.tmp = TemporaryDirectory()
        base = Path(self.tmp.name)
        self.assets = base / "tessdata", base / "model"
        self.assets[0].mkdir()
        (self.assets[0] / "eng.traineddata").write_bytes(b"x")
        self.assets[1].mkdir()
        for name in progressive.MODEL_FILES:
            (self.assets[1] / name).write_bytes(b"x")
        self.packs = {}
        for pack, pages in {"harbor": {"h__p0": "# Harbor\n\nThe harbor master is Mira Okonkwo.",
                                       "h__p1": "# Traffic\n\nThe harbor handled 4,200 ships in 2023.",
                                       "h__p2": ""},
                            "lemons": {"l__p0": "# Soil\n\nLemon trees need a soil pH between 6.0 and 7.0."}}.items():
            folder = base / pack
            folder.mkdir()
            for page_id, markdown in pages.items():
                (folder / f"{page_id}.md").write_text(markdown)
                (folder / f"{page_id}.png").write_bytes(PNG)
            self.packs[pack] = folder
        for target, value in (("enrich_bge", lambda db, model, **_: 0), ("enrich_ocr", lambda db, root, tess, **_: (0, 0))):
            patcher = patch.object(progressive, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.adapter = bench_adapter.Adapter(base / "state", *self.assets)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), bench_adapter.handler(self.adapter))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, method, path, body=None):
        connection = HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        connection.request(method, path, json.dumps(body) if body is not None else None,
                           {"Content-Type": "application/json"})
        response = connection.getresponse()
        data = response.read().decode()
        connection.close()
        if response.getheader("Content-Type") == "text/event-stream":
            events = [json.loads(line[5:]) for line in data.splitlines() if line.startswith("data:")]
            return response.status, events
        return response.status, json.loads(data)

    def ingest(self, pack):
        return self.call("POST", "/ingest", {"collection": pack, "dir": str(self.packs[pack])})

    def test_health_ingest_and_paired_pages(self):
        status, health = self.call("GET", "/health")
        self.assertEqual((status, health["ok"], health["name"]), (200, True, "swift-me4"))
        status, result = self.ingest("harbor")
        self.assertEqual((status, result["ok"], result["pages"]), (200, True, 3))
        db_path = self.adapter.collections.get("harbor")["db"]
        with closing(sqlite3.connect(db_path)) as db:
            sources = sorted(Path(row[0]).name for row in db.execute("SELECT path FROM progressive_sources"))
        # Each page's markdown is its text; only the page with empty markdown keeps its PNG for OCR.
        self.assertEqual(sources, ["h__p0.md", "h__p1.md", "h__p2.md", "h__p2.png"])
        self.assertEqual(self.ingest("harbor")[1]["pages"], 3)  # a repeated ingest reuses the index

    def test_ingest_near_the_deadline_answers_and_finishes_in_the_background(self):
        release, real = threading.Event(), progressive.enrich_bge
        progressive.enrich_bge = lambda db, model, **_: release.wait(10) and 0  # BGE still running at the deadline
        self.addCleanup(setattr, progressive, "enrich_bge", real)
        result = self.adapter.collections.ingest("harbor", str(self.packs["harbor"]), deadline=0.5)
        self.assertEqual((result["ok"], result["complete"], result["pages"]), (True, False, 3))
        pages = self.call("POST", "/retrieve", {"collection": "harbor", "question": "harbor master"})[1]["pages"]
        self.assertEqual(pages[0], "h__p0")  # committed text is searchable before the vectors finish
        release.set()
        self.assertTrue(self.adapter.collections.lock.acquire(timeout=5))  # the ingest ends and frees the lock
        self.adapter.collections.lock.release()
        self.assertEqual(result["retrieval"], "lexical")
        models, real_retrieve = [], bench_adapter.retrieve_evidence

        def spy(db, question, model, **kwargs):
            models.append(model)
            return real_retrieve(db, question, None, **kwargs)  # the fixture has no real BGE model

        with patch.object(bench_adapter, "retrieve_evidence", spy), patch.object(progressive, "dense_ready",
                                                                                 lambda index: True):
            self.call("POST", "/retrieve", {"collection": "harbor", "question": "harbor master"})
            self.assertEqual(models, [None])  # pinned lexical: vectors that land later never join the scored run
            self.assertEqual(self.call("GET", "/health")[1]["retrieval"], {"harbor": "lexical"})
            self.assertEqual(self.ingest("harbor")[1]["retrieval"], "hybrid")  # a complete re-ingest re-pins
            self.call("POST", "/retrieve", {"collection": "harbor", "question": "harbor master"})
            self.assertEqual(models[-1], self.assets[1])

    def test_retrieve_returns_distinct_page_ids_per_collection(self):
        self.assertEqual(self.call("POST", "/retrieve", {"collection": "harbor", "question": "harbor"})[1]["pages"],
                         [])  # before ingest: an empty ranking, not an error
        self.ingest("harbor")
        self.ingest("lemons")
        pages = self.call("POST", "/retrieve", {"collection": "harbor", "question": "Who is the harbor master?",
                                                "k": 10})[1]["pages"]
        self.assertEqual(pages[0], "h__p0")
        self.assertEqual(len(pages), len(set(pages)))
        self.assertTrue(all(page.startswith("h__") for page in pages))
        self.assertEqual(self.call("POST", "/retrieve", {"collection": "lemons", "question": "harbor master",
                                                         "k": 10})[1]["pages"], [])
        self.assertEqual(len(self.call("POST", "/retrieve", {"collection": "harbor", "question": "harbor",
                                                             "k": 1})[1]["pages"]), 1)

    def test_e2e_answer_streams_verified_text_and_cites_pages(self):
        self.ingest("harbor")
        seen = []

        def model(prompt, content, *args, **kwargs):
            seen.append(content[0]["text"])
            return cited_reply("The harbor handled 4,200 ships", unit=next(
                line.split("]")[0][1:] for line in content[0]["text"].splitlines() if "4,200 ships" in line))

        replies = Path(self.tmp.name) / "replies.jsonl"
        question = {"collection": "harbor", "mode": "e2e", "question": "How many ships did the harbor handle?"}
        with patch.object(openrouter, "request_text", side_effect=model):
            status, events = self.call("POST", "/answer", question)
            self.assertFalse(replies.exists())  # recording is opt-in
            with patch.dict(os.environ, {"ME4_BENCH_REPLIES": str(replies)}):
                self.call("POST", "/answer", question)
        self.assertEqual(status, 200)
        self.assertEqual(events[0], {"delta": "The harbor handled 4,200 ships."})
        self.assertEqual((events[-1]["done"], events[-1]["cited"]), (True, ["h__p1"]))
        self.assertIn("page h__p1", seen[0])
        usage = [json.loads(line) for line in (Path(self.tmp.name) / "state/usage.jsonl").read_text().splitlines()]
        self.assertEqual(usage[-1]["usage"][0]["cost"], 0.0001)
        recorded = json.loads(replies.read_text())
        self.assertEqual((recorded["question"], recorded["status"]), (question["question"], "answered"))
        self.assertIn("4,200 ships [", recorded["replies"][0])
        self.assertIn("h__p1", recorded["passages"])

    def widen_case(self, first, *, env=None, question="How many ships did the harbor handle?", wide_ids=None):
        """Run one E2E answer with the five-page lookup returning h__p0 and the wide lookup returning wide_ids;
        the cited generator returns `first` on its first call and a released answer after that."""
        self.ingest("harbor")
        lookups, packs = [], []

        def ranked(entry, text, model, k, ledger=None):
            lookups.append(k)
            return ["h__p0"] if k == bench_adapter.E2E_PAGES else (wide_ids or ["h__p0", "h__p1"])

        def generate(text, evidence, context=""):
            packs.append(list(evidence.passages))
            if len(packs) == 1:
                return first
            return {"status": "answered", "answer": "The harbor handled 4,200 ships.", "reason": None,
                    "sources": [{"id": "h__p1"}], "usage": [{"cost": 0.0002}], "replies": ["r2"]}
        with patch.object(bench_adapter, "ranked_pages", side_effect=ranked), \
                patch.object(bench_adapter.cited_answers, "answer", side_effect=generate), \
                patch.dict(os.environ, env or {}):
            result = self.adapter.answer({"collection": "harbor", "mode": "e2e", "question": question})
        return result, lookups, packs

    ABSTAIN = {"status": "abstained", "answer": "I don't know", "reason": "insufficient_evidence", "sources": [],
               "usage": [{"cost": 0.0001}], "replies": ["NOT IN EVIDENCE"]}

    def test_simple_path_abstention_retries_once_over_the_wide_ranking(self):
        result, lookups, packs = self.widen_case(self.ABSTAIN)
        self.assertEqual(lookups, [bench_adapter.E2E_PAGES, bench_adapter.WIDE_PAGES])
        self.assertEqual(packs, [["h__p0"], ["h__p0", "h__p1"]])
        self.assertEqual((result["status"], result["cited"]), ("answered", ["h__p1"]))
        usage = [json.loads(line) for line in (Path(self.tmp.name) / "state/usage.jsonl").read_text().splitlines()]
        self.assertEqual([u["cost"] for u in usage[-1]["usage"]], [0.0001, 0.0002])  # both calls are accounted

    def test_released_answer_never_widens(self):
        released = {"status": "answered", "answer": "The harbor master is Mira Okonkwo.", "reason": None,
                    "sources": [{"id": "h__p0"}], "usage": [], "replies": ["r1"]}
        result, lookups, packs = self.widen_case(released)
        self.assertEqual((lookups, len(packs), result["cited"]), ([bench_adapter.E2E_PAGES], 1, ["h__p0"]))

    def test_other_abstentions_and_the_switch_do_not_widen(self):
        for first, env in ((self.ABSTAIN, {"ME4_ABSTAIN_WIDEN": "0"}),
                           (self.ABSTAIN | {"reason": "unsupported_claims"}, None)):
            result, lookups, packs = self.widen_case(first, env=env)
            self.assertEqual((lookups, len(packs), result["status"]), ([bench_adapter.E2E_PAGES], 1, "abstained"))

    def test_widening_without_new_pages_keeps_the_abstention(self):
        result, lookups, packs = self.widen_case(self.ABSTAIN, wide_ids=["h__p0"])
        self.assertEqual((lookups, len(packs), result["reason"]),
                         ([bench_adapter.E2E_PAGES, bench_adapter.WIDE_PAGES], 1, "insufficient_evidence"))

    def test_gold_answer_reads_only_supplied_context(self):
        sent, prompts = [], []
        with patch.object(bench_adapter, "ranked_pages", side_effect=AssertionError("gold mode searched")), \
                patch.object(openrouter, "request_text", side_effect=lambda p, content, *a, **k: sent.append(
                    content) or prompts.append(p) or cited_reply("The harbor master is Mira Okonkwo")):
            status, events = self.call("POST", "/answer", {
                "collection": "probe", "mode": "gold", "question": "Who is the harbor master?",
                "context": [{"page_id": "g__p3", "markdown": "The harbor master is Mira Okonkwo.",
                             "image_path": None}]})
        self.assertEqual((events[0]["delta"], events[-1]["cited"]), ("The harbor master is Mira Okonkwo.", ["g__p3"]))
        self.assertIn("=== Evidence 1: page g__p3", sent[0][0]["text"])
        self.assertEqual(len(sent[0]), 1)  # no image: the probe sends image_path None

    def test_gold_context_keeps_whole_gold_pages_beyond_the_e2e_budget(self):
        pages = [(f"g__p{i}", f"Page {i}. " + "x" * 7_000, None) for i in range(1, 9)]  # about 56k characters
        e2e = bench_adapter.page_evidence("q", pages)
        gold = bench_adapter.page_evidence("q", pages, bench_adapter.GOLD_CONTEXT_CHARS)
        self.assertEqual(sum(len(p["text"]) for p in e2e.passages.values()), bench_adapter.CONTEXT_CHARS)
        self.assertEqual(len(gold.passages), 7)  # six whole pages, then the seventh cut at the budget
        self.assertTrue(all(len(p["text"]) == 7_008 for p in list(gold.passages.values())[:6]))
        self.assertEqual(sum(len(p["text"]) for p in gold.passages.values()), bench_adapter.GOLD_CONTEXT_CHARS)

    def test_web_answer_reads_local_html_as_of_query_time_without_search(self):
        page = Path(self.tmp.name) / "0.html"
        page.write_text("<html><head><title>T</title><script>var x='Fact: 99';</script></head><body>"
                        "<h1>Acme</h1><p>Fact: Acme Widgets sells widgets.</p><table><tr><td>row</td><td>10</td>"
                        "</tr></table></body></html>")
        sent = []
        with patch.object(research, "search", side_effect=AssertionError("web mode searched the internet")), \
                patch.object(openrouter, "request_completion", side_effect=lambda prompt, content, *a, **k: sent.append(
                    (prompt, json.loads(content[0]["text"]))) or completion(
                    reply("widgets", [("W0-0", "Acme Widgets sells widgets.")]))):
            status, events = self.call("POST", "/answer", {
                "question": "What does Acme Widgets sell?", "mode": "web", "query_time": "03/01/2024, 12:00:00 PT",
                "pages": [{"path": str(page), "page_name": "Acme", "page_url": "https://x.example/acme",
                           "page_snippet": "", "page_last_modified": "Mon, 01 Jan 2024 00:00:00 GMT"}]})
        self.assertEqual((events[0]["delta"], events[-1]["cited"]), ("widgets", []))
        prompt, content = sent[0]
        self.assertIn("invalid_premise=true", prompt)
        self.assertIn("as few words as possible", prompt)  # web facts stay a short phrase
        self.assertIn("03/01/2024, 12:00:00 PT", content["context"])
        self.assertNotIn("99", content["evidence"][0]["text"])  # script text is never evidence
        self.assertIn("row | 10", content["evidence"][0]["text"])
        self.assertIn("Mon, 01 Jan 2024", content["evidence"][0]["source"])

    def test_false_premise_and_provider_failure(self):
        page = Path(self.tmp.name) / "0.html"
        page.write_text("<p>Zorbia is a dev city.</p>")
        body = {"question": "When did Zorbia land on the moon?", "mode": "web", "pages": [{"path": str(page)}]}
        with patch.object(openrouter, "request_completion",
                          side_effect=lambda *a, **k: completion(reply(invalid_premise=True))):
            self.assertEqual(self.call("POST", "/answer", body)[1][0], {"delta": "invalid question"})
        with patch.object(openrouter, "request_completion", side_effect=RuntimeError("OpenRouter returned HTTP 429")):
            events = self.call("POST", "/answer", body)[1]
        self.assertEqual((events[0]["delta"], events[-1]["reason"]), ("I don't know", "provider_error"))

    def test_spend_ceiling_stops_model_calls(self):
        page = Path(self.tmp.name) / "0.html"
        page.write_text("<p>Fact.</p>")
        self.adapter.ledger.record({"usage": [{"cost": 0.497}]})  # 0.497 + the 0.005 reserve passes 0.5
        with patch.dict(os.environ, {"ME4_BENCH_BUDGET_USD": "0.5"}), \
                patch.object(openrouter, "request_completion", side_effect=AssertionError("called")):
            events = self.call("POST", "/answer", {"question": "q", "mode": "web", "pages": [{"path": str(page)}]})[1]
        self.assertEqual(events[-1]["reason"], "budget_reached")

    def test_shared_ledger_is_cumulative_across_adapters(self):
        shared = Path(self.tmp.name) / "shared.jsonl"
        with patch.dict(os.environ, {"ME4_BENCH_LEDGER": str(shared), "ME4_BENCH_BUDGET_USD": "0.01"}):
            first = bench_adapter.Ledger(Path(self.tmp.name) / "a.jsonl")
            second = bench_adapter.Ledger(Path(self.tmp.name) / "b.jsonl")
            first.record({"usage": [{"cost": 0.003}, {"cost": 0.001}]})
            self.assertAlmostEqual(second.spent, 0.004)
            self.assertTrue(second.allowed())  # 0.004 + 0.005 <= 0.01
            second.record({"usage": [{"cost": 0.002}], "error": None})
            self.assertFalse(first.allowed())  # 0.006 + 0.005 > 0.01
            bench_adapter.Ledger(Path(self.tmp.name) / "c.jsonl")  # a restart reads the existing ledger


if __name__ == "__main__":
    unittest.main()


class DatedRowsTest(unittest.TestCase):
    LOG = ("<html><head><title>2021-22 Warriors season</title></head><body><p>Intro text.</p><table>"
           "<tr><th>Game</th><th>Date</th><th>Team</th><th>Score</th></tr>"
           "<tr><td>21</td><td>November 30</td><td>Phoenix</td><td>L 96-104</td></tr>"
           "<tr><td>22</td><td>December 4</td><td>San Antonio</td><td>L 107-112</td></tr>"
           "<tr><td>23</td><td>December 6</td><td>Orlando</td><td>W 126-95</td></tr>"
           "</table></body></html>")

    def pages(self, root, name="2021-22 Golden State Warriors season - Wikipedia"):
        path = Path(root) / "0.html"
        path.write_text(self.LOG, encoding="utf-8")
        return [{"path": str(path), "page_name": name, "page_url": "https://en.wikipedia.org/wiki/x"}]

    def test_rows_of_the_asked_month_come_with_their_header(self):
        with TemporaryDirectory() as root, patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ME4_WEB_TABLE_ROWS", None)
            rows = bench_adapter.dated_rows("in 2021-12, which teams beat golden state?", self.pages(root))
        self.assertEqual(len(rows), 1)
        text = rows[0]["text"]
        self.assertIn("| Game | Date | Team | Score |", text)
        self.assertIn("December 4 | San Antonio | L 107-112", text)
        self.assertIn("December 6 | Orlando", text)
        self.assertNotIn("November 30", text)
        self.assertEqual(rows[0]["id"], "W0-rows")

    def test_a_day_selects_only_that_row(self):
        with TemporaryDirectory() as root:
            rows = bench_adapter.dated_rows("who did they play on 2021-12-06?", self.pages(root))
        self.assertIn("December 6", rows[0]["text"])
        self.assertNotIn("December 4", rows[0]["text"])

    def test_no_rows_without_an_iso_date_a_matching_year_or_when_off(self):
        with TemporaryDirectory() as root:
            self.assertEqual(bench_adapter.dated_rows("which teams beat golden state in december?", self.pages(root)), [])
            self.assertEqual(bench_adapter.dated_rows("in 2021-12, who won?", self.pages(root, name="Warriors history")), [])
            with patch.dict(os.environ, {"ME4_WEB_TABLE_ROWS": "0"}):
                self.assertEqual(bench_adapter.dated_rows("in 2021-12, who won?", self.pages(root)), [])

    def test_web_evidence_appends_rows_after_the_ranked_chunks(self):
        with TemporaryDirectory() as root:
            pages = self.pages(root)
            plain = bench_adapter.web_evidence("which teams beat golden state?", pages)
            dated = bench_adapter.web_evidence("in 2021-12, which teams beat golden state?", pages)
        self.assertNotIn("W0-rows", plain.passages)
        self.assertEqual(list(dated.passages)[-1], "W0-rows")
