"""Production voice-turn replay with deterministic public sources and loopback GitHub."""
import asyncio
from unittest.mock import patch

import pytest

import test_github_task as fixtures
from me4_voice import github_task, jobs, openrouter, research, research_publication, voice_server


@pytest.fixture
def rig(tmp_path):
    case = fixtures.GitHubTaskTests()
    case.setUp()
    voice = voice_server.VoiceApp(str(tmp_path / "documents.sqlite"))
    voice.jobs_db = case.db
    voice.conversations.close()
    voice.conversations = voice_server.Conversations(case.db)
    stamp = research.now().date().isoformat()
    sources = [{"url": f"https://lab.example/releases/project{suffix}", "quote": f"The lab released Project V{suffix} today.",
                "published_date": stamp, "date": stamp} for suffix in ("", "-audio", "-vision")]
    with (
        patch("me4_voice.agent.web_available", return_value=True),
        patch.object(openrouter, "request_completion", side_effect=AssertionError("Unexpected model routing")),
        patch.object(research, "gather", return_value={"evidence": [], "usage": {}}) as gather,
        patch.object(research, "select", return_value=({"status": "answered", "sources": sources, "as_of": stamp}, 1, None)),
    ):
        def turn(question, conversation="a" * 32):
            return asyncio.run(voice.agent_turn(question, conversation=conversation))
        def work(reply):
            case.job_id = reply["task"]["id"]
            return case.run_worker(fixtures.Planner())
        yield case, turn, work, gather
    voice.conversations.close()
    case.tearDown()


def test_one_shot_general_primary_sources_and_spoken_name(rig):
    case, turn, work, gather = rig
    reply = turn("Research this week's deep learning news using public primary sources and publish "
                 "the cited summary to a new public GitHub repository named Deep Learning Weekly.")
    assert reply["task"]["status"] == "queued", reply
    progress = turn("How’s that research going? What step is it on?")
    assert progress["tasks"][0]["id"] == reply["task"]["id"]
    completed = work(reply)
    assert completed["status"] == "completed", completed["error"]
    assert not completed.get("approval")
    assert gather.call_args.args[1] == ()
    repo = "swift-test/deep-learning-weekly"
    assert not case.fake.repos[repo]["private"]
    receipt = completed["result"]["receipts"][0]
    assert receipt["repository"] == repo and receipt["branch"] == "main"
    file = receipt["files"][0]
    assert file["path"] == "report.md"
    blob = case.fake.files_at(repo, receipt["commit"])["report.md"]
    assert b"https://lab.example/releases/project" in case.fake.blobs[blob]
    follow = turn("Has that research been published? Give me the repository, branch, commit and URL.")
    assert follow["tasks"][0]["id"] == completed["id"]
    assert all(x in follow["answer"] for x in (repo, "main", receipt["commit"], file["url"]))


def test_spoken_approval_rejection_and_branch(rig):
    case, turn, work, _ = rig
    question = ("Investigate public database releases, then publish a Markdown report to a new public GitHub "
                "repository named Data Release Watch on branch notes as reports/week.md. Ask me for approval.")
    reply = turn(question)
    pending = work(reply)
    assert pending["status"] == "awaiting_approval", pending
    assert not case.fake.writes()
    # A different conversation has no authority over this durable plan.
    other = turn("Ask me for approval", "b" * 32)
    assert not other.get("task") and not case.fake.writes()
    assert turn("Yes")["tasks"][0]["id"] == pending["id"]
    complete = work(reply)
    assert complete["status"] == "completed", complete["error"]
    assert "reports/week.md" in case.fake.files_at("swift-test/data-release-watch", "notes")
    assert "reports/week.md" not in case.fake.files_at("swift-test/data-release-watch")
    second = turn(question.replace("Data Release Watch", "Rejected Watch"))
    held = work(second)
    assert held["status"] == "awaiting_approval"
    before = list(case.fake.writes())
    assert turn("No thanks")["tasks"][0]["status"] == "cancelled"
    assert case.fake.writes() == before


