"""Cited document answers (cited.py), offline: model calls are doubles."""

import unittest
from unittest.mock import patch

from me4_voice import cited, grounded, openrouter

EVIDENCE = grounded.Evidence([
    {"id": "hr__p60", "label": "page hr__p60", "text": (
        "For EU movers, the share of fixed-term contracts has declined from 19 % in 2018 to 14 % in 2023. Still, EU "
        "movers have a higher share compared to nationals, who saw a decrease from 14 % to 11 % over the same period.\n"
        "TCNs have the highest share of fixed-term contracts among the three groups (24 %).\n"
        "| DK | 9 | 14 | 38 | 40 |\nFees may rise by up to 12% next year.")}])


def text(reply):
    return {"choices": [{"finish_reason": "stop", "message": {"content": reply}}], "usage": {"cost": 0.001}}


def run(*replies, question="How do fixed-term contract shares differ?", evidence=EVIDENCE):
    calls = iter(replies)
    with patch.object(openrouter, "request_text", side_effect=lambda *a, **k: (next(calls), 1.0)) as model:
        return cited.answer(question, evidence), model


class CitedAnswerTest(unittest.TestCase):
    def test_units_are_numbered_and_quotes_are_rebuilt_from_them(self):
        table, shown = cited.units(EVIDENCE)
        self.assertIn("[1.3] TCNs have the highest share", shown)
        self.assertEqual(table["1.4"][1], "| DK | 9 | 14 | 38 | 40 |")
        result, _ = run(text("TCNs have the highest share of fixed-term contracts, at 24% [1.3]."))
        self.assertEqual(result["answer"], "TCNs have the highest share of fixed-term contracts, at 24%.")
        self.assertEqual(result["sources"][0]["quote"], table["1.3"][1])

    def test_each_sentence_stands_on_its_own_citations_within_their_source_line(self):
        reply = ("Nationals saw a decrease from 14% to 11% between 2018 and 2023 [1.2]. TCNs are highest at 24% [1.2]. "
                 "Contracts are getting shorter. Denmark's share rose 2 points from 38% to 40% [1.4 | 40 - 38 = 2].")
        result, _ = run(text(reply))
        # 2018 and 2023 come from the cited sentence's own line (hr-124); 24% is not in unit 1.2's line; the uncited
        # sentence is dropped; the checked calculation supports "2 points".
        self.assertEqual(result["answer"], "Nationals saw a decrease from 14% to 11% between 2018 and 2023. "
                                           "Denmark's share rose 2 points from 38% to 40%.")
        reasons = {c["sentence"][:12]: c["reason"] for c in result["checked"]}
        self.assertEqual((reasons["TCNs are hig"], reasons["Contracts ar"]), ("unsupported_figure", "uncited"))

    def test_bounds_constants_and_unknown_units_are_refused(self):
        result, _ = run(text("Fees will rise 12% next year [1.5]. Denmark rose 5 points [1.4 | 38 - 33]. X is 9 [7.1]."))
        self.assertEqual(result["status"], "abstained")
        self.assertEqual([c["reason"] for c in result["checked"]],
                         ["dropped_qualifier", "unsupported_calculation", "unknown_unit"])

    def test_abstention_and_one_retry_for_a_cut_off_reply(self):
        result, model = run(text("NOT IN EVIDENCE"))
        self.assertEqual((result["status"], result["reason"], model.call_count), ("abstained", "insufficient_evidence", 1))
        cut = {"choices": [{"finish_reason": "length", "message": {"content": None}}], "usage": {}}
        result, model = run(cut, text("TCNs are highest at 24% [1.3]."))
        self.assertEqual((result["status"], model.call_count), ("answered", 2))


