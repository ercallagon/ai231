from datetime import date
import json
import unittest
from unittest.mock import patch

from me4_voice import grounded

ROWS = ("| 2024-02-22 | Open: 7.40 | Close: 7.71 |\n| 2024-02-26 | Open: 8.65 | Close: 8.64 |\n"
        "| 2024-02-27 | Open: 8.615 | Close: 8.910 |")
QUESTION = "what's the closing price of voyager therapeutics when it closed higher last time?"


def reply(answer, quote):
    content = json.dumps({"abstain": False, "invalid_premise": False, "answer": answer, "calculation": "",
                          "images": [], "quotes": [{"id": "p1", "quote": quote}]})
    return {"choices": [{"message": {"content": content}, "finish_reason": "stop"}], "usage": {"cost": 0.0001}}, 300.0


class QuestionTimeTest(unittest.TestCase):
    def test_query_times_and_written_dates_are_read(self):
        self.assertEqual(grounded.asked_date("02/23/2024, 15:00:47 PT"), date(2024, 2, 23))
        self.assertEqual(grounded.asked_date("2024-02-23T15:00"), date(2024, 2, 23))
        self.assertIsNone(grounded.asked_date(None))
        self.assertEqual(grounded.quoted_dates("on 2024-02-27, February 3, 2024 and 4 March 2024"),
                         [date(2024, 2, 27), date(2024, 2, 3), date(2024, 3, 4)])

    def test_a_past_question_cannot_be_answered_from_a_row_dated_after_it_was_asked(self):
        asked = date(2024, 2, 23)
        self.assertTrue(grounded.after_asked(QUESTION, ["| 2024-02-27 | Open: 8.615 | Close: 8.910 |"], asked))
        self.assertFalse(grounded.after_asked(QUESTION, ["| 2024-02-22 | Open: 7.40 | Close: 7.71 |"], asked))
        self.assertFalse(grounded.after_asked("who will psg face in their forthcoming match?",
                                              ["Sunday March 3, 2024: PSG v Montpellier"], asked))
        self.assertFalse(grounded.after_asked("who directed the shining?", ["re-released on May 23, 2025"], asked))
        self.assertFalse(grounded.after_asked(QUESTION, ["| 2024-02-27 | Close: 8.910 |"], None))

    def test_mixed_dates_historical_and_future_questions_are_left_alone(self):
        asked = date(2024, 2, 23)
        # One quote with an earlier and a later date (a summary line with an upcoming earnings date).
        self.assertFalse(grounded.after_asked("what was gb's closing price the previous day?",
                                              ["Prior Close 4.31 (2024-02-22) Earnings Date 2024-04-25"], asked))
        # A historical question cites old dates only.
        self.assertFalse(grounded.after_asked("who won the last world cup before 2000?",
                                              ["France won on 1998-07-12"], asked))
        # "latest" and "current" may legitimately name an announced future date.
        self.assertFalse(grounded.after_asked("what is the latest announced release date of the film?",
                                              ["The film will be released on 2024-06-14"], asked))
        self.assertFalse(grounded.after_asked("what is the current status of the match?",
                                              ["Next match: 2024-03-31"], asked))
        # Several quotes: one stale row is enough when it is dated entirely after the question.
        self.assertTrue(grounded.after_asked("what was the close the previous day?",
                                             ["| 2024-02-22 | Close: 7.71 |", "| 2024-02-26 | Close: 8.64 |"], asked))

    def test_the_stale_row_is_refused_and_one_retry_names_the_question_day(self):
        evidence = grounded.Evidence([{"id": "p1", "text": ROWS}])
        replies = [reply("8.910 USD", "| 2024-02-27 | Open: 8.615 | Close: 8.910 |"),
                   reply("7.71 USD", "| 2024-02-22 | Open: 7.40 | Close: 7.71 |")]
        with patch("me4_voice.openrouter.request_completion", side_effect=replies) as call:
            result = grounded.answer(QUESTION, evidence, asked=date(2024, 2, 23))
        self.assertEqual((result["status"], result["answer"]), ("answered", "7.71 USD"))
        self.assertIn("asked on 2024-02-23", call.call_args_list[1].args[0])
        with patch("me4_voice.openrouter.request_completion", side_effect=replies[:1]):
            single = grounded.answer(QUESTION, evidence, asked=date(2024, 2, 23), max_attempts=1)
        self.assertEqual((single["status"], single["reason"]), ("abstained", "after_question_time"))
        with patch("me4_voice.openrouter.request_completion", side_effect=replies[:1]):
            unanchored = grounded.answer(QUESTION, evidence, max_attempts=1)
        self.assertEqual(unanchored["answer"], "8.910 USD")  # without a question time nothing changes


if __name__ == "__main__":
    unittest.main()