def test_rehearsal_split_approval_failure_cannot_start_other_work(rig):
    case, turn, work, _ = rig
    reply = turn("Research this week's deep learning development using public primary sources include dates "
                 "and source links then publish the markdown summary to a new public GitHub repository named "
                 "testing for Swift.")
    assert not reply.get("task"),reply
    ask = turn("Ask me for approval.")
    assert not ask.get("task")
    assert not turn("Yes.").get("task")
    assert jobs.overview(case.db) == [] and not case.fake.writes()


def test_rehearsal_past_tense_is_clarified_without_write(rig):
    case, turn, _, _ = rig
    reply = turn("Researched this week's deep learning news and published the summary to a new public GitHub "
                 "repository named Deep Learning Weekly.")
    assert reply["reason"] == "publication_intent_unclear"
    assert not jobs.overview(case.db) and not case.fake.writes()


def test_correct_pending_destination_preserves_scope(rig):
    case, turn, work, _ = rig
    first = turn("Find this week's compiler releases and publish to a new public GitHub repository named "
                 "Compiler Brief on branch reports as notes/week.md. Wait for my approval.")
    before = work(first)
    assert before["status"] == "awaiting_approval", before
    revised = turn("Actually, use the repository Build News instead.")
    assert jobs.get(case.db, before["id"])["status"] == "cancelled"
    assert not case.fake.writes()
    pending = work(revised)
    assert pending["status"] == "awaiting_approval"
    target = pending["approval"]["plan"]["destination"]
    assert target["repository"] == "swift-test/build-news" and target["branch"] == "reports"
    assert not target["private"]
    assert pending["approval"]["plan"]["operations"][-1]["arguments"]["files"][0]["path"] == "notes/week.md"


@pytest.mark.parametrize("target", [
    "a new public GitHub repository named Alpha or Beta",
    "GitHub repository team/alpha or repository team/beta",
    "a new public GitHub repository named alpha as notes/result.pdf",
    "a new public GitHub repository named alpha/../beta",
    "a new public GitHub repository named alpha on branch refs/package.lock",
    "a new public GitHub repository named Alpha, Beta",
])
def test_invalid_or_ambiguous_scope_never_enters_queue(rig, target):
    case, turn, _, _ = rig
    response = turn(f"Research recent public audio releases and publish the report to {target}.")
    assert response["status"] == "abstained" and not response.get("task"), response
    assert not jobs.overview(case.db) and not case.fake.writes()


def test_explicit_domain_shortfall_never_claims_success(rig):
    case, turn, work, gather = rig
    reply = turn("Research this week's deep learning developments. On rcv.org, then publish the markdown "
                 "summary to a new public GitHub repository named deep learning.")
    with patch.object(research, "select", return_value=({"status": "abstained", "sources": []}, 1, None)):
        failed = work(reply)
    assert failed["status"] == "failed" and not case.fake.writes()
    assert gather.call_args.args[1] == ("rcv.org",)
    status = turn("And verify the published report before telling me it's done.")
    assert status["tasks"][0]["id"] == failed["id"]
    assert "failed" in status["answer"] and "Verified" not in status["answer"]


def test_ambiguous_research_destination_can_be_corrected_in_next_turn(rig):
    case, turn, work, _ = rig
    first = turn("Research public compiler updates and publish to a new public GitHub repository "
                 "named Alpha or Beta on branch notes as week.md.")
    assert first["status"] == "abstained"
    reply = turn("Actually use repository Compiler Digest instead.")
    assert reply["task"]["status"] == "queued", reply
    job = work(reply)
    assert job["status"] == "completed", job["error"]
    assert set(case.fake.repos) == {"swift-test/compiler-digest"}


def test_confirmation_cannot_select_an_older_pending_plan(rig):
    case, turn, work, _ = rig
    hold = turn("Research current browser updates and publish to a new public GitHub repository named "
                "Browser Watch. Ask for approval.")
    assert work(hold)["status"] == "awaiting_approval"
    new = turn("Research current compiler updates and publish to a new public GitHub repository named "
               "Compiler Watch.")
    confirmation = turn("Yes")
    assert confirmation["reason"] == "no_pending_approval"
    assert jobs.get(case.db, hold["task"]["id"])["status"] == "awaiting_approval"
    assert jobs.get(case.db, new["task"]["id"])["status"] == "queued"
    assert not case.fake.writes()