class DeliveryAndSalvageTest(unittest.TestCase):
    def test_recovers_literal_lead_with_adjacent_verified_evidence(self):
        result, _ = run(text("TCNs have the highest share of fixed-term contracts among the three groups (24 %). "
                             "TCNs have the highest share, at 24% [1.3]."))
        self.assertTrue(result["spoken_answer"].startswith("TCNs have the highest share of fixed-term contracts"))
        self.assertEqual(result["checked"][0]["units"], ["1.3"])

    def test_adjacency_alone_cannot_support_a_lead(self):
        for lead in ("TCNs have the lowest share of fixed-term contracts.",
                     "TCNs have the highest share because they work longer hours.",
                     "TCNs have the highest share at 31%.",
                     "Fees will rise by 12% next year."):
            result, _ = run(text(f"{lead} TCNs have the highest share, at 24% [1.3]."))
            self.assertEqual(result["checked"][0]["reason"], "uncited", lead)
        result, _ = run(text("TCNs have the highest share of fixed-term contracts among the three groups (24 %). "
                             "TCNs have the highest share, at 31% [1.3]."))
        self.assertEqual(result["status"], "abstained")

    def test_comparison_recovers_only_the_direction_and_scope_supported_by_the_table(self):
        evidence = grounded.Evidence([{"id": "analysis", "text":
            "| | | Sample estimate | | Adjusted estimate |\n"
            "| Region | HR | 95% CI | HR | 95% CI |\n"
            "| Asia | 0.622 | (0.372, 1.040) | 0.803 | (0.591, 1.089) |\n"
            "| Europe | 0.815 | (0.678, 0.979) | 0.836 | (0.715, 0.978) |"}])
        question = "Is the adjusted hazard ratio estimate for Europe closer to 1 than the sample estimate?"
        detail = "For Europe, the sample estimate is 0.815 and the adjusted estimate is 0.836 [1.4]."
        lead = "The adjusted hazard ratio estimate for Europe is closer to 1 than the sample estimate."
        result, model = run(text(f"{lead} {detail}"), question=question, evidence=evidence)
        self.assertEqual(result["checked"][0]["units"], ["1.4", "1.1", "1.2"])
        self.assertEqual(model.call_count, 1)
        for wrong in (lead.replace("closer", "farther"), lead.replace("Europe", "Asia"),
                      lead.replace("sample estimate.", "sample estimate for Asia.")):
            result, _ = run(text(f"{wrong} {detail}"), question=question, evidence=evidence)
            self.assertEqual(result["checked"][0]["reason"], "uncited", wrong)

    def test_comparing_counts_requires_both_sources_and_the_same_scope(self):
        evidence = grounded.Evidence([
            {"id": "a", "document": "Oxford operations report.md",
             "text": "The team assigned 34 maintenance staff for the Oxford opening shift."},
            {"id": "b", "document": "Oxford assurance report.pdf",
             "text": "The auditor confirmed 16 maintenance staff in Oxford for the opening shift."}])
        detail = ("The operations team assigned 34 maintenance staff [1.1]. "
                  "The assurance report confirmed 16 maintenance staff [2.1].")
        lead = ("The Oxford operations report indicates a higher number of planned maintenance staff for the Oxford "
                "opening shift compared to the actual count recorded in the Oxford assurance report.")
        result, _ = run(text(f"{lead} {detail}"), evidence=evidence)
        self.assertEqual(result["checked"][0]["units"], ["1.1", "2.1"])
        for wrong in (lead.replace("higher", "lower"), lead.replace("opening", "night"),
                      lead.replace("assurance report", "operations report")):
            result, _ = run(text(f"{wrong} {detail}"), evidence=evidence)
            self.assertEqual(result["checked"][0]["reason"], "uncited", wrong)

    def test_a_gap_disclosure_is_kept_uncited_but_states_no_fact(self):
        reply = ("TCNs have the highest share, at 24% [1.3]. The evidence does not give the rates for Spain. "
                 "The evidence does not mention Portugal's 31% rate.")
        result, _ = run(text(reply), question="What are the fixed-term rates for TCNs and for Spain?")
        self.assertEqual(result["answer"], "TCNs have the highest share, at 24%. The evidence does not give the rates "
                                           "for Spain.")
        self.assertEqual([c["reason"] for c in result["checked"]], [None, None, "uncited"])
        result, _ = run(text("The evidence does not give the rates for Spain."), question="Rates for Spain?")
        self.assertEqual((result["status"], result["reason"]), ("abstained", "insufficient_evidence"))

    def test_the_spoken_answer_is_the_verified_lead_and_any_gap(self):
        long = "Nationals saw a decrease from 14% to 11% between 2018 and 2023 [1.2]. " * 1 + " ".join(
            f"Point {word} restates that TCNs are highest at 24% for the record [1.3]." for word in "abcde")
        reply = long + " The evidence does not cover Spain."
        result, _ = run(text(reply), question="How do fixed-term contract shares differ, including Spain?")
        self.assertTrue(result["answer"].endswith("The evidence does not cover Spain."))
        self.assertLess(len(result["spoken_answer"].split()), len(result["answer"].split()))
        self.assertTrue(result["spoken_answer"].startswith("Nationals saw a decrease from 14% to 11%"))
        self.assertTrue(result["spoken_answer"].endswith("The evidence does not cover Spain. " + cited.MORE))


