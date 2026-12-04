import sqlite3

import pytest

from me4_voice import analysis, relations, tables
from me4_voice.__main__ import VISUAL_QUESTION


@pytest.fixture
def shops(tmp_path):
    db = sqlite3.connect(":memory:")
    tables.ensure_schema(db)
    for name, prices in (("North Depot", ("10", "4.50")), ("South Depot", ("9", "5"))):
        source = tmp_path / f"{name}.csv"
        source.write_text(f"Product Name,Unit Price\nCedar Soap 90g,{prices[0]}\nOak Tea 25s,{prices[1]}\n")
        tables.store(db, str(source), analysis.sha256(source.read_bytes()).hexdigest(),
                     tables.file_tables(source, source.read_bytes()), lambda *_, n=name: n)
    return db


def test_a_basket_is_totalled_with_quantities_and_saving(shops):
    found = analysis.basket(shops, "Which store is cheaper for two Cedar Soap 90g plus one Oak Tea 25s?")
    assert found["status"] == "answered"
    assert "24.5 at North Depot.csv, 23 at South Depot.csv" in found["answer"] and "saving 1.5" in found["answer"]


@pytest.mark.parametrize("question", [
    "Which store is cheaper for one Cedar Soap 90g plus one Elm Jam 5kg?",
    "Which store is cheaper for one Elm Jam 5kg and one Cedar Soap 90g?",
    "Which store is cheaper for Cedar Soap 90g and Elm Jam?"])
def test_a_partial_basket_is_refused(shops, question):
    assert analysis.basket(shops, question)["reason"] == "basket_item_unmatched"


def test_an_unrelated_indexed_table_does_not_disable_basket_math(shops, tmp_path):
    source = tmp_path / "Stock Sheet.csv"
    source.write_text("Branch,Units\nSilverbay,8\nElm,3\nCedar,9\n")
    data = source.read_bytes()
    tables.store(shops, source, analysis.sha256(data).hexdigest(), tables.file_tables(source, data),
                 lambda *_: "stock-sheet")
    result = analysis.basket(shops, "Which store is cheaper for two Cedar Soap 90g plus one Oak Tea 25s, "
                                   "and what is the saving?")
    assert result["status"] == "answered"
    assert "24.5 at North Depot.csv, 23 at South Depot.csv" in result["answer"]
    assert "saving 1.5" in result["answer"]


def test_a_question_without_named_items_is_left_to_the_planner(shops):
    assert analysis.basket(shops, "How many products are cheaper at South Depot?") is None


def requirement_index(tmp_path, pages):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE evidence (path TEXT, locator TEXT, text TEXT)")
    for n, text in enumerate(pages, 1):
        db.execute("INSERT INTO evidence VALUES (?,?,?)", (str(tmp_path / "plan.pdf"), f"page {n}", text))
    return db


def test_a_prerequisite_chain_is_followed_across_pages(tmp_path, monkeypatch):
    monkeypatch.setattr(relations, "source_current", lambda row: True)
    head = "Code\nTitle\nUnits\nPre-requisite(s)\n"
    db = requirement_index(tmp_path, [head + "ZZ 101\nBasics\n3\nNone",
                                      head + "ZZ 201\nMiddle\n3\nZZ 101",
                                      head + "ZZ 301\nTop\n3\nZZ 201",
                                      "Appendix\nZZ 301\n3\nA description."])
    found = relations.prerequisite_chain(db, "What is the full prerequisite chain for ZZ 301?")
    assert found["status"] == "answered" and "ZZ 101, ZZ 201" in found["answer"]
    assert [s["locator"] for s in found["sources"]] == ["page 3", "page 2", "page 1"]
    broken = requirement_index(tmp_path, [head + "ZZ 301\nTop\n3\nZZ 201"])
    assert relations.prerequisite_chain(broken, "Give the whole prerequisite chain for ZZ 301")["status"] == "abstained"


def test_a_place_name_is_not_a_drawn_shape():
    assert not VISUAL_QUESTION.search("Who manages the Ozamiz Square branch?")
    assert VISUAL_QUESTION.search("How many squares are there?") and VISUAL_QUESTION.search("Squares: how many?")


def add_prices(db, tmp_path, name, rows):
    source = tmp_path / f"{name}.csv"
    source.write_text("Product Name,Unit Price\n" + rows)
    data = source.read_bytes()
    tables.store(db, source, analysis.sha256(data).hexdigest(), tables.file_tables(source, data), lambda *_: name)


ASK = "Which store is cheaper for two Cedar Soap 90g plus one Oak Tea 25s, and what is the saving?"


def test_an_unrelated_third_price_table_does_not_hand_the_basket_to_the_planner(shops, tmp_path):
    add_prices(shops, tmp_path, "Supplier List", "Steel Nail 5kg,3\n")
    assert "saving 1.5" in analysis.basket(shops, ASK)["answer"]


def test_a_third_store_with_the_same_items_asks_which_two(shops, tmp_path):
    add_prices(shops, tmp_path, "East Depot", "Cedar Soap 90g,8\n")
    assert analysis.basket(shops, ASK)["reason"] == "basket_workbooks_unclear"
    named = analysis.basket(shops, "Comparing North Depot and South Depot, " + ASK)
    assert "saving 1.5" in named["answer"]


@pytest.mark.parametrize("question", [
    "Price a basket of 2 × Cedar Soap 90g, 1 × Oak Tea 25s separately at North Depot and South Depot.",
    "Compare the basket of 2× Cedar Soap 90g plus 1× Oak Tea 25s at North Depot and South Depot.",
])
def test_quantity_multiplication_sign_preserves_exact_basket(shops, question):
    result = analysis.basket(shops, question)
    assert result["status"] == "answered"
    assert "24.5 at North Depot.csv, 23 at South Depot.csv" in result["answer"]
    assert "saving 1.5" in result["answer"]