def test_read_back_failure_has_no_publication_receipt(rig):
    case, turn, work, _ = rig
    reply = turn("Look into this week's database releases and publish to a new public GitHub "
                 "repository named database-roundup.")
    with patch.object(github_task.GitHub, "committed_bytes", return_value=b"different bytes"):
        job = work(reply)
    assert job["status"] in {"failed", "interrupted"}, job
    assert job["error"]["code"] == "push_unverified"
    assert not job["result"]
    follow = turn("Has that report been published?")
    assert "Verified" not in follow["answer"]


def test_existing_repository_non_default_branch_and_path(rig):
    case, turn, work, _ = rig
    name = "swift-test/engineering"
    repo = case.fake.add_repo(name, private=False)
    initial = repo["refs"]["main"]
    repo["refs"]["briefs"] = initial
    reply = turn("Research recent public compiler releases and publish the report as reports/compiler.md to public GitHub repository "
                 "swift-test slash engineering on branch briefs.")
    done = work(reply)
    assert done["status"] == "completed", done["error"]
    assert repo["refs"]["main"] == initial
    assert "reports/compiler.md" in case.fake.files_at(name, "briefs")
    assert "reports/compiler.md" not in case.fake.files_at(name)
    assert all(method != "POST" or path != "/user/repos" for method, path in case.fake.writes())


@pytest.mark.parametrize("question, expected", [
    ("I want you to research new audio releases, then put a markdown summary in a new public repository called Audio "
     "Watch, in a folder called weekly notes, as audio summary.", ("audio-watch", "", "weekly-notes/audio-summary.md")),
    ("Look up audio releases and publish the findings to the repository alpha on a new branch called nightly reports.",
     ("alpha", "nightly-reports", "report.md")),
    ("Research audio codec releases and publish it to a new public repo, pick whatever name and file name you like.",
     ("swift-audio-codec-releases-brief", "", "report.md")),
])
def test_natural_publication_wording(question, expected):
    found = research_publication.scope(question)
    assert (found["repository"], found["branch"], found["path"]) == expected


def test_only_side_branch_writes_in_conversation_repositories_skip_voice_approval():
    request = {"origin": "voice", "context_repositories": ["me/demo"],
               "instruction": "In the repository me/demo, create a new branch called synthetic-demo and add a file."}
    facts = {"repositories": {"me/demo": {"default_branch": "main"}}}
    plan = lambda op="write_files", repo="me/demo", branch="synthetic-demo": {
        "operations": [{"op": op, "repository": repo, "arguments": {"branch": branch}}]}
    assert not github_task.needs_approval(plan(), request, facts)
    for held in (plan(branch="main"), plan(branch="other"), plan(repo="me/else"), plan(op="delete_repository")):
        assert github_task.needs_approval(held, request, facts)
    assert github_task.needs_approval(plan(), request | {"context_repositories": []}, facts)


def test_farewell_and_light_colour_variants():
    from me4_voice import devices
    for said in ("Goodbye, Swift.", "Okay bye Swift", "Bye for now, Swift!", "Swift, goodbye", "Goodbye"):
        assert voice_server.session_control(said) == "end", said
    for said in ("Say goodbye to Swift in French", "Goodbye is a Swift keyword?"):
        assert voice_server.session_control(said) is None, said
    for said in ("Can you switch it to red?", "Switch the light to red.", "Could you make the LED blue please",
                 "Hey Swift, change the lamp colour to green"):
        assert devices.fast_command(said)[0] == "set_color", said
    for said in ("Switch it to Spotify", "Make it shorter", "Change it to a table"):
        assert (devices.fast_command(said) or ("",))[0] != "set_color", said
    assert devices.fast_command("Can you turn off the light?") == ("light_off", None)