class SpokenContinuationTest(unittest.TestCase):
    ANSWER = " ".join(f"Point {n} of the restart procedure is verified in the manual section {n}." for n in range(1, 16))

    def test_a_listener_without_a_screen_hears_the_whole_answer_by_saying_continue(self):
        lead = cited.spoken(self.ANSWER + " The evidence does not cover the night shift.")
        self.assertTrue(lead.startswith("Point 1 of"))
        self.assertTrue(lead.endswith("The evidence does not cover the night shift. " + cited.MORE))
        history = [{"user": "Explain the restart.", "swift": self.ANSWER, "status": "answered", "route": "documents"}]
        heard = [lead]
        for _ in range(5):
            reply = cited.continuation(history)
            heard.append(reply)
            history.append({"user": "continue", "swift": reply, "status": "answered", "route": "continue"})
            if reply.endswith("That is the whole answer."):
                break
        spoken_points = [s for part in heard for s in cited.parts(part)[0] if s.startswith("Point")]
        self.assertEqual(spoken_points, cited.parts(self.ANSWER)[0], "every sentence once, in order")
        self.assertEqual(cited.continuation(history), "That was the whole answer.")

    def test_continue_only_follows_a_long_written_document_answer(self):
        short = [{"user": "How long?", "swift": "It waits 45 seconds.", "status": "answered", "route": "documents"}]
        web = [{"user": "News?", "swift": self.ANSWER, "status": "answered", "route": "web"}]
        self.assertIsNone(cited.continuation(short))
        self.assertIsNone(cited.continuation(web))
        self.assertIsNone(cited.continuation([]))
        for phrase in ("continue", "Go on.", "tell me the rest", "OK, keep going please", "more"):
            self.assertTrue(cited.CONTINUE.match(phrase), phrase)
        for phrase in ("tell me more about the pump", "continue the restart", "what else does it need?"):
            self.assertFalse(cited.CONTINUE.match(phrase), phrase)


