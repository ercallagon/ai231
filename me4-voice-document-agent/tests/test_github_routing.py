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
