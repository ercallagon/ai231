import json

import json

import pytest

from me4_voice import agent, analysis, github_task


@pytest.mark.parametrize("question", [
    "Which store is cheaper for one A plus one B? Commit the answer to my repo demo-data.",
    "Compare both stores, export a CSV and publish it to a new GitHub repository called gaps.",
    "Give the full prerequisite chain for ZZ 301 and push it to my repository."])
def test_a_remote_write_is_never_answered_by_a_local_shortcut(question):
    assert agent.planned_analysis("/nonexistent.sqlite", question) is None


def test_a_listing_csv_for_github_is_computed_not_written_by_the_planner():
    assert analysis.wants_dataset("Create a CSV of all discontinued items and push it to my repository")
    assert not analysis.wants_dataset("Commit the file notes.csv to my repository")


def test_a_binary_artifact_is_refused_instead_of_written_as_text():
    with pytest.raises(ValueError, match="binary"):
        github_task.checked_files([{"path": "out/results.xlsx", "content": "a,b"}], "commit a workbook")


def test_typed_website_uses_the_users_full_repository_even_when_the_model_drops_it():
    submitted = []
    question = ("Build a static website. Keep existing repository files intact. "
                "Publish it to GitHub Pages in the existing public repository octo/warehouse.")
    result = agent.start_task({"instruction": question, "goal": "Build an index page",
                               "publish": True, "edit": False, "repository": "index-site"},
                              lambda task: submitted.append(task) or
                              {"id": "st-synthetic", "kind": "site_task", "status": "queued"})
    assert result["task"]["kind"] == "site_task"
    assert submitted[0]["repository"] == "octo/warehouse"


def test_public_input_does_not_make_a_new_repository_public():
    args = {"name": "fixture", "private": False}
    operation = {"op": "create_repository", "repository": "fixture", "arguments": json.dumps(args)}
    request = github_task.validate_request({"instruction": "Create a repository called fixture with public data."})
    plan = github_task.checked_plan({"operations": [operation]}, request, "me", {})
    assert plan["operations"][0]["arguments"]["private"] is True
    request["instruction"] = "Create a public GitHub repository named fixture."
    assert github_task.checked_plan({"operations": [operation]}, request, "me", {})["operations"][0]["arguments"][
        "private"] is False


def plan_for(instruction, *operations):
    facts = {"repositories": {f"me/{n}": {"exists": True, "default_branch": "main"} for n in ("sales-demo", "report")}}
    return github_task.checked_plan(
        {"summary": "s", "operations": [{"op": o, "repository": r, "arguments": json.dumps(a)} for o, r, a in operations]},
        github_task.validate_request({"instruction": instruction, "origin": "typed"}), "me", facts)


def write(branch):
    return {"branch": branch, "message": "m", "files": [{"path": "notes.md", "content": "x"}]}


NOTES = "Commit notes.md with the weekly report to my repository sales-demo on branch review-notes."


def test_the_stated_repository_and_branch_are_kept():
    assert plan_for(NOTES, ("write_files", "sales-demo", write("review-notes")))["operations"]


@pytest.mark.parametrize("operations", [
    [("write_files", "sales-demo", write(""))],
    [("write_files", "sales-demo", write("main"))],
    [("write_files", "report", write("review-notes"))],
    [("create_repository", "weekly", {"name": "weekly"}), ("write_files", "weekly", write("review-notes"))]])
def test_a_plan_cannot_swap_the_stated_destination(operations):
    with pytest.raises(ValueError):
        plan_for(NOTES, *operations)


def test_a_word_from_the_instruction_cannot_replace_the_new_repository_name():
    with pytest.raises(ValueError):
        plan_for("Create a repository called alpha-store and commit notes.md with the report there.",
                 ("create_repository", "report", {"name": "report"}))


@pytest.mark.parametrize("instruction", [
    "Commit notes.md to the repository containing my sales-demo notes",
    "Commit notes.md to sales-demo on the default branch"])
def test_ordinary_wording_is_not_mistaken_for_a_destination(instruction):
    assert plan_for(instruction, ("write_files", "sales-demo", write("")))["operations"]
