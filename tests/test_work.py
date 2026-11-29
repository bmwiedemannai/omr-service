"""Unit tests for omrpipe work: the manifest of a whole work, truth and score."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from omrpipe import work  # noqa: E402

MANIFEST = {
    "version": 1, "work": {"title": "Gloria"},
    "parts": [{"id": "Ob", "name": "Oboe", "clef": "G2"}, {"id": "S", "name": "Soprano", "clef": "G2"},
              {"id": "T", "name": "Tenore", "clef": "G2-8"}],
    "movements": [{"nr": 1, "title": "Gloria in excelsis", "bars": 3}],
    "sources": {
        "scan": {"file": "scan.pdf", "kind": "scan", "movements": {"1": {
            "pages": [4, 6], "staves": ["Ob", None, "S", "T"],
            "page_staves": {"5": [["S", "T"], ["S", "T"]], "6": [["Ob", None, "S", "T"], "skip"]},
            "page_bars": {"4": [2], "6": [1]}}}},
        "a": {"file": "a.pdf", "kind": "born-digital", "movements": {"1": {"pages": [1, 1]}}},
        "b": {"file": "b.pdf", "kind": "born-digital", "movements": {"1": {"pages": [1, 1]}}}}}


def bar(n, notes, risk=0, page=1):
    return {"bar": n, "notes": notes, "page": page, "shown": True, "risk": risk, "marks": []}


class Work(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "work.json")
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(MANIFEST, f)
        self.work = work.load(self.path)

    def bars(self, source, parts):
        out = os.path.join(work.job_dir(self.work, source, 1), "out")
        os.makedirs(out, exist_ok=True)
        with open(os.path.join(out, "work-bars.json"), "w", encoding="utf-8") as f:
            json.dump(parts, f)

    def test_the_manifest_becomes_job_options_in_job_page_numbers(self):
        staves, bars = work._page_spec(self.work, "scan", 1)
        self.assertEqual(staves, {"1": [[0, None, 1, 2]], "2": [[1, 2], [1, 2]],
                                  "3": [[0, None, 1, 2], "skip"]})
        self.assertEqual(bars, {"1": [2], "3": [1]})
        os.makedirs(os.path.join(work.job_dir(self.work, "scan", 1), "page"))
        work.write_job(self.work, "scan", 1)
        with open(os.path.join(work.job_dir(self.work, "scan", 1), "job.json"), encoding="utf-8") as f:
            job = json.load(f)
        self.assertEqual((job["title"], job["part_names"], job["staves"]["2"]),
                         ("Gloria Gloria in excelsis", ["Oboe", "Soprano", "Tenore"], [[1, 2], [1, 2]]))

    def test_a_placeholder_of_a_page_not_used_is_no_reading_for_the_truth(self):
        placeholder = dict(bar(1, []), marks=["layout.page_not_read"], risk=0.9)
        self.bars("a", {"S": [bar(1, []), bar(2, []), bar(3, [])]})
        self.bars("b", {"S": [placeholder, bar(2, []), bar(3, [])]})
        with contextlib.redirect_stdout(io.StringIO()):
            work.truth(self.work, 1, "a", "b")
        with open(os.path.join(self.tmp.name, "truth", "m01.json"), encoding="utf-8") as f:
            truth = json.load(f)
        self.assertEqual([r["source"] for r in truth["parts"]["S"]], ["open", "agree", "agree"])

    def test_an_unknown_part_in_the_manifest_is_refused(self):
        self.work["sources"]["scan"]["movements"]["1"]["staves"] = ["Ob", "X"]
        with self.assertRaises(SystemExit):
            work._page_spec(self.work, "scan", 1)

    def test_truth_is_where_two_clean_readings_agree_and_score_counts_marks(self):
        g, a = ["0:G4/1"], ["0:A4/1"]
        self.bars("a", {"S": [bar(1, g), bar(2, a), bar(3, g)]})
        self.bars("b", {"S": [bar(1, g), bar(2, g), bar(3, a)]})
        self.bars("scan", {"S": [bar(1, g, 0.3), bar(2, g), bar(3, a, 0.4)]})
        os.makedirs(os.path.join(self.tmp.name, "truth"))
        with open(os.path.join(self.tmp.name, "truth", "m01.settled.json"), "w", encoding="utf-8") as f:
            json.dump({"S": {"3": {"notes": g, "why": "looked at the page"}}}, f)
        with contextlib.redirect_stdout(io.StringIO()):
            work.truth(self.work, 1, "a", "b", also="scan")
            work.score(self.work, "scan", 1)
        with open(os.path.join(self.tmp.name, "truth", "m01.json"), encoding="utf-8") as f:
            truth = json.load(f)
        self.assertEqual([(r["source"], r["notes"]) for r in truth["parts"]["S"]],
                         [("agree", g), ("b+scan", g), ("settled", g)])
        with open(os.path.join(work.job_dir(self.work, "scan", 1), "out", "work-score.json"),
                  encoding="utf-8") as f:
            score = json.load(f)
        self.assertEqual(score["all"], {"bars": 3, "right": 2, "wrong": 1, "wrong_marked": 1,
                                        "right_marked": 1, "no_truth": 0, "not_read": 0})
        self.assertEqual(score["bars_with_notes"]["bars"], 3)
        self.assertEqual([(w["part"], w["bar"], w["marked"]) for w in score["wrong"]], [("S", 3, True)])


if __name__ == "__main__":
    unittest.main()
