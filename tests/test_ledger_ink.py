"""The pixel ledger's signs (E11d, omrpipe/ledger_ink.py): out/ink.json into risk features,
the fermatas of the reading for the script, and the script's arguments."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from omrpipe import ledger_ink, risk  # noqa: E402

XML = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1"><part-list><score-part id="P1"><part-name>S</part-name></score-part>
<score-part id="P2"><part-name>A</part-name></score-part></part-list>
<part id="P1"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats>
<beat-type>4</beat-type></time></attributes>
<note><pitch><step>C</step><octave>5</octave></pitch><duration>4</duration><voice>1</voice></note></measure>
<measure number="2"><note><pitch><step>D</step><octave>5</octave></pitch><duration>4</duration>
<voice>1</voice><notations><fermata/></notations></note></measure></part>
<part id="P2"><measure number="1"><note><pitch><step>A</step><octave>4</octave></pitch>
<duration>4</duration><voice>1</voice><notations><fermata/></notations></note></measure>
<measure number="2"><note><rest/><duration>4</duration><voice>1</voice></note></measure></part>
</score-partwise>
"""


def entry(*signs, checked=True):
    return {"checked": checked, "signs": {s: {"n": 1, "conf": 0.9, "pos": [[10, 20]]} for s in signs},
            "unexplained_sp2": 0.0, "unexplained_share": 0.0, "unsure_share": 0.0, "not_checked": []}


class LedgerInk(unittest.TestCase):
    def test_features_only_known_signs_of_checked_bars(self):
        self.assertEqual(ledger_ink.features(entry("ink.dot_unclaimed", "ink.other")),
                         {"ink.dot_unclaimed": 1.0})
        self.assertEqual(ledger_ink.features(entry("ink.dot_unclaimed", checked=False)), {})
        self.assertEqual(ledger_ink.features(None), {})

    def test_load_ink_merges_staffs_of_a_part(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(ledger_ink.load_ink(d), {})
            with open(os.path.join(d, "ink.json"), "w") as f:
                json.dump({"version": 1, "bars": {
                    "P1/s1/b3": entry("ink.breve_mismatch"),
                    "P1/s2/b3": entry("ink.unexplained"),
                    "P2/s1/b1": entry()}}, f)
            got = ledger_ink.load_ink(d)
        self.assertEqual(got, {(1, 3): {"ink.breve_mismatch": 1.0, "ink.unexplained": 1.0}, (2, 1): {}})

    def test_risk_features_take_the_row_ink(self):
        f = risk.features([], [], False, {"ink": {"ink.head_unclaimed": 1.0}})
        self.assertEqual(f, {"bar.empty": 1.0, "ink.head_unclaimed": 1.0})
        # a model without ink weights: the risk is the one without the sign
        model = {"weights": {"bar.empty": 1.0}, "sources": {}, "default_base": -2.0}
        self.assertEqual(risk.risk(f, model), risk.risk({"bar.empty": 1.0}, model))

    def test_marks_are_fermatas_per_part_and_bar(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "score.musicxml")
            with open(p, "w") as f:
                f.write(XML)
            self.assertEqual(ledger_ink.marks(p), {"P1/b2": {"fermata": 1}, "P2/b1": {"fermata": 1}})

    def test_task_args(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "out"))
            with open(os.path.join(d, "job.json"), "w") as f:
                json.dump({"detector": "synth/model/x.pt"}, f)
            self.assertEqual(ledger_ink.task_args(d, 2),
                             ["--manifest", "out/manifest.json", "--out", "out/ink.json", "--threads", "2",
                              "--det", "synth/model/x.pt"])
            open(os.path.join(d, "out", "ink-marks.json"), "w").close()
            self.assertIn("--marks", ledger_ink.task_args(d, 2, det="y.pt"))
            self.assertEqual(ledger_ink.task_args(d, 2, det="y.pt")[-1], "y.pt")

    def test_missing_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(ledger_ink.main(d), 2)


if __name__ == "__main__":
    unittest.main()
