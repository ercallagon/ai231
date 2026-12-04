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