class DecimalCommaTest(unittest.TestCase):
    def test_a_decimal_comma_supports_the_same_value_and_thousands_stay_whole(self):
        from me4_voice.agent_loop import figures
        self.assertIn("9.6", figures("soit en moyenne 9,6 kgCO2eq par m²"))
        self.assertEqual(figures("1,234 homes"), {"1234"})
        evidence = grounded.Evidence([{"id": "p1", "text": "| 150 m² ou plus | 0,7 | 400 892 | 9,6 | 34 |\n"
                                                          "| Moins de 70 m² | 0,1 | 128 391 | 7,7 | 3 |"}])
        table, _ = cited.units(evidence)
        ok = cited.verify("Houses of 150 m² or more save 9.6 kgCO2eq per m², against 7.7 for houses under 70 m².",
                          ["1.1", "1.2"], "", table, "CO2 reduction by house size")
        self.assertEqual(ok[1], None)
        wrong = cited.verify("Houses of 150 m² or more save 9.7 kgCO2eq per m².", ["1.1"], "", table, "q")
        self.assertEqual(wrong[1], "unsupported_figure")

    def test_a_space_grouped_source_number_supports_its_whole_value_on_the_evidence_side_only(self):
        # fresh-dev2 hr-25 E2E (2026-12-03): "3,324,000", "32,000 ... 308,000" and "957,505" were refused against the
        # EU report's "3 324 000", "32 000 ... 308 000" and "957 505"; the released answer kept only its caveats.
        from me4_voice.agent_loop import figures, support_figures
        self.assertNotIn("957505", figures("957 505 refugees"))  # an answer's own figures are read as before
        self.assertIn("957505", support_figures("957 505 refugees"))
        self.assertIn("3324000", support_figures("reached 3 324 000 in 2022"))
        self.assertEqual(support_figures("2019 2020 2021"), {"2019", "2020", "2021"})
        evidence = grounded.Evidence([{"id": "p1", "text": "TCN inflows reached 3 324 000 in 2022 (+133 %).\n"
                                                          "As of 11 June 2024, Poland hosted 957 505 refugees from Ukraine."}])
        table, _ = cited.units(evidence)
        ok = cited.verify("TCN inflows reached 3,324,000 in 2022 (+133%).", ["1.1"], "", table, "TCN inflows in 2022?")
        self.assertEqual(ok[1], None)
        ok = cited.verify("Poland hosted 957,505 refugees from Ukraine as of 11 June 2024.", ["1.2"], "", table, "Poland?")
        self.assertEqual(ok[1], None)
        wrong = cited.verify("Poland hosted 957,506 refugees from Ukraine as of 11 June 2024.", ["1.2"], "", table, "q")
        self.assertEqual(wrong[1], "unsupported_figure")

    def test_a_detached_number_list_never_supports_a_label_to_value_pairing(self):
        # Verify replay 2026-12-02 (ho_pharma-2058): both 154 and 134 "in fiscal year 15" passed on detached OCR.
        line = "223 208 194 69 135 134 72 102 86 41 56 41 61 78 154 94 108 136"
        table, _ = cited.units(grounded.Evidence([{"id": "p19", "text": "New draft guidances by fiscal year\n" + line}]))
        question = "How many new draft guidances did FDA issue in fiscal year 15?"
        for claim, calc, reason in (("In fiscal year 15 there were 154 new draft guidances.", "", "unaligned_series"),
                                    ("In fiscal year 15 there were 134 new draft guidances.", "", "unaligned_series"),
                                    ("The first two years total 431.", "223 + 208", "unaligned_series"),
                                    ("In fiscal year 15 there were 999.", "", "unsupported_figure")):
            self.assertEqual(cited.verify(claim, ["1.2"], calc, table, question)[1], reason, claim)
        evidence = grounded.Evidence([{"id": "p19", "text": "New draft guidances by fiscal year\n" + line}])
        result, _ = run(text("In fiscal year 15 there were 154 new draft guidances. "
                             "The slide lists numbers of new draft guidances [1.1, 1.2]."),
                        evidence=evidence, question=question)
        self.assertEqual(result["checked"][0]["reason"], "uncited")
        self.assertNotIn("154", result["answer"])
        row = "| Europe | 0.815 | (0.678, 0.979) | 0.836 | (0.715, 0.978) |"  # aligned controls still pass
        table, _ = cited.units(grounded.Evidence([{"id": "p49", "text": row}]))
        for claim, calc in (("Europe's estimate was 0.815 and the Bayes estimate 0.836.", ""),
                            ("The Bayes estimate's distance from 1 is 0.164.", "1 - 0.836")):
            self.assertIsNone(cited.verify(claim, ["1.1"], calc, table, "Which Europe estimate is closer to 1?")[1], claim)
        # Equal counts are not alignment: a label line and a value line in reading order, not bar order.
        table, _ = cited.units(grounded.Evidence([{"id": "c", "text": "FY 14 FY 15 FY 16\n27 36 32"}]))
        self.assertEqual(cited.verify("In FY 15 there were 36.", ["1.1", "1.2"], "", table, "FY 15?")[1],
                         "unaligned_series")
        table, _ = cited.units(grounded.Evidence([{"id": "t", "text": "| Year | 2019 | 2020 |\n| Revenue | 10 | 12 |"}]))
        self.assertIsNone(cited.verify("Revenue was 12 in 2020.", ["1.1", "1.2"], "", table, "Revenue in 2020?")[1])
        table, _ = cited.units(grounded.Evidence([{"id": "s", "text": "FDA issued 154 new draft guidances in FY 15."}]))
        self.assertIsNone(cited.verify("In FY 15 FDA issued 154 new draft guidances.", ["1.1"], "", table, "FY 15?")[1])
        self.assertEqual(grounded.detached_numbers("| 2019 | 10 | 12 |"), set())

    def test_causal_trend_and_cross_company_claims_need_support_in_their_own_citations(self):
        # RCA ho_finance-169 (2026-12-03): verified figures let an unstated cause, a reversed trend and another
        # company's line pass.
        table, _ = cited.units(grounded.Evidence([
            {"id": "bofa__p29", "document": "bank_of_america_2024.pdf",
             "text": "Net income was $27.1 billion in 2024 compared to $26.5 billion in 2023."},
            {"id": "bofa__p82", "document": "bank_of_america_2024.pdf", "text": "Cybersecurity is a key operational risk. "
             "Operational risk can result in financial losses."},
            {"id": "gs__p8", "document": "goldman_sachs_2024.pdf",
             "text": "Information security, including cybersecurity, is a high priority."},
            {"id": "acme__p9", "document": "acme_2024.pdf", "text": "The increase in revenue was driven by subscriptions."}]))
        question = "How does Bank of America's net income relate to its cybersecurity priorities?"
        for claim, ids, reason in (
                ("Bank of America's net income of $27.1 billion is supported by its cybersecurity efforts.",
                 ["1.1", "2.1"], "unsupported_causal"),
                ("Bank of America's net income fell to $27.1 billion.", ["1.1"], "unsupported_trend"),
                ("Bank of America's net income fell from $26.5 billion to $27.1 billion.", ["1.1"], "unsupported_trend"),
                ("Bank of America reported $27.1 billion and treats cybersecurity as a high priority.", ["1.1", "3.1"],
                 "cross_document_attribution"),
                # Supported: the trend's figures, a cause stated by a cited unit, same-company synthesis, a denial
                ("Bank of America's net income rose from $26.5 billion to $27.1 billion.", ["1.1"], None),
                ("Operational risk at Bank of America can result in financial losses.", ["2.2"], None),
                ("Bank of America reported $27.1 billion of net income and calls cybersecurity a key operational risk.",
                 ["1.1", "2.1"], None),
                ("Bank of America's $27.1 billion net income is not attributed to cybersecurity spending.", ["1.1"], None),
                ("Revenue rose, driven by subscriptions.", ["4.1"], None),
                ("The office worked to increase transparency.", ["2.1"], None)):  # no figure: not a trend claim
            self.assertEqual(cited.verify(claim, ids, "", table, question)[1], reason, claim)
        # A source may state the cause conditionally (cs-121, gold-correct in the 1.3.13 benchmark run).
        table, _ = cited.units(grounded.Evidence([{"id": "r", "text": "If a function calls itself, then the next "
                               "instance will also call itself. This proceeds onward infinitely until the call stack runs "
                               "out of memory, unless there is a means within the function to shut down the process."}]))
        self.assertIsNone(cited.verify("This occurs because the function calls itself infinitely.", ["1.1", "1.2"],
                                       "", table, "Explain a stack overflow in recursion.")[1])


