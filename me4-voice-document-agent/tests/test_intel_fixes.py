"""Failures seen in the 2026-12-04 qualification pass, rebuilt on synthetic data."""

import pytest

from me4_voice import analysis, tables, visual


def test_empty_filter_value_tests_for_blank_cells():
    assert tables.matches(None, "text", "eq", "") and not tables.matches("x", "text", "eq", "")
    assert tables.matches("x", "text", "ne", "") and not tables.matches(None, "text", "ne", "")
    assert not tables.matches(None, "text", "eq", "x") and tables.matches(None, "text", "ne", "x")


def test_both_stores_resolves_only_with_exactly_two_workbooks():
    two = [{"path": "/x/Cedar Outfitters.xlsx"}, {"path": "/x/Sable Mercantile.xlsx"}]
    for question in ("Which products are sold by both stores?", "Which store is cheaper for both items together?"):
        assert analysis.cross_sources(two, question) == {t["path"] for t in two}
        assert not analysis.cross_sources([*two, {"path": "/x/Third.xlsx"}], question)
    assert not analysis.cross_sources(two, "Did both teams agree?")


def test_conditions_between_columns_are_sent_to_the_analysis_planner():
    assert analysis.COMPUTED.search("How many items have shelf plus backroom stock below their reorder level?")
    assert analysis.COMPUTED.search("Which department in the list has the highest total value?")
    assert not analysis.COMPUTED.search("How many items cost more than 50?")


def test_a_box_is_named_by_the_words_its_label_opens_with():
    label = "Dean, School of Forestry Dr. A. Example, Ph.D."
    assert visual.names_box(label, "Which chairs report to the Dean of the School of Forestry?")
    assert not visual.names_box(label, "Which school offers forestry?")
    assert visual.RELATION_QUESTION.search("Give the reporting line for that chair.")
    assert visual.EXPLICIT_RELATION_DIAGRAM.search("According to the organization chart, who leads?")


def test_a_plan_that_drops_a_stated_condition_is_refused():
    question = "Export the items whose stock is below the reorder level"
    with pytest.raises(analysis.Refused):
        analysis.check_condition({"abstain": False, "filters": []}, question)
    analysis.check_condition({"abstain": False, "filters": [{"column": "gap"}]}, question)
    analysis.check_condition({"abstain": False, "filters": []}, "List every item with its stock")
