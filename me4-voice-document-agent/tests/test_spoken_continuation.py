"""A long written document answer through agent.turn, spoken by its verified lead; "continue" reads the rest from the
conversation (no model call), so a listener without a screen hears every sentence once. Model calls are doubles."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from me4_voice import agent, cited, openrouter
from me4_voice.conversation import Conversations
from me4_voice.index import ingest

CONVERSATION = "0123456789abcdef0123456789abcdef"
STEPS = [f"Step {n}: the operator checks valve {n} and records its pressure in the restart log." for n in range(1, 13)]


class SpokenContinuationTurnTest(unittest.TestCase):
    def test_lead_then_continue_until_the_whole_answer_is_heard(self):
        try:
            from me4_voice import voice_server
        except ImportError:
            self.skipTest("voice requirements not installed")
        with TemporaryDirectory() as directory:
            docs = Path(directory) / "docs"
            docs.mkdir()
            (docs / "Lumen handbook.md").write_text("# Restart procedure\n\n" + "\n".join(STEPS) + "\n")
            db = Path(directory) / "documents.sqlite"
            with closing(sqlite3.connect(db)) as connection:
                ingest(connection, docs)

            def write(prompt, content, *args, **options):
                lines = content[0]["text"].splitlines()
                reply = " ".join(f"{step} [{next(l.split(']')[0][1:] for l in lines if step in l)}]." for step in
                                 (s.rstrip('.') for s in STEPS))
                return {"choices": [{"finish_reason": "stop", "message": {"content": reply}}], "usage": {}}, 1.0

            def route(prompt, content, name, schema, **options):
                reply = {"route": "documents", "answer": "", "document_query": "Lumen restart procedure",
                         "web_clause": 0, "web_subject": ""}
                return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(reply)}}]}, 1.0

            conversations, question = Conversations(), "Explain the whole Lumen restart procedure step by step."
            with patch.object(openrouter, "request_text", side_effect=write), \
                    patch.object(openrouter, "request_completion", side_effect=route):
                first = agent.turn(db, question, web=False)
            self.assertEqual((first["status"], first["route"]), ("answered", "documents"))
            self.assertEqual(first["answer"], " ".join(STEPS), "the whole verified answer is kept and shown")
            lead = voice_server.spoken(first)
            self.assertIn(cited.MORE, lead)
            self.assertLess(len(lead.split()), 80)
            conversations.record(CONVERSATION, "r0", question, first)
            heard = [lead]
            with patch.object(openrouter, "request_text", side_effect=AssertionError("no model call")), \
                    patch.object(openrouter, "request_completion", side_effect=AssertionError("no model call")):
                for n in range(1, 6):
                    reply = agent.turn(db, "continue", history=conversations.history(CONVERSATION), web=False)
                    self.assertEqual((reply["route"], reply["status"]), ("continue", "answered"))
                    heard.append(voice_server.spoken(reply))
                    conversations.record(CONVERSATION, f"r{n}", "continue", reply)
                    if reply["answer"].endswith("That is the whole answer."):
                        break
            said = [s for part in heard for s in cited.parts(part)[0] if s.startswith("Step")]
            self.assertEqual(said, STEPS)
