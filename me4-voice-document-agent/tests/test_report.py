"""Cited reports committed by a GitHub task (offline: loopback GitHub double, scripted model replies)."""

import json
from unittest.mock import patch

from me4_voice import agent, github_task, jobs, openrouter, report
from test_github_task import GitHubTaskTests, Planner

EVIDENCE = [{"id": "E-1", "path": "/private/originals/plan.md", "locator": "lines 4–4",
             "quote": "The Q4 target is EUR 11.0 million."}]
ASK = "Create a public repository named notes-report and commit a report.md from my documents."


def replies(*values):
    queue = list(values)

    def request(prompt, content, name, schema, max_tokens=1024, **_):
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(queue.pop(0))}}]}, 1.0
    return patch.object(openrouter, "request_completion", request)


class ReportTaskTests(GitHubTaskTests):
    def go(self, planner, *values):
        self.job_id = jobs.submit_task(self.db, github_task.KIND, {"instruction": ASK, "origin": "typed",
                                                                   "evidence": EVIDENCE})
        with replies(*values):
            return self.run_worker(planner)

    def planner(self, content=report.PLACEHOLDER):
        return Planner(("create_repository", "notes-report", {"name": "notes-report", "private": False}),
                       ("write_files", "notes-report", {"files": [{"path": "report.md", "content": content}]}))

    def test_the_reviewed_report_is_committed_with_swifts_own_sources(self):
        job = self.go(self.planner(), {"markdown": "# R\n\nTarget EUR 12 million [1]."},
                      {"issues": ["12 should be 11.0"]}, {"markdown": "# R\n\nTarget EUR 11.0 million [1]."},
                      {"issues": []})
        self.assertEqual(job["status"], "completed", job["error"])
        text = self.fake.files_at("swift-test/notes-report")["report.md"]
        text = self.fake.blobs[text].decode()
        self.assertTrue(text.startswith(report.MARKER))
        self.assertIn("**[1]** plan.md · lines 4–4", text)
        self.assertNotIn("/private/", text)
        self.assertTrue(job["result"]["report"]["revised"])

    def test_unsupported_claims_unknown_citations_and_model_written_files_publish_nothing(self):
        bad = {"markdown": "Target EUR 12 million [1]."}
        for values, code, planner in (
                ((bad, {"issues": ["wrong"]}, bad, {"issues": ["still wrong"]}, bad, {"issues": ["still"]}),
                 "report_unsupported", self.planner()),
                (({"markdown": "Claim [7]."},), "report_uncited", self.planner()),
                ((bad, {"issues": []}), "plan_refused", self.planner("my own text"))):
            job = self.go(planner, *values)
            self.assertEqual((job["status"], job["error"]["code"]), ("failed", code))
        self.assertNotIn("swift-test/notes-report", self.fake.repos)


del GitHubTaskTests


def test_a_report_from_named_documents_is_recognized():
    assert report.OWN_DOCUMENTS.search("From my Harbourline documents, write a report")
    assert not report.OWN_DOCUMENTS.search("Open an issue asking for my report")


def test_building_a_website_after_a_document_lookup_needs_no_web_source():
    ask = "From my documents, look up Q3 revenue in one search, then build a website and publish it."
    assert agent.site_dependencies(ask) == {"documents"}
    assert agent.site_dependencies("Check the vendor website, then build a page.") == set()
    assert "web" in agent.site_dependencies("Search the web for prices, then build a website.")
