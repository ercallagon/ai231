"""Cited reports committed by a GitHub task (offline: loopback GitHub double, scripted model replies)."""

from contextlib import closing
import json
import sqlite3
from zipfile import ZipFile
from unittest.mock import patch

from me4_voice import agent, agent_loop, github_task, jobs, openrouter, report
from me4_voice.agent_loop import figures, magnitudes, with_conversions
from test_github_task import GitHubTaskTests, Planner

EVIDENCE = [{"id": "E-1", "path": "/private/originals/plan.md", "locator": "lines 4–4",
             "quote": "The Q4 target is EUR 11.0 million."}]
ASK = "Create a public repository named notes-report and commit a report.md from my documents."


def replies(*values):
    queue = list(values)

    def request(prompt, content, name, schema, max_tokens=1024, **_):
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(queue.pop(0))}}]}, 1.0
    return patch.object(openrouter, "request_completion", request)


def found(*wrong, cleared=None):
    return {"findings": [*({"statement": w, "analysis": w, "unsupported": True} for w in wrong),
                         *([{"statement": cleared, "analysis": cleared, "unsupported": False}] if cleared else [])]}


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
                      found("12 should be 11.0"), {"markdown": "# R\n\nTarget EUR 11.0 million [1]."},
                      found(cleared="15.29 rounds to 15.3"))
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
                ((bad, found("wrong"), bad, found("still wrong"), bad, found("still"), bad, found("still")),
                 "report_unsupported", self.planner()),
                (({"markdown": "Claim [7]."},), "report_uncited", self.planner()),
                ((bad, found()), "plan_refused", self.planner("my own text"))):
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


def test_abbreviated_and_decimal_quantities_are_verified_whole():
    def unverified(claim, evidence="Atlas 4.2 | 5.1 (EUR million). Wren 2.3. Staff 5. Budget 12 thousand. Fund 7.5 billion."):
        return figures(claim) - with_conversions(figures(evidence) | magnitudes(evidence))
    for claim in ("EUR 5.1M", "5.1m EUR", "2.3mn", "5.1 million", "12k", "12,000", "7.5bn", "7.5 billion", "5.1kg"):
        assert unverified(claim) == set(), claim
    # Negative controls: another value, a truncated decimal, an unread integer, or a scale the evidence never states.
    for claim in ("5.9m", "999m", "51m", "5.1bn", "5.1k", "4.20001m", "12bn", "7.5k", "5.7kg"):
        assert unverified(claim), claim
    assert figures("version 1.2.3") == figures("version 1.2.3 ")  and "5" not in figures("5.1m")


def test_section_headings_and_evaluative_wording_are_enforced():
    rows = [{"path": "/d/plan.md", "locator": "Plan / Risks (lines 7-8)", "quote": "The office still has four unfilled roles."},
            {"path": "/d/deck.pptx", "locator": "slide 4", "quote": "Score Nordics: 87"}]
    assert report.section(rows[0]) == "Risks" and report.section(rows[1]) == ""
    bad = "Satisfaction remains strong [2].\nThe roles are not labeled as a risk by the source [1]."
    assert len(report.wording_issues(bad, rows)) == 3
    good = ("Four roles are unfilled, a stated risk [1].\nNo action for this risk is covered by these excerpts [1].\n"
            "Nordics scored 87 [2].")
    assert report.wording_issues(good, rows) == []
    assert report.wording_issues("Results were strong [2].", [rows[1] | {"quote": "A strong quarter"}]) == []


def test_unread_pictures_are_disclosed_in_the_published_report(tmp_path):
    deck, other = tmp_path / "deck.pptx", tmp_path / "chart.png"
    with ZipFile(deck, "w") as z:
        z.writestr("ppt/slides/_rels/slide5.xml.rels", '<R Type="http://x/relationships/image"/>')
        z.writestr("ppt/slides/_rels/slide4.xml.rels", '<R Type="http://x/relationships/chart"/>')
    other.write_bytes(b"x")
    db = tmp_path / "d.sqlite"
    with closing(sqlite3.connect(db)) as c:
        c.execute("CREATE TABLE evidence(path, locator, text)")
        c.execute("INSERT INTO evidence VALUES (?, 'slide 5', 'Defect rate by month')", (str(deck),))
        c.commit()
    gaps = report.unread_visuals(db, [{"path": str(deck), "quote": "q"}])
    assert gaps == ["deck.pptx · slide 5 (Defect rate by month): contains a picture whose contents were not read.",
                    "chart.png: this image file was not read."]
    page = report.with_sources("T [1].", [{"path": str(deck), "locator": "slide 5", "quote": "q"}], gaps)
    assert "## Visual evidence not read" in page and "slide 5 (Defect rate" in page and str(tmp_path) not in page


def test_planned_work_is_not_reported_as_under_way_or_done():
    rows = [{"path": "/d/ops.md", "locator": "Ops / Next steps (lines 2-3)",
             "quote": "Replace the north pump seals before June.\nHire two night-shift technicians."},
            {"path": "/d/ops.md", "locator": "Ops / Progress (lines 7-8)",
             "quote": "The warehouse roof repair is underway. Crews completed the dock lighting upgrade in March."},
            {"path": "/d/it.md", "locator": "page 2", "quote": "The billing system migration will move to the new vendor."}]
    for claim in ("We are replacing the north pump seals.", "Replacement of the north pump seals is underway.",
                  "The north pump seals were replaced.", "The team is hiring two night-shift technicians.",
                  "Hiring of night-shift technicians has been completed.",
                  "The billing system migration to the new vendor is in progress."):
        assert report.status_issues(claim, rows), claim
    for claim in ("Planned: replace the north pump seals before June.", "The plan is to hire two night-shift technicians.",
                  "The warehouse roof repair is underway.", "Crews completed the dock lighting upgrade.",
                  "The north pump seals have not been replaced.", "The billing system migration will move vendors.",
                  "The company is targeting a new vendor for billing system migration."):
        assert report.status_issues(claim, rows) == [], claim


def test_the_same_refusal_twice_ends_the_turn_but_a_changed_one_does_not():
    loop = agent_loop.Loop("unused.sqlite", submit=lambda task: None)
    ask = "Correct the website wording and keep report.md."
    loop.use("start_site_task", {"goal": "Show 41 units.", "publish": True, "edit": True, "repository": ""}, ask)
    loop.use("start_site_task", {"goal": "Show 57 units.", "publish": True, "edit": True, "repository": ""}, ask)
    assert not loop.stalled
    assert "website" in loop.use("start_github_task", {"goal": "x"}, ask)["error"]
    assert not loop.stalled
    loop.use("start_github_task", {"goal": "x again"}, ask)
    assert loop.stalled