class JoinedTest(unittest.TestCase):
    def test_reattaches_a_continued_fragment_with_a_comma(self):
        released = ["Among the employed population too, women bear greater care burdens.",
                    "and 7.7 million women remain outside the labour market."]
        self.assertEqual(cited.joined(released), "Among the employed population too, women bear greater care burdens, "
                                                 "and 7.7 million women remain outside the labour market.")

    def test_keeps_sentences_and_abbreviations_unchanged(self):
        self.assertEqual(cited.joined(["Italy reports 47%.", "Spain reports 30%."]), "Italy reports 47%. Spain reports 30%.")
        self.assertEqual(cited.joined(["It ships in the U.S.", "and Canada."]), "It ships in the U.S. and Canada.")
        self.assertEqual(cited.joined(["Use tools, e.g.", "and so on."]), "Use tools, e.g. and so on.")
        self.assertEqual(cited.joined(["Strings end with a null.", "android phones vary."]),
                         "Strings end with a null. android phones vary.")

    def test_only_punctuation_changes(self):
        released = ["A ValueError is raised.", "which stops the program.", "No.", "but the file opens."]
        out = cited.joined(released)
        self.assertEqual(out.replace(",", "").replace(".", "").split(),
                         " ".join(released).replace(",", "").replace(".", "").split())
        self.assertEqual(cited.parts(out), cited.parts(out))
