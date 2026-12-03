import json
import os
import unittest
from unittest import mock

from me4_voice import cited, grounded, semantic


def reply(text):
    return {"choices": [{"message": {"content": text}, "finish_reason": "stop"}], "usage": {}}, 1.0


EVIDENCE = grounded.Evidence([{"id": "p1", "text": "Figure 5.18 lists %rax, %rbx and %rcx.\nThe PES implement training measures."}])
DRAFT = "The figure names 3 registers: %rax, %rbx and %rcx [1.1]. PES run training programmes [1.2]."


class SemanticTest(unittest.TestCase):
    def run_answer(self, verdicts):
        replies = [reply(DRAFT), reply(json.dumps({"verdicts": verdicts}))]
        with mock.patch.dict(os.environ, {"ME4_SEMANTIC_VERIFY": "1"}), \
                mock.patch.object(cited.openrouter, "request_text", side_effect=lambda *a, **k: replies.pop(0)):
            return cited.answer("Which registers?", EVIDENCE)

    def test_count_released_when_judged_supported(self):
        r = self.run_answer([{"n": 1, "supported": True, "derived": {"3": "count of registers listed"}},
                             {"n": 2, "supported": True}])
        self.assertIn("3 registers", r["answer"])
        self.assertTrue(any(c.get("semantic") for c in r["checked"]))

    def test_unexplained_figure_stays_refused(self):
        r = self.run_answer([{"n": 1, "supported": True}, {"n": 2, "supported": True}])
        self.assertNotIn("3 registers", r.get("answer") or "")

    def test_judge_failure_keeps_refusals(self):
        replies = [reply(DRAFT), reply("not json")]
        with mock.patch.dict(os.environ, {"ME4_SEMANTIC_VERIFY": "1"}), \
                mock.patch.object(cited.openrouter, "request_text", side_effect=lambda *a, **k: replies.pop(0)):
            r = cited.answer("Which registers?", EVIDENCE)
        self.assertNotIn("3 registers", r.get("answer") or "")

    def test_figures_ok(self):
        self.assertTrue(semantic.figures_ok("ages 15-64 at 70.5", "aged 15-64: 70.5", None))
        self.assertFalse(semantic.figures_ok("growth of 2.1%", "10264 and 10551", None))
        self.assertTrue(semantic.figures_ok("a gap of 7", "14 and 7", {"7": "14 - 7"}))


if __name__ == "__main__":
    unittest.main()
