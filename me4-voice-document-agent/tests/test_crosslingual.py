from contextlib import closing
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from me4_voice import crosslingual
from me4_voice.__main__ import retrieve_evidence
from me4_voice.progressive import publish_native

FRENCH = ["Le taux de couverture des réseaux de chaleur a augmenté de 3 points entre 2020 et 2021 dans la région.",
          "La consommation d'électricité des ménages est restée stable pour la plupart des communes du territoire.",
          "Les tarifs réglementés du gaz ont été supprimés pour les clients professionnels en 2020 et en 2023."]
ENGLISH = ["The coverage rate of the heating networks rose by three points in the region between 2020 and 2021.",
           "Household electricity use stayed stable for most of the towns in the area over the period."]


def reply(text, finish="stop"):
    return {"choices": [{"message": {"content": text}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 60, "completion_tokens": 20, "cost": 0.00004}}, 412.0


class CrossLingualTest(unittest.TestCase):
    def setUp(self):
        crosslingual._CORPORA.clear()
        crosslingual._QUERIES.clear()

    def index(self, directory, texts):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        root = Path(directory)
        for number, text in enumerate(texts):
            (root / f"page{number}.txt").write_text(text)
        publish_native(db, root, {"root": directory})
        return db

    def test_function_words_name_the_language_and_mixed_text_names_none(self):
        self.assertEqual(crosslingual.language("What is the increase in the coverage rate of the networks?"), "en")
        self.assertEqual(crosslingual.language("Quelle est la hausse du taux de couverture des réseaux ?"), "fr")
        self.assertIsNone(crosslingual.language("Corvane permit 2021"))
        self.assertIsNone(crosslingual.language("the le", minimum=1))  # a tie names no language

    def test_a_question_in_the_corpus_language_is_retrieved_as_asked_without_a_model_call(self):
        with TemporaryDirectory() as directory, closing(self.index(directory, ENGLISH)) as db, \
                patch("me4_voice.openrouter.post", side_effect=AssertionError("no call")):
            self.assertEqual(crosslingual.corpus_language(db), "en")
            question = "How did the coverage rate of the heating networks change?"
            self.assertEqual(crosslingual.retrieval_query(db, question), (question, None))
        with TemporaryDirectory() as directory, closing(self.index(directory, FRENCH)) as db, \
                patch("me4_voice.openrouter.post", side_effect=AssertionError("no call")):
            self.assertEqual(crosslingual.retrieval_query(db, "Corvane permit 2021"), ("Corvane permit 2021", None))

    def test_an_english_question_over_french_pages_is_retrieved_in_french(self):
        question = "Calculate the increase in the coverage rate of district heating networks between 2020 and 2021."
        with TemporaryDirectory() as directory, closing(self.index(directory, FRENCH)) as db, \
                patch("me4_voice.openrouter.post",
                      return_value=reply("Hausse du taux de couverture des réseaux de chaleur entre 2020 et 2021")) as post:
            self.assertEqual(crosslingual.corpus_language(db), "fr")
            evidence, index, _ = retrieve_evidence(db, question)
            self.assertIn("réseaux de chaleur", evidence[0]["text"])
            note = index["retrieval_query"]
            self.assertEqual((note["language"], note["usage"]["cost"]), ("fr", 0.00004))
            body = post.call_args.args[0]
            self.assertIn("French", body["messages"][0]["content"])
            self.assertEqual(body["messages"][1]["content"][0]["text"], question)  # only the question is sent
            self.assertNotIn("response_format", body)
            retrieve_evidence(db, question)  # the same question again reuses the translation
            self.assertEqual(post.call_count, 1)
            _, warm, _ = retrieve_evidence(db, "warm up", translate=False)
            self.assertNotIn("retrieval_query", warm)
            self.assertEqual(post.call_count, 1)

    def test_a_failed_or_unusable_translation_retrieves_with_the_question(self):
        question = "What happened to regulated gas tariffs for business customers?"
        with TemporaryDirectory() as directory, closing(self.index(directory, FRENCH)) as db:
            with patch("me4_voice.openrouter.post", side_effect=RuntimeError("OpenRouter request failed")):
                self.assertEqual(crosslingual.retrieval_query(db, question),
                                 (question, {"language": "fr", "error": "RuntimeError"}))
            with patch("me4_voice.openrouter.post", return_value=reply("Tarifs", finish="length")):
                self.assertEqual(crosslingual.retrieval_query(db, question)[0], question)
            with patch("me4_voice.openrouter.post", return_value=reply("x " * 200)):
                text, note = crosslingual.retrieval_query(db, question)
                self.assertEqual((text, note["error"]), (question, "unusable_translation"))
            with patch.dict(os.environ, {"ME4_CROSSLINGUAL_RETRIEVAL": "0"}), \
                    patch("me4_voice.openrouter.post", side_effect=AssertionError("no call")):
                self.assertEqual(crosslingual.retrieval_query(db, question), (question, None))

    def test_a_mixed_corpus_has_no_language(self):
        with TemporaryDirectory() as directory, closing(self.index(directory, FRENCH[:2] + ENGLISH)) as db:
            self.assertIsNone(crosslingual.corpus_language(db))


if __name__ == "__main__":
    unittest.main()
