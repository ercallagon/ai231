"""Speech drops file-name punctuation and citation markers; the cited sources stay exact."""

from copy import deepcopy

from me4_voice.voice_server import speakable_quote, spoken, spoken_locator, spoken_name


def test_spoken_labels_are_clean_and_sources_stay_exact():
    result = {"status": "answered", "answer": "The total in 03__stores___ledger_v2.xlsx is 40 units [S1, S2].",
              "sources": [{"path": "/d/03__stores___ledger_v2.xlsx", "locator": "Q3__Actuals / rows 2–3"}]}
    original = deepcopy(result)

    said = spoken(result)

    assert said == ("The total in stores ledger v2 is 40 units. "
                    "That is from stores ledger v2, Q3 Actuals, rows 2–3.")
    assert result == original


def test_markers_and_extensions_without_touching_ordinary_text():
    assert speakable_quote("Rose [1][2] then fell [I1; I2].") == "Rose then fell."
    assert speakable_quote("Version 3.12 runs [2020 to 2025] at example.org.") == (
        "Version 3.12 runs [2020 to 2025] at example.org.")
    assert speakable_quote("See https://example.org/a_b/report.pdf today.") == (
        "See https://example.org/a_b/report.pdf today.")
    assert spoken_name("/d/site__notes.docx.pdf") == "site notes"
    assert spoken_name("/d/minutes [2].pdf") == "minutes"
    assert spoken_locator("slide 2") == "slide 2"
