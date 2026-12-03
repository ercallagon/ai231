import json
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

from me4_voice import structural_evidence, structure_vlm as V


MARKDOWN = (
    "Table 18: Composition of inflows (in 1 000s and %), 2021-2022\n"
    "| | EU movers | | Third-country nationals | |\n| | 2021 | 2022 | 2021 | 2022 |\n"
    "| DE | 236 | 241 | 313 | 1 031 |\n| EU-27 | 762 | 860 | 1,381 | 3252 |\n"
)


def png(width=40, height=30):
    raw = b"".join(b"\x00" + b"\xff" * width * 3 for _ in range(height))
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def reply(objects, finish="stop"):
    return {"choices": [{"finish_reason": finish, "message": {"content": json.dumps({"objects": objects})}}]}, 1.0


def table(rows, title="Table 18: Composition of inflows", unit="1 000s"):
    return [{"kind": "table", "title": title, "unit": unit, "rows": rows}]


class StructureVlmTest(unittest.TestCase):
    def test_binds_printed_values_with_grouping_variants(self):
        rows, audit = V.verified_rows(table([{"label": "DE", "cells": [
            {"column": "Third-country nationals 2022", "value": "1031"},
            {"column": "EU movers 2021", "value": "236"}]}]), MARKDOWN)
        self.assertEqual(audit["kept"], 2)
        self.assertEqual(rows, ["| Table 18: Composition of inflows (1 000s) | DE | Third-country nationals 2022: 1031 |"
                                " EU movers 2021: 236 |"])

    def test_unprinted_computed_or_rounded_values_are_dropped(self):
        rows, audit = V.verified_rows(table([{"label": "DE", "cells": [
            {"column": "Third-country nationals 2022", "value": "1,031,000"},
            {"column": "EU movers 2022", "value": "934"},
            {"column": "EU movers 2021", "value": "236"}]}]), MARKDOWN)
        self.assertEqual(audit["value_rejected"], 2)
        self.assertEqual(rows, ["| Table 18: Composition of inflows (1 000s) | DE | EU movers 2021: 236 |"])

    def test_invented_labels_columns_and_titles_are_not_released(self):
        rows, audit = V.verified_rows(table([
            {"label": "Germany", "cells": [{"column": "EU movers 2021", "value": "236"}]},
            {"label": "DE", "cells": [{"column": "Number of arrivals 2021", "value": "236"}]},
            {"label": "EU-27", "cells": [{"column": "EU movers 2021", "value": "762"}]},
        ], title="Arrivals overview", unit="millions"), MARKDOWN)
        self.assertEqual(audit["label_rejected"], 2)
        self.assertEqual(rows, ["| EU-27 | EU movers 2021: 762 |"])

    def test_long_rows_split_under_the_sidecar_limit_and_keep_their_label(self):
        cells = [{"column": "EU movers 2021", "value": "236"}] * 40
        rows, _ = V.verified_rows(table([{"label": "DE", "cells": cells}]), MARKDOWN)
        self.assertGreater(len(rows), 1)
        self.assertTrue(all(len(r) <= V.MAX_ROW_CHARS and "| DE |" in r for r in rows))

    def test_gate_needs_a_table_or_numbered_figure(self):
        self.assertTrue(V.gated(MARKDOWN))
        self.assertTrue(V.gated("As Figure 3 shows, the trend rose."))
        self.assertFalse(V.gated("Plain prose with 12 numbers but no table."))

    def test_sidecar_round_trips_through_the_existing_reader_with_digests(self):
        pixels = png()
        objects = table([{"label": "DE", "cells": [{"column": "EU movers 2021", "value": "236"}]}])
        record, audit, _ = V.extract("doc__p1", MARKDOWN, pixels, request=lambda body, timeout: reply(objects))
        self.assertEqual(record["size"], [40, 30])
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / "doc__p1.png"
            image.write_bytes(pixels)
            (Path(folder) / "doc__p1.json").write_text(json.dumps(record))
            lines = structural_evidence.cached_page(Path(folder) / "doc__p1.json", "doc__p1", MARKDOWN, image)
            self.assertEqual(lines, ("| Table 18: Composition of inflows (1 000s) | DE | EU movers 2021: 236 |",))
            changed = structural_evidence.cached_page(Path(folder) / "doc__p1.json", "doc__p1", MARKDOWN + "x", image)
            self.assertIsNone(changed)

    def test_cut_off_or_invalid_replies_emit_nothing(self):
        cut = V.extract("doc__p1", MARKDOWN, png(), request=lambda body, timeout: reply([], finish="length"))
        self.assertIsNone(cut[0])
        bad = V.extract("doc__p1", MARKDOWN, png(), request=lambda body, timeout: (
            {"choices": [{"finish_reason": "stop", "message": {"content": "not json"}}]}, 1.0))
        self.assertIsNone(bad[0])

    def test_invented_column_words_are_dropped_only_when_the_printed_rest_stays_unique(self):
        rows, audit = V.verified_rows(table([{"label": "DE", "cells": [
            {"column": "Number (1 000s) 2021", "value": "236"},
            {"column": "Share (1 000s) 2021", "value": "313"},
            {"column": "Count of EU movers 2022", "value": "241"}]}]), MARKDOWN)
        self.assertEqual(audit["label_stripped"], 1)
        self.assertEqual(rows, ["| Table 18: Composition of inflows (1 000s) | DE | of EU movers 2022: 241 |"])

    def test_question_relevant_rows_win_the_shared_budget_in_source_order(self):
        from me4_voice import index
        page_rows = [("p1", [f"| Table 1 | Row {i} | Nationals: {i} |" for i in range(30)]),
                     ("p2", ["| Table 2 | DE | Outflow 2022: 97 |", "| Table 2 | FR | Outflow 2022: 50 |"])]
        question = "What was Germany's outflow in 2022?"
        chosen = structural_evidence.select_rows(question, page_rows, 200, {"p2": {"DE": "Germany"}},
                                                 index.question_tokens(question))
        self.assertEqual(chosen["p2"], ["| Table 2 | DE | Outflow 2022: 97 |", "| Table 2 | FR | Outflow 2022: 50 |"])
        self.assertNotIn("p1", chosen)
        self.assertEqual(structural_evidence.select_rows("2022?", page_rows, 200, {}, ["2022"]), {})

    def test_titles_with_unprinted_numbers_are_dropped(self):
        rows, _ = V.verified_rows(table([{"label": "DE", "cells": [{"column": "EU movers 2021", "value": "236"}]}],
                                        title="Table 18: Composition of inflows 2024"), MARKDOWN)
        self.assertEqual(rows, ["| (1 000s) | DE | EU movers 2021: 236 |"])

    def test_novelty_gate_keeps_only_bindings_missing_from_markdown_table_rows(self):
        markdown = ("Client Distributor Manufacturing Dreams Market Asset management Planning\n"
                    "| | 2021 | 2022 |\n| DE | 313 | 1 031 |\nGermany grew to 75% in prose.\n")
        rows = ["| Figure 1 | Manufacturing | Capabilities: Asset management |",
                "| Table 18 | DE | Third-country nationals 2022: 1031 | 2021: 313 |",
                "| Table 18 | DE | Share 2022: 75% |",
                "| Figure 2 | Germany | 2022: 75% |"]
        self.assertEqual(structural_evidence.novel_rows(rows, markdown),
                         [rows[0], rows[2], rows[3]])


if __name__ == "__main__":
    unittest.main()
