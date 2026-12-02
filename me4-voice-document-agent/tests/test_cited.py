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


def run(*replies, question="How do fixed-term contract shares differ?"):
    calls = iter(replies)
    with patch.object(openrouter, "request_text", side_effect=lambda *a, **k: (next(calls), 1.0)) as model:
        return cited.answer(question, EVIDENCE), model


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
